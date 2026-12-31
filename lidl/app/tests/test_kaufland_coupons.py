"""E34.3: kupony Kauflanda — adapter, klient, usługa, przebieg dzienny i panel (dane zmyślone)."""

from __future__ import annotations

import json
import time
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from fastapi.testclient import TestClient
from kaufland_data import receipt
from test_biedronka_client import FRESH, FakeSession, Resp, _jwt
from test_daily import FakeHistory, FakePromotions, FakeRewards, FakeRunner, FakeSync

from lidl import notify
from lidl.accounts import Account, AccountStore
from lidl.client.exceptions import LidlPlusAuthError, LidlPlusCannotConnect, LidlPlusError
from lidl.client.kaufland import KauflandApi
from lidl.coupons import CouponRunner, parse_coupons
from lidl.daily import DailyJob
from lidl.history import SCHEMA_VERSION, History, WatchedCoupon
from lidl.kaufland_coupons import to_payload
from lidl.receipt_kaufland import parse_kaufland, sanitize_kaufland
from lidl.service import LidlService
from lidl.text import fmt_pln

NOW = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)
ITEMNO = "10000001"
KEYS = {ITEMNO: ["k:5900000000017"]}


def _coupon(gcn: str = "G1", **over: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "gcn": gcn,
        "name": f"Kupon {gcn}",
        "facevalueType": "PERCENT",
        "facevalue": 50,
        "bbyFixedPrice": None,
        "bbyCountToBuy": 0,
        "bbyCountForFree": 0,
        "startDate": "2026-03-05T00:00:00",
        "endDate": "2099-03-20T22:59:59",
        "status": 0,
        "buttonActive": True,
        "isPreview": False,
        "loyaltyPoints": 0,
        "exchangeRuleNumber": None,
        "productImage": f"https://img.example.invalid/a/{ITEMNO}_front.png?w=200",
    }
    data.update(over)
    return data


def _list(*coupons: dict[str, Any]) -> dict[str, Any]:
    return {"storeCoupons": {"coupons": list(coupons)}, "marketplaceCoupons": {"coupons": [_coupon("M1")]}}


def _promos(*coupons: dict[str, Any]) -> list[dict[str, Any]]:
    payload = to_payload(_list(*coupons), KEYS, NOW)
    assert [s["name"] for s in payload["sections"]] == ["AllStores"]
    promos: list[dict[str, Any]] = payload["sections"][0]["promotions"]
    return promos


# --- adapter ---


def test_adapter_returns_lidl_shape() -> None:
    assert _promos(_coupon()) == [
        {
            "id": "G1",
            "promotionId": "G1",
            "title": "Kupon G1",
            "discount": {"title": "-50%"},
            "validity": {"start": "2026-03-05T00:00:00Z", "end": "2099-03-20T22:59:59Z"},
            "articleIds": ["k:5900000000017"],
            "isActivated": False,
            "channels": ["Store"],
            "chain": "kaufland",
        }
    ]
    (parsed,) = parse_coupons(to_payload(_list(_coupon(status=1)), KEYS, NOW))
    assert parsed.activated and not parsed.online and parsed.valid_from.tzinfo is not None


@pytest.mark.parametrize(("status", "active"), [(0, False), (1, True), (2, True)])
def test_adapter_status(status: int, active: bool) -> None:
    assert _promos(_coupon(status=status))[0]["isActivated"] is active


@pytest.mark.parametrize(
    "over",
    [
        {"loyaltyPoints": 1},
        {"loyaltyPoints": 500, "status": 1},
        {"loyaltyPoints": None},  # nie wiadomo, czy darmowy: nie pokazujemy
        {"loyaltyPoints": "100"},
        {"status": 3},
        {"buttonActive": False},
    ],
)
def test_adapter_skips(over: dict[str, Any]) -> None:
    assert [p["id"] for p in _promos(_coupon("BAD", **over), _coupon("OK"))] == ["OK"]


