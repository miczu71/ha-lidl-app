"""Konto Kaufland przez usługę, synchronizację, katalog, plik dla Budżetu i panel."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import aiohttp
import pytest
from fastapi.testclient import TestClient
from kaufland_data import receipt

from lidl.accounts import AccountStore
from lidl.budget_feed import write_export
from lidl.client.exceptions import LidlPlusError
from lidl.history import History
from lidl.search import ean_of, search_all
from lidl.service import LidlService
from lidl.sync import HistorySync
from lidl.web.receipts import chain_where


class _FakeKaufland:
    instances: list[_FakeKaufland] = []
    rows: list[dict[str, Any]] = []

    def __init__(self, *_: Any) -> None:
        self.calls: list[str] = []
        _FakeKaufland.instances.append(self)

    async def transactions(self) -> list[dict[str, Any]]:
        self.calls.append("all")
        return list(_FakeKaufland.rows)

    async def ping(self) -> None:
        self.calls.append("ping")


def _service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: Any) -> tuple[LidlService, str]:
    store = AccountStore(tmp_path)
    acc = store.create("Osoba 3", chain="kaufland")
    store.save_tokens(acc.slug, {"access_token": "a", "refresh_token": "r"})
    _FakeKaufland.instances.clear()
    _FakeKaufland.rows = [receipt()]
    monkeypatch.setattr("lidl.service.KauflandApi", _FakeKaufland)
    return LidlService(store, session), acc.slug


async def test_service_lists_once_and_serves_receipts_from_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with aiohttp.ClientSession() as session:
        svc, slug = _service(tmp_path, monkeypatch, session)
        assert await svc.tickets(slug, 0) == [
            {
                "id": "k:R1",
                "date": "2026-03-04T17:05:09+01:00",
                "totalAmount": 40.0,
                "savings": 2.08,
                "couponsUsedCount": 0,
                "storeCode": "k:XX0001",
                "articlesCount": -1,
            }
        ]
        with pytest.raises(LidlPlusError) as err:
            await svc.tickets(slug, 1)
        assert err.value.status == 400
        assert (await svc.ticket(slug, "k:R1"))["id"] == "R1"
        api = _FakeKaufland.instances[0]
        assert api.calls == ["all"]
        _FakeKaufland.rows = [receipt(), receipt("R2")]
        with pytest.raises(LidlPlusError) as err:
            await svc.ticket(slug, "k:R2")  # brak na pobranej liście: bez ponownego pobierania
        assert err.value.status == 404 and api.calls == ["all"]
        await svc.check(slug)
        assert api.calls[-1] == "ping"


async def test_service_rejects_other_chain_calls_and_uses_kaufland_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with aiohttp.ClientSession() as session:
        svc, slug = _service(tmp_path, monkeypatch, session)
        for call in (svc.promotions(slug), svc.lotteries(slug), svc.activate(slug, "c"), svc.chain_api(slug)):
            with pytest.raises(LidlPlusError, match="not_supported"):
                await call
        assert "account.kaufland.com" in svc.begin_login(slug)


class _Source:
    def __init__(self) -> None:
        self.offsets: list[int] = []

    async def tickets(self, slug: str, year_offset: int, country: str = "PL") -> list[dict[str, Any]]:
        self.offsets.append(year_offset)
        assert country == "PL"
        if year_offset:
            raise LidlPlusError("http_400", status=400)
        return [{"id": "k:R1", "date": "2026-03-04T17:05:09+01:00", "totalAmount": 40.0, "savings": 2.08}]

    async def ticket(self, slug: str, ticket_id: str, country: str = "PL") -> dict[str, Any]:
        return receipt()


async def _imported(history: History) -> _Source:
    async def sleep(seconds: float) -> None:
        return None

    source = _Source()
    sync = HistorySync(
        source, history, pause=0, sleep=sleep, chain_of=lambda _: "kaufland", extra_countries=("CZ",)
    )
    result = await sync.import_account("osoba-3", full=True, countries=("PL", "CZ"))
    assert (result.new_tickets, result.details, result.stopped, result.unparsed) == (1, 1, None, 0)
    return source


async def test_import_stores_clean_copy_catalog_and_export(tmp_path: Path) -> None:
    history = History(tmp_path / "h.db")
    source = await _imported(history)
    assert source.offsets == [0, 1]
    detail = history.ticket("k:R1")
    assert detail is not None and detail.ticket.chain == "kaufland"
    assert [ln.product for ln in detail.lines][0] == "k:5900000000017"
    raw = history.raw_detail("k:R1")
    assert raw is not None and "receiptText" not in raw and "cardNumber" not in raw
    eans = [p["ean"] for p in history.catalog_products()]
    assert eans == ["5900000000017"]
    assert write_export(history, tmp_path / "receipts.json") == 1
    assert history.receipts_export()[0]["chain"] == "kaufland"
    assert ean_of("k:5900000000017") == "5900000000017" and ean_of("k:ser") is None
    assert search_all(history, "mleko", today=date(2026, 3, 5))[0].chain == "kaufland"
    history._db.execute("UPDATE tickets SET detail_version = 0")
    assert history.reparse(lambda _: pytest.fail("kopia Kauflanda nie ma wydruku")) == 0


def test_store_without_geo_and_stats_include_kaufland(tmp_path: Path) -> None:
    history = History(tmp_path / "h.db")
    history.upsert_tickets(
        "a", [{"id": "k:1", "date": "2026-03-04T10:00:00", "totalAmount": 1.0}], chain="kaufland"
    )
    with history._db:
        history._db.execute(
            "UPDATE tickets SET store_code = 'XX1', store_address = 'ul. A 1', store_locality = 'Miasto A'"
        )
    assert history.address_stores_without_geo("kaufland") == {"XX1": ("ul. A 1", "", "Miasto A")}
    history.save_store_geo([("XX1", 1.0, 2.0)], chain="kaufland")
    assert history.stores()[0].location == (1.0, 2.0)


@pytest.mark.parametrize(
    ("chain", "chains", "expected"),
    [
        (None, {"lidl", "biedronka", "kaufland"}, "w Lidlu, Biedronce i Kauflandzie"),
        (None, {"kaufland", "lidl"}, "w Lidlu i Kauflandzie"),
        (None, {"kaufland"}, "w Kauflandzie"),
        ("kaufland", {"lidl", "kaufland"}, "w Kauflandzie"),
        (None, set(), "w sklepach"),
    ],
)
def test_chain_where(chain: str | None, chains: set[str], expected: str) -> None:
    assert chain_where(chain, chains) == expected


def test_panel_account_login_and_code_exchange_error(client: TestClient) -> None:
    assert 'value="kaufland"' in client.get("/konta").text
    r = client.post("/accounts", data={"label": "Osoba 3", "chain": "kaufland"})
    assert r.status_code == 303
    page = client.get("/accounts/osoba-3/login").text
    assert "chain-kaufland" in page and "com.kaufland.kaufland://" in page and "Google" in page
    url = page.split('id="url" type="text" readonly value="')[1].split('"')[0].replace("&amp;", "&")
    assert parse_qs(urlparse(url).query)["response_type"] == ["code"]
    assert "Lidl" not in page.split("<main")[1].split("</main>")[0]
    assert "chain-tag--kaufland" in client.get("/konta").text
    bad = client.post("/accounts/osoba-3/login", data={"pasted": "com.kaufland.kaufland://x?error=1"})
    assert "Nie znalazłem kodu" in bad.text


def test_panel_filter_receipt_departments_and_points(client: TestClient) -> None:
    client.post("/accounts", data={"label": "Osoba 3", "chain": "kaufland"})
    history: History = client.app.state.history  # type: ignore[attr-defined]
    day = date.today().isoformat()
    history.upsert_tickets("osoba-3", [{"id": "l1", "date": f"{day}T10:00:00", "totalAmount": 10.0}])
    history.upsert_tickets(
        "osoba-3", [{"id": "k:R1", "date": f"{day}T11:00:00", "totalAmount": 40.0}], chain="kaufland"
    )
    from lidl.receipt_kaufland import parse_kaufland, sanitize_kaufland

    history.save_detail("k:R1", None, parse_kaufland(receipt()), raw=sanitize_kaufland(receipt()))
    only = client.get("/paragony?siec=kaufland").text
    assert "40,00 zł" in only and "10,00 zł" not in only
    month = client.get("/miesiace").text
    assert "w Lidlu i Kauflandzie" in month
    page = client.get("/paragony/k:R1").text
    assert "chain-kaufland" in page and "+12 pkt XTRA" in page
    assert page.index("Nabiał") < page.index("Mleko testowe") < page.index("Warzywa") < page.index("Pomidor")
    assert page.count('class="rl__dept"') == 2
    # Lidl i Kaufland porównują się w zakładce „Sieci” (E34.2)
    assert client.get("/sieci").status_code == 200 and 'href="/sieci"' in client.get("/rytm").text
    assert "Kaufland" in client.get("/rytm").text


async def test_receipt_gone_from_source_keeps_saved_items(tmp_path: Path) -> None:
    history = History(tmp_path / "h.db")
    source = await _imported(history)
    detail = history.ticket("k:R1")
    assert detail is not None
    history._db.execute("UPDATE tickets SET detail_version = 0")

    async def gone(slug: str, ticket_id: str, country: str = "PL") -> dict[str, Any]:
        raise LidlPlusError("http_404", status=404)

    source.ticket = gone  # type: ignore[method-assign]
    sync = HistorySync(source, history, pause=0, chain_of=lambda _: "kaufland")
    await sync.import_account("osoba-3", full=True)
    after = history.ticket("k:R1")
    assert after is not None and after.lines == detail.lines
    assert history.pending_details("osoba-3") == []


async def test_main_store_counts_only_lidl_receipts(tmp_path: Path) -> None:
    history = History(tmp_path / "h.db")
    await _imported(history)
    history._db.execute("UPDATE tickets SET store_code = 'k:PL0001'")
    assert history.main_store(today=date(2026, 3, 5)) is None


async def test_receipts_without_amounts_are_an_error_not_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with aiohttp.ClientSession() as session:
        svc, slug = _service(tmp_path, monkeypatch, session)
        broken = receipt()
        del broken["sum"]
        _FakeKaufland.rows = [broken]
        with pytest.raises(LidlPlusError, match="bad_shape"):
            await svc.tickets(slug, 0)
