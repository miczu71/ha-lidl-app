"""Klient konta Kaufland: logowanie PKCE (cidaas), odczyt paragonów i kuponów, aktywacja kuponu.

Stałe i przepływ z kaufland-cli (MIT, zob. THIRD_PARTY_NOTICES.md). Logowanie odbywa się w przeglądarce
użytkownika; add-on dostaje tylko adres `com.kaufland.kaufland://…?code=…` i wymienia kod na tokeny.
Refresh token rotuje, więc każde odświeżenie jest od razu zapisywane.
Błędy mapują się na wyjątki klienta Lidla, żeby synchronizacja i alerty działały bez zmian.
Nigdzie nie logujemy tokenów, nagłówków, adresów z `code=` ani treści odpowiedzi.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlparse

import aiohttp

from .auth import generate_pkce, jwt_payload
from .exceptions import LidlPlusAuthError, LidlPlusCannotConnect, LidlPlusError

log = logging.getLogger(__name__)

AUTH_BASE = "https://account.kaufland.com"
AUTHZ_URL = f"{AUTH_BASE}/authz-srv/authz"
TOKEN_URL = f"{AUTH_BASE}/token-srv/token"
USERINFO_URL = f"{AUTH_BASE}/users-srv/userinfo"
API_BASE = "https://p.crm-dynamics.schwarz"
APP_BASE = "https://app.kaufland.net/kapp/api"  # kupony
CIDAAS_CLIENT_ID = "fb1b425b-ab2f-4140-aef9-20263b6cfa49"
LOYALTY_CLIENT_ID = "88207bfc-780b-400d-92ee-893ae72dab40"
REDIRECT_URI = "com.kaufland.kaufland://oauth/callback"
CALLBACK_SCHEME = "com.kaufland.kaufland://"
OAUTH_VERSION = "1.5.22"
APP_VERSION = "6.23.1"
COUNTRY = "PL"
UI_LOCALES = "pl-PL"
PAGE_SIZE = 50
MAX_PAGES = 100  # bezpiecznik: 5000 paragonów

SaveTokens = Callable[[dict[str, str]], Awaitable[None]]
_APP_HEADERS = {"app-platform": "Android", "app-version": APP_VERSION, "countryCode": COUNTRY}


def authorization_url(challenge: str, state: str) -> str:
    params = {
        "client_id": CIDAAS_CLIENT_ID,
        "response_type": "code",
        "redirect_uri": REDIRECT_URI,
        "ui_locales": UI_LOCALES,
        "v": OAUTH_VERSION,
        "view_type": "login",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    return f"{AUTHZ_URL}?{urlencode(params)}"


def auth_code_from_redirect(value: str) -> str:
    """Kod OAuth z wklejonego `com.kaufland.kaufland://…?code=…` albo sam kod."""
    raw = value.strip().strip('"').strip("'")
    idx = raw.find(CALLBACK_SCHEME)
    if idx >= 0:
        raw = raw[idx:].split()[0].rstrip(".,;\"'")
    if "://" in raw or "code=" in raw:
        parsed = urlparse(raw)
        query = parse_qs(parsed.query) or parse_qs(parsed.fragment)
        raw = (query.get("code") or [""])[0]
    if not raw:
        raise LidlPlusAuthError("missing_auth_code")
    return raw


async def _token_request(
    session: aiohttp.ClientSession, data: dict[str, str], previous: str | None
) -> dict[str, str]:
    try:
        async with session.post(
            TOKEN_URL,
            data=data,
            headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"},
        ) as resp:
            status = resp.status
            try:
                payload = await resp.json(content_type=None)
            except ValueError:
                payload = None  # np. 502 z HTML: o błędzie decyduje status
    except TimeoutError as err:
        raise LidlPlusCannotConnect("timeout") from err
    except aiohttp.ClientError as err:
        raise LidlPlusCannotConnect(type(err).__name__) from err
    if status >= 500 or status == 429:
        raise LidlPlusError(f"http_{status}", status=status)
    if status >= 400 or not isinstance(payload, dict):
        raise LidlPlusAuthError("token_rejected")
    access = payload.get("access_token")
    refresh = payload.get("refresh_token") or previous
    if not access or not refresh:
        raise LidlPlusAuthError("token_rejected")
    return {"access_token": str(access), "refresh_token": str(refresh)}


class KauflandLogin:
    """Sesja PKCE: użytkownik loguje się w przeglądarce, add-on wymienia kod z adresu przekierowania."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self._session = session
        self.verifier: str | None = None
        self.auth_url: str | None = None

    def prepare(self) -> str:
        if not self.verifier or not self.auth_url:
            self.verifier, challenge = generate_pkce()
            self.auth_url = authorization_url(challenge, secrets.token_urlsafe(16))
        return self.auth_url

    async def exchange_code(self, code: str, verifier: str) -> dict[str, str]:
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": CIDAAS_CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
            "code_verifier": verifier,
            "v": OAUTH_VERSION,
        }
        return await _token_request(self._session, data, None)