def test_adapter_keeps_upcoming_and_active_without_button() -> None:
    soon = _coupon("SOON", buttonActive=False, startDate="2026-03-15T00:00:00")
    on = _coupon("ON", buttonActive=False, status=2)
    assert [p["id"] for p in _promos(soon, on)] == ["SOON", "ON"]


def test_adapter_without_known_item_number_has_no_articles() -> None:
    other = _coupon("A", productImage="https://img.example.invalid/99999999.png")
    none = _coupon("B", productImage=None)
    assert [p["articleIds"] for p in _promos(other, none)] == [[], []]


@pytest.mark.parametrize(
    ("over", "expected"),
    [
        ({"facevalueType": "CURRENCY", "facevalue": 1000}, "-" + fmt_pln(10)),
        ({"facevalueType": "CURRENCY", "facevalue": 250}, "-" + fmt_pln(2.5, 2)),
        ({"facevalueType": "PERCENT", "facevalue": 30}, "-30%"),
        ({"facevalueType": "BONUSBUY", "bbyCountToBuy": 2, "bbyCountForFree": 1}, "1+1 gratis"),
        ({"facevalueType": "BONUSBUY", "bbyFixedPrice": 1690}, fmt_pln(16.9, 2)),
        ({"facevalueType": "BONUSBUY"}, ""),
    ],
)
def test_adapter_discount(over: dict[str, Any], expected: str) -> None:
    assert _promos(_coupon(**{"facevalue": 0, **over}))[0]["discount"]["title"] == expected


@pytest.mark.parametrize(
    "data",
    [
        None,
        [],
        {},
        {"storeCoupons": None},
        {"storeCoupons": {}},
        {"storeCoupons": {"coupons": {}}},
        {"storeCoupons": {"coupons": [{"id": "x"}, "y"]}},  # żaden wpis w znanym kształcie
    ],
)
def test_adapter_bad_shape(data: Any) -> None:
    with pytest.raises(LidlPlusError, match="bad_shape"):
        to_payload(data, KEYS, NOW)


def test_adapter_empty_list_is_fine() -> None:
    assert _promos() == []


# --- klient ---


def _api(session: FakeSession, token: str = FRESH) -> KauflandApi:
    return KauflandApi(session, token, "r0")  # type: ignore[arg-type]


async def test_coupons_request() -> None:
    s = FakeSession([Resp(200, _list())])
    assert await _api(s).coupons() == _list()
    call = s.get_calls[0]
    assert call["method"] == "GET"
    assert call["url"] == "https://app.kaufland.net/kapp/api/v2/loyalty/coupons"
    headers = call["headers"]
    assert headers["Authorization"] == f"Bearer {FRESH}" and headers["countryCode"] == "PL"
    assert headers["app-platform"] == "Android" and headers["app-version"] == "6.23.1"


@pytest.mark.parametrize("rule", [None, "R7"])
async def test_activate_posts_event(rule: str | None) -> None:
    s = FakeSession([Resp(200)])
    await _api(s).activate_coupon("G1", rule)
    (call,) = s.get_calls
    assert call["method"] == "POST"
    assert call["url"] == "https://app.kaufland.net/kapp/api/v1/loyalty/coupon/modify"
    body = call["json"]
    assert body["Country"] == "PL"
    (event,) = body["Events"]
    stamp = event.pop("Timestamp")
    assert len(stamp) == len("2026-03-10T12:00:00.000Z") and stamp.endswith("Z")
    assert abs((datetime.fromisoformat(stamp) - datetime.now(UTC)).total_seconds()) < 60
    expected = {"Gcn": "G1", "EventType": 0, "RedemptionPoint": ""}
    assert event == (expected if rule is None else {**expected, "ExchangeRuleNumber": rule})


