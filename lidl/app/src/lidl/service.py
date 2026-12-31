"""Warstwa usługi: logowanie kont i dostęp do API Lidl Plus.

Refresh token rotuje — odświeżenie jednego konta musi iść jednym torem, inaczej drugi
równoległy refresh użyje już unieważnionego tokenu. Stąd blokada per konto.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import aiohttp

from . import kaufland_coupons
from .accounts import AccountStore
from .client.api import LidlPlusApi
from .client.auth import OAuthLogin, auth_code_from_redirect
from .client.biedronka import BiedronkaApi, BiedronkaLogin
from .client.biedronka import auth_code_from_redirect as biedronka_code
from .client.exceptions import LidlPlusAuthError, LidlPlusError
from .client.kaufland import KauflandApi, KauflandLogin
from .client.kaufland import auth_code_from_redirect as kaufland_code
from .receipt_kaufland import is_complete, money, store_code
from .settings import COUNTRY, LANGUAGE

BIEDRONKA_FRESH_PAGES = 20  # limit stron listy świeżych zakupów
log = logging.getLogger(__name__)

BIEDRONKA_ARCHIVE_PAGES = 50  # limit stron archiwum
CODE_FROM = {"biedronka": biedronka_code, "kaufland": kaufland_code}  # reszta: Lidl
COUNTRY_LANGUAGE = {"PL": LANGUAGE, "CZ": "cs-CZ", "IT": "it-IT"}  # reszta: en-GB


class LidlService:
    def __init__(self, store: AccountStore, session: aiohttp.ClientSession) -> None:
        self.store = store
        self._session = session
        self._apis: dict[tuple[str, str], LidlPlusApi | BiedronkaApi | KauflandApi] = {}
        # Kaufland nie ma szczegółu paragonu: pełne wpisy z listy, per konto
        self._receipts: dict[str, dict[str, dict[str, Any]]] = {}
        # `itemno` z paragonów → kody `k:` (dopasowanie kuponów); `web/app.py` podpina `History`
        self.item_keys: Callable[[], dict[str, list[str]]] = dict
        self._locks: dict[str, asyncio.Lock] = {}
        self._pending: dict[str, OAuthLogin | BiedronkaLogin | KauflandLogin] = {}

    def _lock(self, slug: str) -> asyncio.Lock:
        return self._locks.setdefault(slug, asyncio.Lock())

    def begin_login(self, slug: str) -> str:
        """Nowa sesja PKCE dla konta; zwraca adres logowania na stronie sieci."""
        account = self.store.get(slug)
        login: OAuthLogin | BiedronkaLogin | KauflandLogin
        if account.chain == "biedronka":
            login = BiedronkaLogin(self._session)
        elif account.chain == "kaufland":
            login = KauflandLogin(self._session)
        else:
            login = OAuthLogin(self._session, country=COUNTRY, language=LANGUAGE)
        self._pending[slug] = login
        return login.prepare()

    def pending_url(self, slug: str) -> str | None:
        login = self._pending.get(slug)
        return login.auth_url if login else None

    async def finish_login(self, slug: str, pasted: str) -> None:
        """Wymienia wklejony adres callback (lub sam kod) na tokeny i sprawdza połączenie."""
        login = self._pending.get(slug)
        if login is None or login.verifier is None:
            raise LidlPlusAuthError("no_pending_login")
        chain = self.store.get(slug).chain
        code = CODE_FROM.get(chain, auth_code_from_redirect)(pasted)
        tokens = await login.exchange_code(code, login.verifier)
        async with self._lock(slug):
            self.store.save_tokens(slug, tokens)
            self._drop_apis(slug)
            self._receipts.pop(slug, None)  # ponowne logowanie może być na inne konto
        self._pending.pop(slug, None)
        await self.check(slug)

    def _drop_apis(self, slug: str) -> None:
        for key in [k for k in self._apis if k[0] == slug]:
            del self._apis[key]

    async def _api(self, slug: str, country: str = COUNTRY) -> Any:
        api = self._apis.get((slug, country))
        if api is None:
            account = self.store.get(slug)
            if not account.connected or not account.refresh_token:
                raise LidlPlusAuthError("not_connected")
            if account.chain == "biedronka":

                async def save_b(tokens: dict[str, str]) -> None:
                    self.store.save_tokens(slug, tokens)
                    self._drop_apis(slug)

                api = BiedronkaApi(self._session, account.access_token or "", account.refresh_token, save_b)
                self._apis[(slug, country)] = api
                return api
            if account.chain == "kaufland":

                async def save_k(tokens: dict[str, str]) -> None:
                    self.store.save_tokens(slug, tokens)  # instancja zostaje: ma już nowe tokeny i `sub`

                api = KauflandApi(self._session, account.access_token or "", account.refresh_token, save_k)
                self._apis[(slug, country)] = api
                return api

            async def save(tokens: dict[str, str]) -> None:
                self.store.save_tokens(slug, tokens)
                self._drop_apis(slug)  # refresh token rotuje: pozostałe kraje czytają świeży z magazynu

            api = LidlPlusApi(
                self._session,
                account.access_token or "",
                account.refresh_token,
                country=country,
                language=COUNTRY_LANGUAGE.get(country, "en-GB"),
                save_tokens=save,
            )
            self._apis[(slug, country)] = api
        return api

    async def chain_api(self, slug: str) -> BiedronkaApi:
        """API konta Biedronki (oszczędzanie, E28.5); konto Lidla nie ma tych endpointów."""
        if self.store.get(slug).chain != "biedronka":
            raise LidlPlusError("not_supported")
        api = await self._api(slug)
        assert isinstance(api, BiedronkaApi)
        return api

    async def _lidl_api(self, slug: str) -> LidlPlusApi:
        """API Lidla; konta innych sieci nie mają kuponów, loterii ani nagród."""
        if self.store.get(slug).chain != "lidl":
            raise LidlPlusError("not_supported")
        api = await self._api(slug)
        assert isinstance(api, LidlPlusApi)
        return api

    async def check(self, slug: str) -> None:
        """Odświeża token w razie potrzeby i pyta o kartę lojalnościową (sprawdza sesję)."""
        async with self._lock(slug):
            api = await self._api(slug)
            if isinstance(api, BiedronkaApi):
                await api.transactions(1)
                return
            if isinstance(api, KauflandApi):
                await api.ping()
                return
            if not await api.loyalty_id():
                raise LidlPlusAuthError("no_loyalty_card")

    async def tickets(self, slug: str, year_offset: int, country: str = COUNTRY) -> list[dict[str, Any]]:
        async with self._lock(slug):
            api = await self._api(slug, country)
            if isinstance(api, BiedronkaApi):
                return await _biedronka_tickets(api, year_offset)
            if isinstance(api, KauflandApi):
                if year_offset > 0:  # jedna lista z całą historią
                    raise LidlPlusError("http_400", status=400)
                return [_kaufland_row(r) for r in (await self._kaufland_receipts(slug, api)).values()]
            return await api.tickets(year_offset)  # type: ignore[no-any-return]

    async def ticket(self, slug: str, ticket_id: str, country: str = COUNTRY) -> dict[str, Any]:
        async with self._lock(slug):
            api = await self._api(slug, country)
            if isinstance(api, BiedronkaApi):
                return await api.transaction_details(ticket_id.removeprefix("b:"))
            if isinstance(api, KauflandApi):
                key = ticket_id.removeprefix("k:")
                receipts = self._receipts.get(slug)
                if receipts is None:  # po restarcie; brak na pobranej liście to 404, bez ponownego pobierania
                    receipts = await self._kaufland_receipts(slug, api)
                found = receipts.get(key)
                if found is None:
                    raise LidlPlusError("http_404", status=404)
                return found
            return await api.ticket(ticket_id)  # type: ignore[no-any-return]

    async def _kaufland_receipts(self, slug: str, api: KauflandApi) -> dict[str, dict[str, Any]]:
        rows = await api.transactions()
        found = {str(r["id"]): r for r in rows if is_complete(r)}
        if len(found) < len(rows):
            log.warning("Kaufland: pominięto %d niepełnych paragonów z %d", len(rows) - len(found), len(rows))
            if not found:
                raise LidlPlusError("bad_shape")
        self._receipts[slug] = found
        return found

    async def promotions(self, slug: str) -> dict[str, Any]:
        async with self._lock(slug):
            if self.store.get(slug).chain == "kaufland":
                api = await self._api(slug)
                return kaufland_coupons.to_payload(await api.coupons(), self.item_keys(), datetime.now(UTC))
            return await (await self._lidl_api(slug)).promotions_list()

    async def lotteries(self, slug: str) -> Any:
        async with self._lock(slug):
            return await (await self._lidl_api(slug)).lotteries()

    async def coupon_plus(self, slug: str) -> Any:
        async with self._lock(slug):
            return await (await self._lidl_api(slug)).coupon_plus()

    async def activate(self, slug: str, coupon_id: str) -> None:
        async with self._lock(slug):
            if self.store.get(slug).chain == "kaufland":
                await _activate_kaufland(await self._api(slug), coupon_id)
                return
            await (await self._lidl_api(slug)).activate_promotion(coupon_id)

    async def delete(self, slug: str) -> None:
        async with self._lock(slug):
            self.store.delete(slug)
            self._drop_apis(slug)
            self._receipts.pop(slug, None)
        self._pending.pop(slug, None)


async def _activate_kaufland(api: KauflandApi, gcn: str) -> None:
    """Aktywacja tylko darmowego kuponu z listy czytanej tuż przed wysłaniem; sukces potwierdza dopiero
    kolejny odczyt. Odmowy mają status 409: to błąd jednego kuponu, nie sesji (`sync.is_fatal`)."""

    async def current() -> list[dict[str, Any]]:
        rows = kaufland_coupons.raw_coupons(await api.coupons())
        return [c for c in rows if str(c.get("gcn")) == gcn]

    found = await current()
    if not found:
        raise LidlPlusError("coupon_not_found", status=409)
    if not all(kaufland_coupons.is_free(c) for c in found):
        raise LidlPlusError("coupon_costs_points", status=409)
    if any(kaufland_coupons.is_active(c) for c in found):
        return
    coupon = found[0]
    if coupon.get("buttonActive") is not True or coupon.get("status") == kaufland_coupons.USED:
        raise LidlPlusError("coupon_not_activatable", status=409)
    await api.activate_coupon(gcn, coupon.get("exchangeRuleNumber"))
    if not any(kaufland_coupons.is_active(c) for c in await current()):
        raise LidlPlusError("coupon_not_activated", status=409)


async def _biedronka_tickets(api: BiedronkaApi, year_offset: int) -> list[dict[str, Any]]:
    """Offset 0 = świeże zakupy, 1 = archiwum, dalej koniec historii (HTTP 400 jak u Lidla)."""
    if year_offset > 1:
        raise LidlPlusError("http_400", status=400)
    archived = year_offset == 1
    rows = await api.list_all(
        archived=archived, max_pages=BIEDRONKA_ARCHIVE_PAGES if archived else BIEDRONKA_FRESH_PAGES
    )
    return [
        {
            "id": f"b:{r['id']}",
            "date": r.get("date"),
            "totalAmount": r.get("total_price"),
            "savings": 0,
            "couponsUsedCount": 0,
            "storeCode": None,
            "articlesCount": -1,
        }
        for r in rows
        if r.get("id") is not None and r.get("date")
    ]


def _kaufland_row(receipt: dict[str, Any]) -> dict[str, Any]:
    """Wiersz listy paragonów; kwoty Kauflanda są w groszach."""
    store = receipt.get("store")
    return {
        "id": f"k:{receipt['id']}",
        "date": receipt["timestamp"],
        "totalAmount": money(receipt.get("sum")),
        "savings": money(receipt.get("saving")),
        "couponsUsedCount": 0,
        "storeCode": store_code(store) or None,
        "articlesCount": -1,
    }