def _extract(payload: Any) -> list[dict[str, Any]]:
    """Lista paragonów z odpowiedzi: sama lista albo pod jednym ze znanych kluczy."""
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict):
        for key in ("transactions", "items", "receipts", "results", "data"):
            value = payload.get(key)
            if isinstance(value, list | dict):
                return _extract(value)
    raise LidlPlusError("bad_shape")


class KauflandApi:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        access_token: str,
        refresh_token: str,
        save_tokens: SaveTokens | None = None,
    ) -> None:
        self._session = session
        self._access_token = access_token
        self._refresh_token = refresh_token
        self._save_tokens = save_tokens
        self._user_id: str | None = None

    async def ensure_fresh_token(self) -> None:
        """Token z `exp` odświeżamy przed końcem ważności; bez `exp` dopiero po 401."""
        exp = jwt_payload(self._access_token).get("exp")
        if not self._access_token or (isinstance(exp, int | float) and exp - 60 <= time.time()):
            await self._refresh()

    async def _refresh(self) -> None:
        data = {
            "grant_type": "refresh_token",
            "refresh_token": self._refresh_token,
            "client_id": CIDAAS_CLIENT_ID,
            "v": OAUTH_VERSION,
        }
        tokens = await _token_request(self._session, data, self._refresh_token)
        self._access_token = tokens["access_token"]
        self._refresh_token = tokens["refresh_token"]
        if self._save_tokens:
            await self._save_tokens(tokens)

    async def _request(
        self,
        method: str,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
        *,
        refreshed: bool = False,
    ) -> str:
        """Treść odpowiedzi; po 401 jedno odświeżenie tokenu i jedno ponowienie."""
        sent = {
            "Accept": "application/json",
            "Authorization": f"Bearer {self._access_token}",
            **(headers or {}),
        }
        extra = {} if body is None else {"json": body}
        try:
            async with self._session.request(method, url, params=params, headers=sent, **extra) as resp:
                status = resp.status
                text = await resp.text()
        except TimeoutError as err:
            raise LidlPlusCannotConnect("timeout") from err
        except aiohttp.ClientError as err:
            raise LidlPlusCannotConnect(type(err).__name__) from err
        if status == 401:
            if refreshed:
                raise LidlPlusAuthError("unauthorized")
            await self._refresh()
            return await self._request(method, url, params, headers, body, refreshed=True)
        if status >= 400:
            raise LidlPlusError(f"http_{status}", status=status)
        return text

    async def _get(
        self, url: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None
    ) -> Any:
        text = await self._request("GET", url, params, headers)
        try:
            return json.loads(text)
        except ValueError as err:
            raise LidlPlusError("bad_json", status=200) from err

    async def coupons(self) -> Any:
        await self.ensure_fresh_token()
        return await self._get(f"{APP_BASE}/v2/loyalty/coupons", headers=_APP_HEADERS)

    async def activate_coupon(self, gcn: str, exchange_rule_number: Any) -> None:
        """Wysyła zdarzenie aktywacji; skutek sprawdza wywołujący na świeżej liście."""
        await self.ensure_fresh_token()
        stamp = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        event = {"Gcn": gcn, "EventType": 0, "Timestamp": stamp, "RedemptionPoint": ""}
        if exchange_rule_number is not None:
            event["ExchangeRuleNumber"] = exchange_rule_number
        await self._request(
            "POST",
            f"{APP_BASE}/v1/loyalty/coupon/modify",
            headers=_APP_HEADERS,
            body={"Country": COUNTRY, "Events": [event]},
        )

    async def user_id(self) -> str:
        """`sub` z userinfo (raz na instancję) — identyfikator klienta w adresie paragonów."""
        if self._user_id is None:
            await self.ensure_fresh_token()
            info = await self._get(USERINFO_URL)
            sub = info.get("sub") if isinstance(info, dict) else None
            if not sub:
                raise LidlPlusError("bad_shape")
            self._user_id = str(sub)
        return self._user_id

    async def _page(self, start: int, limit: int) -> list[dict[str, Any]]:
        uid = await self.user_id()
        await self.ensure_fresh_token()
        payload = await self._get(
            f"{API_BASE}/api/v2/customers/{quote(uid, safe='')}/transactions",
            {"start": start, "limit": limit, "country": COUNTRY, "version": 2},
            {"client-id": LOYALTY_CLIENT_ID, "app-platform": "Android", "app-version": APP_VERSION},
        )
        return _extract(payload)

    async def ping(self) -> None:
        """Sprawdzenie sesji: jeden paragon."""
        await self._page(0, 1)

    async def transactions(self) -> list[dict[str, Any]]:
        """Wszystkie paragony (strony po 50, pełne — bez osobnego zapytania o szczegół)."""
        out: list[dict[str, Any]] = []
        for _ in range(MAX_PAGES):
            batch = await self._page(len(out), PAGE_SIZE)
            out.extend(batch)
            if len(batch) < PAGE_SIZE:
                return out
        log.warning("Kaufland: przerwano po %d stronach paragonów", MAX_PAGES)
        return out