async def test_activate_401_refreshes_once_and_sends_twice_at_most() -> None:
    new = _jwt(time.time() + 7200)
    s = FakeSession([Resp(401), Resp(401)], [Resp(200, {"access_token": new, "refresh_token": "r1"})])
    with pytest.raises(LidlPlusAuthError):
        await _api(s).activate_coupon("G1", None)
    assert len(s.get_calls) == 2 and len(s.post_calls) == 1
    assert s.get_calls[1]["headers"]["Authorization"] == f"Bearer {new}"


@pytest.mark.parametrize("reply", [Resp(500), Resp(429), Resp(400)])
async def test_activate_errors_are_not_retried(reply: Resp) -> None:
    s = FakeSession([reply])
    with pytest.raises(LidlPlusError) as err:
        await _api(s).activate_coupon("G1", None)
    assert err.value.status == reply.status and len(s.get_calls) == 1


async def test_activate_network_error() -> None:
    s = FakeSession([aiohttp.ClientConnectionError("x")])
    with pytest.raises(LidlPlusCannotConnect):
        await _api(s).activate_coupon("G1", None)
    assert len(s.get_calls) == 1


# --- usługa ---


class _FakeKaufland:
    lists: list[dict[str, Any]] = []
    posted: list[tuple[str, Any]] = []

    def __init__(self, *_: Any) -> None:
        pass

    async def coupons(self) -> dict[str, Any]:
        lists = _FakeKaufland.lists
        return lists.pop(0) if len(lists) > 1 else lists[0]

    async def activate_coupon(self, gcn: str, exchange_rule_number: Any) -> None:
        _FakeKaufland.posted.append((gcn, exchange_rule_number))


def _service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: Any, *lists: dict[str, Any]
) -> tuple[LidlService, str]:
    store = AccountStore(tmp_path)
    acc = store.create("Osoba 3", chain="kaufland")
    store.save_tokens(acc.slug, {"access_token": "a", "refresh_token": "r"})
    _FakeKaufland.lists, _FakeKaufland.posted = list(lists), []
    monkeypatch.setattr("lidl.service.KauflandApi", _FakeKaufland)
    return LidlService(store, session), acc.slug


async def test_service_promotions_uses_item_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async with aiohttp.ClientSession() as session:
        svc, slug = _service(tmp_path, monkeypatch, session, _list(_coupon()))
        svc.item_keys = lambda: KEYS
        (coupon,) = parse_coupons(await svc.promotions(slug))
        assert coupon.article_ids == ("k:5900000000017",)


async def test_service_activates_and_confirms(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = _list(_coupon(exchangeRuleNumber="R7"))
    async with aiohttp.ClientSession() as session:
        svc, slug = _service(tmp_path, monkeypatch, session, before, _list(_coupon(status=1)))
        await svc.activate(slug, "G1")
        assert _FakeKaufland.posted == [("G1", "R7")]


@pytest.mark.parametrize(
    "current",
    [
        _list(),
        _list(_coupon("OTHER")),
        _list(_coupon(loyaltyPoints=100)),
        _list(_coupon(loyaltyPoints=None)),
        _list(_coupon(), _coupon(loyaltyPoints=100)),
        _list(_coupon(buttonActive=False)),
        _list(_coupon(status=3)),
    ],
)
async def test_service_refuses_without_sending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, current: dict[str, Any]
) -> None:
    async with aiohttp.ClientSession() as session:
        svc, slug = _service(tmp_path, monkeypatch, session, current)
        with pytest.raises(LidlPlusError) as err:
            await svc.activate(slug, "G1")
        assert err.value.status == 409 and _FakeKaufland.posted == []


async def test_service_post_without_confirmation_is_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with aiohttp.ClientSession() as session:
        svc, slug = _service(tmp_path, monkeypatch, session, _list(_coupon()))
        with pytest.raises(LidlPlusError, match="not_activated"):
            await svc.activate(slug, "G1")
        assert _FakeKaufland.posted == [("G1", None)]


