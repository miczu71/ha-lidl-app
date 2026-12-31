from __future__ import annotations

import base64
import json
import logging
import time
from urllib.parse import parse_qs, urlparse

import aiohttp
import pytest
from test_biedronka_client import FRESH, FakeSession, Resp, _jwt

from lidl.client.exceptions import LidlPlusAuthError, LidlPlusCannotConnect, LidlPlusError
from lidl.client.kaufland import MAX_PAGES, KauflandApi, KauflandLogin, auth_code_from_redirect

USER = {"sub": "u/1"}
NEW = _jwt(time.time() + 7200)


def _api(session: FakeSession, saved: list[dict[str, str]] | None = None, token: str = FRESH) -> KauflandApi:
    async def save(tokens: dict[str, str]) -> None:
        if saved is not None:
            saved.append(tokens)

    return KauflandApi(session, token, "r0", save)  # type: ignore[arg-type]


def _page(n: int, start: int = 0) -> Resp:
    return Resp(200, {"transactions": [{"id": str(start + i)} for i in range(n)]})


@pytest.mark.parametrize(
    "pasted",
    [
        "com.kaufland.kaufland://oauth/callback?code=abc&state=s",
        "Location: com.kaufland.kaufland://oauth/callback?state=s&code=abc",
        "'abc'",
    ],
)
def test_code_from_redirect_or_bare(pasted: str) -> None:
    assert auth_code_from_redirect(pasted) == "abc"


@pytest.mark.parametrize("pasted", ["", "com.kaufland.kaufland://oauth/callback?error=access_denied"])
def test_missing_code(pasted: str) -> None:
    with pytest.raises(LidlPlusAuthError, match="missing_auth_code"):
        auth_code_from_redirect(pasted)


async def test_pkce_login_url_and_code_exchange() -> None:
    s = FakeSession([], [Resp(200, {"access_token": "a", "refresh_token": "r"})])
    login = KauflandLogin(s)  # type: ignore[arg-type]
    url = urlparse(login.prepare())
    query = parse_qs(url.query)
    assert url.netloc == "account.kaufland.com" and query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == ["com.kaufland.kaufland://oauth/callback"] and query["state"][0]
    assert login.verifier is not None
    assert await login.exchange_code("abc", login.verifier) == {"access_token": "a", "refresh_token": "r"}
    sent = s.post_calls[0]["data"]
    assert sent["grant_type"] == "authorization_code" and sent["code_verifier"] == login.verifier


async def test_user_id_once_headers_and_all_pages() -> None:
    s = FakeSession([Resp(200, USER), _page(50), _page(3, 50), _page(1)])
    api = _api(s)
    rows = await api.transactions()
    assert len(rows) == 53
    assert s.get_calls[0]["url"].endswith("/users-srv/userinfo")
    first = s.get_calls[1]
    assert first["url"].endswith("/api/v2/customers/u%2F1/transactions")
    assert first["params"] == {"start": 0, "limit": 50, "country": "PL", "version": 2}
    assert first["headers"]["app-version"] == "6.23.1" and first["headers"]["app-platform"] == "Android"
    assert first["headers"]["client-id"] and first["headers"]["Authorization"] == f"Bearer {FRESH}"
    assert s.get_calls[2]["params"]["start"] == 50
    await api.transactions()
    assert len(s.get_calls) == 4  # userinfo tylko raz


async def test_page_limit_stops_endless_history() -> None:
    s = FakeSession([Resp(200, USER), *[_page(50, i * 50) for i in range(MAX_PAGES)]])
    assert len(await _api(s).transactions()) == 50 * MAX_PAGES
    assert not s.gets


async def test_401_refreshes_saves_rotated_token_and_retries() -> None:
    s = FakeSession(
        [Resp(200, USER), Resp(401), _page(1)],
        [Resp(200, {"access_token": NEW, "refresh_token": "r1"})],
    )
    saved: list[dict[str, str]] = []
    await _api(s, saved).transactions()
    assert saved == [{"access_token": NEW, "refresh_token": "r1"}]
    assert s.post_calls[0]["data"]["refresh_token"] == "r0"
    assert s.get_calls[-1]["headers"]["Authorization"] == f"Bearer {NEW}"


async def test_second_401_is_auth_error() -> None:
    s = FakeSession([Resp(401), Resp(401)], [Resp(200, {"access_token": FRESH, "refresh_token": "r1"})])
    with pytest.raises(LidlPlusAuthError):
        await _api(s).transactions()


async def test_expiring_jwt_refreshes_first_opaque_token_does_not() -> None:
    s = FakeSession([Resp(200, USER), _page(0)], [Resp(200, {"access_token": FRESH, "refresh_token": "r1"})])
    await _api(s, token=_jwt(time.time() + 10)).transactions()
    assert len(s.post_calls) == 1
    opaque = "x." + base64.urlsafe_b64encode(json.dumps({}).encode()).decode() + ".y"
    s = FakeSession([Resp(200, USER), _page(0)])
    await _api(s, token=opaque).transactions()
    assert not s.post_calls


async def test_error_mapping_without_leaking_secrets(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    with pytest.raises(LidlPlusCannotConnect):
        await _api(FakeSession([aiohttp.ClientConnectionError("secret-detail")])).transactions()
    with pytest.raises(LidlPlusError) as err:
        await _api(FakeSession([Resp(503)])).transactions()
    assert str(err.value) == "http_503"
    with pytest.raises(LidlPlusError, match="bad_shape"):
        await _api(FakeSession([Resp(200, USER), Resp(200, {"nope": 1})])).transactions()
    with pytest.raises(LidlPlusAuthError):
        login = KauflandLogin(FakeSession([], [Resp(400, {"error": "secret-detail"})]))  # type: ignore[arg-type]
        await login.exchange_code("secret-code", "v")
    assert "secret" not in caplog.text


async def test_ping_reads_one_receipt() -> None:
    s = FakeSession([Resp(200, USER), _page(1)])
    await _api(s).ping()
    assert s.get_calls[1]["params"]["limit"] == 1