async def test_manual_activation_marks_status_and_sends_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    history = History(tmp_path / "h.db")
    async with aiohttp.ClientSession() as session:
        svc, slug = _service(tmp_path, monkeypatch, session, _list(_coupon()))
        runner = CouponRunner(svc, history, pause=0, now=lambda: NOW)
        await runner.run(slug, dry_run=False, auto=False)
        await runner.activate_one(slug, "G1")
        assert _FakeKaufland.posted == [("G1", None)]
        assert history.account_coupons(slug)[0]["status"] == "failed"
        _FakeKaufland.lists = [_list(_coupon()), _list(_coupon(status=2))]
        await runner.activate_one(slug, "G1")
        row = history.account_coupons(slug)[0]
        assert (row["status"], row["activated"]) == ("manual", 1)


# --- przebieg bez automatu ---


class _Source:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.activations: list[str] = []

    async def promotions(self, slug: str) -> dict[str, Any]:
        return self.payload

    async def activate(self, slug: str, coupon_id: str) -> None:
        self.activations.append(coupon_id)


def _bought(history: History, account: str = "osoba-3") -> None:
    """Trzy paragony Kauflanda z mlekiem (numer artykułu `ITEMNO`)."""
    data = receipt()
    data["positions"][0]["itemno"] = ITEMNO
    for n, back in enumerate((5, 40, 80)):
        day = (date(2026, 3, 10) - timedelta(days=back)).isoformat()
        history.upsert_tickets(account, [{"id": f"k:{n}", "date": f"{day}T10:00:00"}], chain="kaufland")
        history.save_detail(f"k:{n}", None, parse_kaufland(data), raw=sanitize_kaufland(data))


async def test_run_without_auto_only_saves(tmp_path: Path) -> None:
    history = History(tmp_path / "h.db")
    _bought(history)
    source = _Source(to_payload(_list(_coupon(), _coupon("ON", status=1)), KEYS, NOW))
    assert "k:5900000000017" in {c.art_id for c in history.coupon_candidates(NOW.date())}
    report = await CouponRunner(source, history, now=lambda: NOW).run("osoba-3", dry_run=False, auto=False)
    assert source.activations == [] and report.activations == []
    assert [a.title for a in report.active] == ["Kupon ON"]
    assert [(c["promotion_id"], c["status"]) for c in history.account_coupons("osoba-3")] == [
        ("G1", ""),
        ("ON", ""),
    ]


# --- historia ---


def test_sanitize_keeps_item_number_and_history_maps_it(tmp_path: Path) -> None:
    data = receipt()
    data["positions"][0]["itemno"] = ITEMNO
    data["positions"][1]["itemno"] = "10000002"
    assert sanitize_kaufland(data)["positions"][0]["itemno"] == ITEMNO
    history = History(tmp_path / "h.db")
    assert history.kaufland_item_keys() == {}
    _bought(history)
    assert history.kaufland_item_keys() == KEYS
    history.upsert_tickets("osoba-3", [{"id": "k:9", "date": "2026-03-09T10:00:00"}], chain="kaufland")
    history.save_detail("k:9", None, parse_kaufland(data), raw=sanitize_kaufland(data))
    assert history.kaufland_item_keys() == {**KEYS, "10000002": ["k:ser testowy kg"]}


def test_v19_queues_only_kaufland_receipts_for_refetch(tmp_path: Path) -> None:
    path = tmp_path / "h.db"
    h = History(path)
    h.upsert_tickets("a", [{"id": "l1", "date": "2026-01-01T10:00:00"}])
    h.upsert_tickets("k", [{"id": "k:1", "date": "2026-01-02T10:00:00"}], chain="kaufland")
    h._db.execute("UPDATE tickets SET detail_fetched = 1, detail_version = 3")
    h._db.execute("ALTER TABLE coupons DROP COLUMN chain")
    h._db.execute("PRAGMA user_version = 18")
    h._db.commit()
    del h

    h = History(path)
    assert SCHEMA_VERSION == 19
    assert h.pending_details("k") == ["k:1"] and h.pending_details("a") == []
    assert (tmp_path / "h.db.pre-kaufland-itemno").is_file()
    assert not (tmp_path / "h.db.pre-kaufland-dept").exists()
    assert "chain" in {r[1] for r in h._db.execute("PRAGMA table_info(coupons)")}


def test_effect_and_search_skip_kaufland_coupons(tmp_path: Path) -> None:
    history = History(tmp_path / "h.db")
    _bought(history)
    payload = to_payload(_list(_coupon(status=1, endDate="2026-03-09T00:00:00")), KEYS, NOW)
    history.save_coupons("osoba-3", parse_coupons(payload), "t1")
    assert history.activated_coupons(NOW) == []
    assert history.coupons_active(date(2026, 3, 1)) == []
    lidl = [replace(c, chain="lidl") for c in parse_coupons(payload)]
    history.save_coupons("osoba-1", lidl, "t1")
    assert [c.account for c in history.activated_coupons(NOW)] == ["osoba-1"]
    assert len(history.coupons_active(date(2026, 3, 1))) == 1
    effect = history.coupon_effect(NOW.date())
    assert (effect.coupons, effect.promotions) == (0.0, 0.0)


# --- przebieg dzienny ---


class _Store:
    def list(self) -> list[Account]:
        return [
            Account("osoba-1", "Osoba 1", refresh_token="r"),
            Account("osoba-3", "Osoba 3", refresh_token="r", chain="kaufland"),
            Account("osoba-4", "Osoba 4", refresh_token="r", chain="kaufland"),
            Account("osoba-5", "Osoba 5", chain="kaufland"),
        ]


class _Runner(FakeRunner):
    def __init__(self, log: list[str], broken: str = "") -> None:
        super().__init__(log)
        self.broken = broken

    async def run_all(
        self, accounts: list[tuple[str, str]], *, dry_run: bool, auto: bool = True
    ) -> dict[str, Any]:
        if auto:
            return await super().run_all(accounts, dry_run=dry_run)
        ((slug, _),) = accounts
        if slug == self.broken:
            raise RuntimeError("awaria")
        self.log.append(f"kaufland {slug} próbnie={dry_run}")
        return {"Osoba 3": object()}


async def test_daily_job_fetches_kaufland_without_activation_and_notification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log: list[str] = []
    pushes: list[tuple[str, str]] = []

    async def send(session: Any, message: tuple[str, str], **_: Any) -> bool:
        pushes.append(message)
        return True

    monkeypatch.setattr(notify, "send", send)
    watched = WatchedCoupon("osoba-4", "G1", "Mleko testowe", "-50%", date.today() + timedelta(days=3))
    history = FakeHistory({"k:5900000000017"}, [watched])
    job = DailyJob(
        _Store(),  # type: ignore[arg-type]
        FakeSync(log),  # type: ignore[arg-type]
        _Runner(log, broken="osoba-3"),  # type: ignore[arg-type]
        FakeRewards(log),  # type: ignore[arg-type]
        FakePromotions(log),  # type: ignore[arg-type]
        history,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        dry_run=False,
    )
    await job()
    assert [line for line in log if line.startswith("kaufland")] == ["kaufland osoba-4 próbnie=False"]
    assert "kupony [('osoba-1', 'Osoba 1')] próbnie=False" in log
    assert "nagrody [('osoba-1', 'Osoba 1')]" in log
    assert any(e[0] == "coupons" and e[1] == "error" and e[3]["account"] == "osoba-3" for e in history.events)
    morning = pushes[0]
    assert "Osoba 3" not in json.dumps(morning) and "Osoba 4" not in json.dumps(morning)
    assert any("Mleko testowe" in body and "Osoba 4 (Kaufland)" in body for _, body in pushes[1:])


# --- panel ---


def _accounts(client: TestClient, *chains: tuple[str, str]) -> History:
    state: Any = client.app.state  # type: ignore[attr-defined]
    store: AccountStore = state.service.store
    for label, chain in chains:
        acc = store.create(label, chain=chain)
        store.save_tokens(acc.slug, {"access_token": "a", "refresh_token": "r"})
    history: History = state.history
    return history


def _save_kaufland(history: History, slug: str, *coupons: dict[str, Any]) -> None:
    history.save_coupons(slug, parse_coupons(to_payload(_list(*coupons), KEYS, NOW)), "t1")


def test_coupons_are_split_by_store(client: TestClient) -> None:
    history = _accounts(client, ("Osoba 1", "lidl"), ("Osoba 2", "biedronka"), ("Osoba 3", "kaufland"))
    milk = _coupon("B", name="Kupon na mleko", endDate="2099-04-01T00:00:00")
    _save_kaufland(history, "osoba-3", _coupon("S", name="Inny kupon", productImage=None), milk)

    lidl = client.get("/kupony").text
    assert 'href="/kaufland"' in lidl and "Kauflanda aktywujesz" not in lidl
    assert "Kupon na mleko" not in lidl and "kupony-osoba-3" not in lidl
    assert "kupony-osoba-2" not in lidl  # konto Biedronki nie ma karty kuponów

    page = client.get("/kaufland").text
    assert 'class="stack chain-kaufland"' in page and 'data-chain="kaufland" aria-current="page"' in page
    assert "Osoba 3 · aktywne 0 z 2" in page and "(Kaufland)" not in page
    assert "data-tab aria-controls" not in page and "hidden>" not in page  # jedno konto bez zakładek
    assert "kupony-osoba-1" not in page and "Efekt kuponów" not in page
    assert page.index("Kupon na mleko") < page.index("Inny kupon")  # dopasowane na górze
    assert page.count("kupujesz") == 1
    assert 'hx-post="/kupony/osoba-3/B/aktywuj"' in page
    assert 'id="k-osoba-3-B"' in page and 'id="kt-sum-osoba-3"' in page  # cele podmiany po „Aktywuj”
    assert "Tylko dzisiaj" not in page and 'hx-trigger="every 3s"' not in page


def test_kaufland_page_tabs_for_two_accounts_and_today(client: TestClient) -> None:
    history = _accounts(client, ("Osoba 1", "kaufland"), ("Osoba 2", "kaufland"))
    tonight = datetime.now().astimezone().replace(hour=23, minute=59, second=59, microsecond=0)
    _save_kaufland(history, "osoba-1", _coupon("T", endDate=tonight.isoformat()))

    page = client.get("/kaufland").text
    assert page.count("data-tab aria-controls") == 2 and "wspólny" not in page
    assert "Tylko dzisiaj" in page
    assert "pojawią się po pierwszym sprawdzeniu" in page  # drugie konto jeszcze bez kuponów


def test_kaufland_page_needs_account_and_activation_returns_there(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = client.get("/kaufland", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/kupony"
    assert 'href="/kaufland"' not in client.get("/kupony").text
    part = client.get("/kaufland", headers={"HX-Request": "true"})
    assert part.status_code == 200 and "kupony-osoba" not in part.text

    _accounts(client, ("Osoba 1", "kaufland"))

    async def activate_one(slug: str, promotion_id: str) -> bool:
        return True

    monkeypatch.setattr(client.app.state.runner, "activate_one", activate_one)  # type: ignore[attr-defined]
    r = client.post("/kupony/osoba-1/B/aktywuj", follow_redirects=False)
    assert r.headers["location"] == "/kaufland#kupony-osoba-1"


def test_web_wires_item_keys_from_history(client: TestClient) -> None:
    state: Any = client.app.state  # type: ignore[attr-defined]
    _bought(state.history)
    assert state.service.item_keys() == KEYS
