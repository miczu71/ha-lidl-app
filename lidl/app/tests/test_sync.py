from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from lidl.client.exceptions import LidlPlusAuthError, LidlPlusCannotConnect, LidlPlusError
from lidl.history import History
from lidl.sync import (
    DAILY_ERROR_KEY,
    LAST_ATTEMPT_KEY,
    LAST_ERROR_KEY,
    LAST_OK_KEY,
    HistorySync,
)


def _html(art_id: str, name: str) -> str:
    attrs = f'class="article" data-art-id="{art_id}" data-unit-price="2,00" data-art-description="{name}"'
    return (
        f"<span {attrs}>{name}</span><span {attrs}>1 * 2.00 2.00 C</span>"
        '<span id="purchase_summary_5">Opakowania zwrotne suma           0,00</span>'
    )


class FakeSource:
    """Lata: offset -> paragony; offset spoza słownika kończy historię (HTTP 400)."""

    def __init__(self, years: dict[int, list[str]]) -> None:
        self.years = years
        self.list_calls: list[int] = []
        self.detail_calls: list[str] = []
        self.detail_countries: dict[str, str] = {}
        self.fail_detail: dict[str, Exception] = {}
        self.fail_list: Exception | None = None
        self.native: set[str] = set()
        self.empty: set[str] = set()

    async def tickets(self, slug: str, year_offset: int, country: str = "PL") -> list[dict[str, Any]]:
        self.list_calls.append(year_offset)
        if self.fail_list:
            raise self.fail_list
        if year_offset not in self.years:
            raise LidlPlusError("http_400", status=400)
        return [
            {
                "id": t,
                "date": f"{2026 - year_offset}-05-0{n + 1}T10:00:00+00:00",
                "totalAmount": 2.0,
                "articlesCount": 1,
            }
            for n, t in enumerate(self.years[year_offset])
        ]

    async def ticket(self, slug: str, ticket_id: str, country: str = "PL") -> dict[str, Any]:
        self.detail_calls.append(ticket_id)
        self.detail_countries[ticket_id] = country
        if ticket_id in self.fail_detail:
            raise self.fail_detail[ticket_id]
        if ticket_id in self.empty:
            return {"store": {"name": "Sklep X"}, "ticketType": "PDF"}
        if ticket_id in self.native:
            line = {
                "codeInput": "5901", "name": "Produkt N", "quantity": "2", "currentUnitPrice": "3,00",
                "originalAmount": "6,00", "discounts": [], "deposit": None, "isWeight": False,
            }  # fmt: skip
            return {
                "ticketType": "NATIVE", "store": {"id": "PL0001", "name": "Sklep X"},
                "date": "2026-03-01T10:00:00", "operatorId": "42", "itemsLine": [line],
            }  # fmt: skip
        return {"store": {"name": "Sklep X"}, "htmlPrintedReceipt": _html("1", f"Produkt {ticket_id}")}


@pytest.fixture
def history(tmp_path: Path) -> History:
    return History(tmp_path / "h.db")


def _sync(source: FakeSource, history: History) -> tuple[HistorySync, list[float]]:
    pauses: list[float] = []

    async def sleep(seconds: float) -> None:
        pauses.append(seconds)

    return HistorySync(source, history, pause=2.5, sleep=sleep), pauses


async def test_full_import_walks_years_until_http_400(history: History) -> None:
    src = FakeSource({0: ["a", "b"], 1: ["c"]})
    sync, pauses = _sync(src, history)
    result = await sync.import_account("osoba-1", full=True)
    assert src.list_calls == [0, 1, 2]
    assert (result.new_tickets, result.details, result.stopped) == (3, 3, None)
    assert history.pending_details("osoba-1") == []
    assert len(pauses) == 3
    assert [p.purchases for p in history.ranking()] == [3]


async def test_second_run_adds_nothing_and_fetches_no_details(history: History) -> None:
    src = FakeSource({0: ["a", "b"]})
    sync, _ = _sync(src, history)
    await sync.import_account("osoba-1", full=True)
    src.detail_calls.clear()
    result = await sync.import_account("osoba-1", full=True)
    assert (result.new_tickets, result.details) == (0, 0)
    assert src.detail_calls == []
    assert history.ticket_count() == 2


async def test_daily_mode_asks_only_for_current_year(history: History) -> None:
    src = FakeSource({0: ["a"], 1: ["b"]})
    sync, _ = _sync(src, history)
    await sync.import_account("osoba-1", full=False)
    assert src.list_calls == [0]


async def test_rate_limit_stops_import_and_resume_fetches_only_pending(history: History) -> None:
    src = FakeSource({0: ["a", "b", "c"]})
    src.fail_detail["b"] = LidlPlusError("http_429", status=429)
    sync, _ = _sync(src, history)
    first = await sync.import_account("osoba-1", full=True)
    assert first.stopped == "http_429" and first.details == 1
    assert len(history.pending_details("osoba-1")) == 2
    del src.fail_detail["b"]
    src.detail_calls.clear()
    second = await sync.import_account("osoba-1", full=True)
    assert second.stopped is None and second.details == 2
    assert src.detail_calls == ["b", "a"]  # kolejka od najnowszych


async def test_other_client_error_on_one_ticket_is_skipped_not_retried(history: History) -> None:
    src = FakeSource({0: ["a", "b"]})
    src.fail_detail["a"] = LidlPlusError("http_404", status=404)
    sync, _ = _sync(src, history)
    result = await sync.import_account("osoba-1", full=True)
    assert (result.details, result.skipped, result.stopped) == (1, 1, None)
    assert history.pending_details("osoba-1") == []


@pytest.mark.parametrize("error", [LidlPlusAuthError("unauthorized"), LidlPlusCannotConnect("timeout")])
async def test_auth_or_network_error_on_list_stops_cleanly(history: History, error: Exception) -> None:
    src = FakeSource({0: ["a"]})
    src.fail_list = error
    sync, _ = _sync(src, history)
    result = await sync.import_account("osoba-1", full=True)
    assert result.stopped == str(error) and result.new_tickets == 0


async def test_start_refuses_second_run_and_reports_progress(history: History) -> None:
    gate = asyncio.Event()
    src = FakeSource({0: ["a"]})
    original = src.tickets

    async def slow(slug: str, year_offset: int, country: str = "PL") -> list[dict[str, Any]]:
        await gate.wait()
        return await original(slug, year_offset, country)

    src.tickets = slow  # type: ignore[method-assign]
    sync, _ = _sync(src, history)
    assert sync.start("osoba-1", full=True) is True
    assert sync.start("osoba-1", full=True) is False
    assert sync.progress("osoba-1").running is True
    gate.set()
    await sync.wait("osoba-1")
    progress = sync.progress("osoba-1")
    assert (progress.running, progress.done, progress.error) == (False, 1, None)


async def test_daily_run_skips_accounts_never_imported(history: History) -> None:
    src = FakeSource({0: ["a"]})
    sync, _ = _sync(src, history)
    await sync.import_account("osoba-1", full=True)
    src.list_calls.clear()
    await sync.run_daily(["osoba-1", "osoba-2"])
    assert src.list_calls == [0]


async def test_native_receipts_are_parsed_by_ticket_format(history: History) -> None:
    src = FakeSource({0: ["a", "b"]})
    src.native = {"a"}
    sync, _ = _sync(src, history)
    result = await sync.import_account("osoba-1", full=True)
    assert result.unparsed == 0
    assert {r.art_id for r in history.ranking()} == {"1", "n:5901"}


async def test_receipt_with_unknown_format_is_counted_as_unparsed(history: History) -> None:
    src = FakeSource({0: ["a", "b"]})
    src.empty = {"a"}
    sync, _ = _sync(src, history)
    result = await sync.import_account("osoba-1", full=True)
    assert (result.details, result.unparsed) == (2, 1)
    assert history.savings_kpi().unparsed == 1


async def test_import_stores_envelope_and_a_sanitized_raw_copy(history: History) -> None:
    src = FakeSource({0: ["a"]})
    src.native = {"a"}
    sync, _ = _sync(src, history)
    await sync.import_account("osoba-1", full=True)
    row = history.ticket_row("a")
    assert row is not None and row["purchased_at"] == "2026-03-01T10:00:00" and row["store_code"] == "PL0001"
    raw = history.raw_detail("a")
    assert raw is not None and raw["ticketType"] == "NATIVE" and "operatorId" not in raw


async def test_after_hook_once_per_manual_import_and_once_per_daily_run(history: History) -> None:
    calls: list[int] = []

    async def after() -> None:
        calls.append(history.ticket_count())

    async def no_sleep(_: float) -> None:
        return None

    sync = HistorySync(FakeSource({0: ["a"]}), history, sleep=no_sleep, after=after)
    assert sync.start("osoba-1", full=True)
    await sync.wait("osoba-1")
    await asyncio.sleep(0)  # hook idzie w tle
    assert calls == [1]  # po zapisaniu paragonów
    history.upsert_tickets("osoba-2", [{"id": "b", "date": "2026-01-01T10:00:00+00:00"}])
    await sync.run_daily(["osoba-1", "osoba-2"])
    await asyncio.sleep(0)
    assert len(calls) == 2  # dwa konta, jeden hook


async def test_import_result_lands_in_event_log(history: History) -> None:
    src = FakeSource({0: ["a", "b"]})
    src.fail_detail["a"] = LidlPlusAuthError("unauthorized")
    sync, _ = _sync(src, history)
    await sync.import_account("osoba-1", full=False)
    (event,) = history.events(datetime(2000, 1, 1), area="sync")
    assert event.level == "error"
    assert event.detail == {
        "account": "osoba-1",
        "auth": True,
        "new": 2,
        "details": 1,
        "stopped": "unauthorized",
    }


async def test_hourly_run_is_silent_when_nothing_is_new(history: History) -> None:
    calls: list[int] = []

    async def after() -> None:
        calls.append(1)

    async def no_sleep(_: float) -> None:
        return None

    src = FakeSource({0: ["a"]})
    sync = HistorySync(src, history, sleep=no_sleep, after=after)
    await sync.import_account("osoba-1", full=True)
    history.log_event("sync", "ok", "poprzedni wpis")
    assert await sync.run_hourly(["osoba-1"]) == 0
    await asyncio.sleep(0)
    assert calls == []  # bez nowych paragonów nie ma pliku dla Budżetu ani kategorii AI
    assert len(history.events(datetime(2000, 1, 1), area="sync")) == 2  # import + poprzedni, bez godzinnego


async def test_hourly_run_imports_new_receipts_and_runs_hook_once(history: History) -> None:
    calls: list[int] = []

    async def after() -> None:
        calls.append(history.ticket_count())

    async def no_sleep(_: float) -> None:
        return None

    src = FakeSource({0: ["a"]})
    sync = HistorySync(src, history, sleep=no_sleep, after=after)
    await sync.import_account("osoba-1", full=True)
    src.years[0].append("b")
    assert await sync.run_hourly(["osoba-1"]) == 1  # jeden nowy paragon
    await asyncio.sleep(0)
    assert len(calls) == 1 and calls[0] == 2  # hook po zapisaniu paragonów
    assert await sync.run_hourly(["osoba-1"]) == 0
    await asyncio.sleep(0)
    assert len(calls) == 1  # drugi przebieg bez nowości nie woła hooka
    assert len(history.events(datetime(2000, 1, 1), area="sync")) == 2  # pełny import + godzina z nowością


async def test_hourly_run_skips_unimported_and_busy_accounts(history: History) -> None:
    src = FakeSource({0: ["a"]})
    sync, _ = _sync(src, history)
    await sync.import_account("osoba-1", full=True)
    src.list_calls.clear()
    sync.progress("osoba-1").running = True  # ręczny import w toku
    assert await sync.run_hourly(["osoba-1", "osoba-2"]) == 0
    assert src.list_calls == []


async def test_hourly_run_logs_errors_even_when_quiet(history: History) -> None:
    src = FakeSource({0: ["a"]})
    sync, _ = _sync(src, history)
    await sync.import_account("osoba-1", full=True)
    src.fail_list = LidlPlusCannotConnect("timeout")
    await sync.run_hourly(["osoba-1"])
    last = history.events(datetime(2000, 1, 1), area="sync")[0]
    assert last.level == "error" and last.detail["auth"] is False


async def test_hourly_run_does_not_repeat_auth_failures_in_the_event_log(history: History) -> None:
    src = FakeSource({0: ["a"]})
    sync, _ = _sync(src, history)
    await sync.import_account("osoba-1", full=True)
    before = len(history.events(datetime(2000, 1, 1), area="sync"))
    src.fail_list = LidlPlusAuthError("unauthorized")
    for _ in range(3):
        await sync.run_hourly(["osoba-1"])
    assert len(history.events(datetime(2000, 1, 1), area="sync")) == before  # sesję pokazuje poranny przebieg


async def test_hourly_run_leaves_a_receipt_with_unavailable_detail_pending(history: History) -> None:
    src = FakeSource({0: ["a"]})
    sync, _ = _sync(src, history)
    await sync.import_account("osoba-1", full=True)
    src.years[0].append("b")
    src.fail_detail["b"] = LidlPlusError(
        "http_404", status=404
    )  # świeży paragon, szczegóły jeszcze niegotowe
    assert await sync.run_hourly(["osoba-1"]) == 1  # nowy paragon na liście liczy się mimo braku szczegółów
    assert history.pending_details("osoba-1") == ["b"]  # nie zapisany jako pusty — wróci w kolejnym przebiegu
    del src.fail_detail["b"]
    assert await sync.run_hourly(["osoba-1"]) == 1
    assert history.pending_details("osoba-1") == []


class CzSource(FakeSource):
    """Polska pusta, CZ: ten sam paragon w CZK na offsetach 0 i 1 (duplikat), potem koniec historii."""

    def __init__(self, cz_status: int | None = None) -> None:
        super().__init__({0: []})
        self.cz_status = cz_status
        self.cz_calls: list[int] = []

    async def tickets(self, slug: str, year_offset: int, country: str = "PL") -> list[dict[str, Any]]:
        if country == "PL":
            return await super().tickets(slug, year_offset)
        self.cz_calls.append(year_offset)
        if self.cz_status:
            raise LidlPlusError(f"http_{self.cz_status}", status=self.cz_status)
        if year_offset > 1:
            raise LidlPlusError("http_400", status=400)
        return [{"id": "cz-1", "date": "2026-05-04T10:00:00+00:00", "totalAmount": 100.0, "currency": "CZK"}]


class FakeRates:
    def __init__(self, history: History) -> None:
        from lidl.fx import NbpRates

        async def fetch(url: str, session: Any) -> dict[str, Any] | None:
            return {"rates": [{"mid": 0.2}]}

        self.rates = NbpRates(history, fetch)


async def test_import_account_pulls_extra_country_with_pln_total(history: History) -> None:
    src = CzSource()
    history.upsert_tickets("a", [{"id": "pl-1", "date": "2026-05-01T10:00:00+00:00", "totalAmount": 2.0}])
    sync = HistorySync(src, history, sleep=lambda s: asyncio.sleep(0), rates=FakeRates(history).rates)
    result = await sync.import_account("a", full=True, countries=("PL", "CZ"))
    assert src.cz_calls == [0, 1, 2]
    assert result.new_tickets == 1
    row = history._db.execute(
        "SELECT total, total_orig, currency, country FROM tickets WHERE id = 'cz-1'"
    ).fetchone()
    assert row == (20.0, 100.0, "CZK", "CZ")
    assert src.detail_calls == ["pl-1", "cz-1"]  # K2: szczegóły także zagraniczne (kraj z wiersza)
    assert src.detail_countries == {"pl-1": "PL", "cz-1": "CZ"}


async def test_quiet_run_fetches_only_polish_details(history: History) -> None:
    src = CzSource()
    history.upsert_tickets("a", [{"id": "pl-1", "date": "2026-05-01T10:00:00+00:00", "totalAmount": 2.0}])
    sync = HistorySync(src, history, sleep=lambda s: asyncio.sleep(0), rates=FakeRates(history).rates)
    await sync.import_account("a", full=True, quiet=True, countries=("PL", "CZ"))
    assert src.detail_calls == ["pl-1"]


async def test_import_account_ignores_polish_only_by_default(history: History) -> None:
    src = CzSource()
    sync = HistorySync(src, history, sleep=lambda s: asyncio.sleep(0))
    await sync.import_account("a", full=False)
    assert src.cz_calls == []


@pytest.mark.parametrize("status", [400, 403, 404])
async def test_country_refusal_is_skipped_not_fatal(history: History, status: int) -> None:
    src = CzSource(cz_status=status)
    sync = HistorySync(src, history, sleep=lambda s: asyncio.sleep(0))
    result = await sync.import_account("a", full=False, countries=("PL", "CZ"))
    assert result.stopped is None and result.new_tickets == 0


async def test_manual_start_includes_extra_countries(history: History) -> None:
    """Ręczny import historii (panel) bierze też kraje z `extra_countries`; bez opcji zostaje polski."""
    history.upsert_tickets("a", [{"id": "pl-1", "date": "2026-05-01T10:00:00+00:00", "totalAmount": 2.0}])
    src = CzSource()
    sync = HistorySync(
        src,
        history,
        sleep=lambda s: asyncio.sleep(0),
        extra_countries=("CZ",),
        rates=FakeRates(history).rates,
    )
    assert sync.start("a", full=False, after=False)
    await sync.wait("a")
    assert src.cz_calls == [0]
    plain = CzSource()
    sync = HistorySync(plain, history, sleep=lambda s: asyncio.sleep(0))
    assert sync.start("a", full=False, after=False)
    await sync.wait("a")
    assert plain.cz_calls == []


async def test_run_for_cz_skips_details_of_italian_receipt_already_stored(history: History) -> None:
    src = CzSource()
    history.upsert_tickets(
        "a",
        [{"id": "it-1", "date": "2026-05-02T10:00:00+00:00", "totalAmount": 50.0, "currency": "EUR"}],
        country="IT",
        fx=lambda cur, day: 4.3,
    )
    sync = HistorySync(src, history, sleep=lambda s: asyncio.sleep(0), rates=FakeRates(history).rates)
    await sync.import_account("a", full=False, countries=("CZ",))
    assert "it-1" not in src.detail_calls
    assert "cz-1" in src.detail_calls


class BiedronkaSource:
    """Atrapa listy Biedronki: offset 0 = świeże, 1 = archiwum, 2 = koniec (HTTP 400)."""

    def __init__(self) -> None:
        self.list_calls: list[int] = []
        self.fail_list: Exception | None = None

    async def tickets(self, slug: str, year_offset: int, country: str = "PL") -> list[dict[str, Any]]:
        self.list_calls.append(year_offset)
        if self.fail_list:
            raise self.fail_list
        if year_offset > 1:
            raise LidlPlusError("http_400", status=400)
        tid = "b:11" if year_offset == 0 else "b:22"
        return [
            {
                "id": tid,
                "date": "2026-10-05T19:39:20+02:00",
                "totalAmount": 7.0,
                "savings": 0,
                "couponsUsedCount": 0,
                "storeCode": None,
                "articlesCount": -1,
            }
        ]

    async def ticket(self, slug: str, ticket_id: str, country: str = "PL") -> dict[str, Any]:
        return {
            "id": ticket_id,
            "date": "2026-10-05T19:39:20+02:00",
            "total_price": 7.0,
            "store_id": "1234",
            "store_name": "Sklep X",
            "cashier_id": "7",
            "payments": [{"name": "Karta"}],
            "items": [
                {
                    "ean": "5900000000001",
                    "name": "Mleko",
                    "quantity": 2,
                    "unit_price": 3.0,
                    "total_price_without_discount": 6.0,
                    "total_discount": 0,
                    "total_price": 6.0,
                    "measure_unit": "SZT",
                },
                {"name": "Kaucja", "total_price": 1.0},
            ],
        }


def _bsync(source: Any, history: History) -> HistorySync:
    async def sleep(seconds: float) -> None:
        return None

    return HistorySync(source, history, pause=0, sleep=sleep, chain_of=lambda slug: "biedronka")


async def test_biedronka_import_walks_fresh_and_archive_until_end(history: History) -> None:
    src = BiedronkaSource()
    result = await _bsync(src, history).import_account("osoba-2", full=True)
    assert src.list_calls == [0, 1, 2]
    assert (result.new_tickets, result.details, result.stopped) == (2, 2, None)
    chains = dict(history._db.execute("SELECT id, chain FROM tickets").fetchall())
    assert chains == {"b:11": "biedronka", "b:22": "biedronka"}
    detail = history.ticket("b:11")
    assert detail is not None
    assert [(ln.product, ln.name, ln.total) for ln in detail.lines] == [("b:5900000000001", "Mleko", 6.0)]
    assert detail.deposit_charged == 1.0 and detail.payment == "Karta"
    row = history.ticket_row("b:11")
    assert row is not None and row["store_code"] == "1234" and row["store"] == "Sklep X"
    raw = history.raw_detail("b:11")
    assert raw is not None and "cashier_id" not in raw


async def test_biedronka_auth_error_stops_with_auth_flag(history: History) -> None:
    src = BiedronkaSource()
    src.fail_list = LidlPlusAuthError("unauthorized")
    result = await _bsync(src, history).import_account("osoba-2", full=True)
    assert result.stopped == "unauthorized"


async def test_default_chain_is_lidl(history: History) -> None:
    src = FakeSource({0: ["a"]})
    sync, _ = _sync(src, history)
    await sync.import_account("osoba-1", full=False)
    assert history._db.execute("SELECT chain FROM tickets").fetchall() == [("lidl",)]


class PerAccountSource(FakeSource):
    """Jak FakeSource, ale wyjątek tylko dla wskazanych kont."""

    def __init__(self, years: dict[int, list[str]], fail: dict[str, Exception] | None = None) -> None:
        super().__init__(years)
        self.fail = fail or {}

    async def tickets(self, slug: str, year_offset: int, country: str = "PL") -> list[dict[str, Any]]:
        if slug in self.fail:
            self.list_calls.append(year_offset)
            raise self.fail[slug]
        batch = await super().tickets(slug, year_offset, country)
        return [{**t, "id": f"{slug}-{t['id']}"} for t in batch]  # id unikalne per konto


async def test_run_hourly_records_success(history: History) -> None:
    src = FakeSource({0: ["a"]})
    sync, _ = _sync(src, history)
    await sync.import_account("osoba-1", full=True)
    await sync.run_hourly(["osoba-1"])
    ok = history.get_setting(LAST_OK_KEY)
    assert ok is not None and ok.endswith("+00:00") and "T" in ok
    assert history.get_setting(LAST_ATTEMPT_KEY) == ok
    assert history.get_setting(LAST_ERROR_KEY) == ""


async def test_run_daily_records_success_even_if_one_account_has_no_history(history: History) -> None:
    src = FakeSource({0: ["a"]})
    sync, _ = _sync(src, history)
    await sync.import_account("osoba-1", full=True)  # osoba-2 nigdy nie importowana
    await sync.run_daily(["osoba-1", "osoba-2"])
    assert history.get_setting(LAST_OK_KEY) is not None
    assert history.get_setting(LAST_ERROR_KEY) == ""


async def test_failed_account_keeps_old_ok_and_stores_only_error_type(history: History) -> None:
    src = PerAccountSource({0: ["a"]})
    sync, _ = _sync(src, history)
    await sync.import_account("osoba-1", full=True)
    await sync.import_account("osoba-2", full=True)
    history.set_setting(LAST_OK_KEY, "2000-01-01T00:00:00+00:00")
    src.fail["osoba-2"] = LidlPlusAuthError("sekret w treści")
    await sync.run_daily(["osoba-1", "osoba-2"])
    assert history.get_setting(LAST_OK_KEY) == "2000-01-01T00:00:00+00:00"
    assert history.get_setting(LAST_ERROR_KEY) == "osoba-2: LidlPlusAuthError"
    assert history.get_setting(LAST_ATTEMPT_KEY) is not None


async def test_account_already_syncing_is_not_counted(history: History) -> None:
    src = FakeSource({0: ["a"]})
    sync, _ = _sync(src, history)
    await sync.import_account("osoba-1", full=True)
    sync.progress("osoba-1").running = True  # trwa ręczny import
    await sync.run_daily(["osoba-1"])
    assert history.get_setting(LAST_ATTEMPT_KEY) is None
    assert history.get_setting(LAST_OK_KEY) is None


async def test_no_account_with_history_is_a_failure(history: History) -> None:
    sync, _ = _sync(FakeSource({0: ["a"]}), history)
    await sync.run_daily(["osoba-1"])
    assert history.get_setting(LAST_OK_KEY) is None
    assert history.get_setting(LAST_ERROR_KEY) == "brak kont z historią"
    assert history.get_setting(LAST_ATTEMPT_KEY) is not None


async def test_non_lidl_error_records_failure_and_reraises(history: History) -> None:
    src = PerAccountSource({0: ["a"]})
    sync, _ = _sync(src, history)
    await sync.import_account("osoba-1", full=True)
    await sync.import_account("osoba-2", full=True)
    history.set_setting(LAST_OK_KEY, "2000-01-01T00:00:00+00:00")
    src.fail["osoba-2"] = RuntimeError("boom")
    with pytest.raises(RuntimeError):
        await sync.run_daily(["osoba-1", "osoba-2"])
    assert history.get_setting(LAST_OK_KEY) == "2000-01-01T00:00:00+00:00"
    assert history.get_setting(LAST_ERROR_KEY) == "osoba-2: RuntimeError"


async def test_skipped_account_blocks_success_of_the_others(history: History) -> None:
    src = PerAccountSource({0: ["a"]})
    sync, _ = _sync(src, history)
    await sync.import_account("osoba-1", full=True)
    await sync.import_account("osoba-2", full=True)
    history.set_setting(LAST_ERROR_KEY, "osoba-2: LidlPlusAuthError")
    sync.progress("osoba-2").running = True  # trwa ręczny import
    await sync.run_hourly(["osoba-1", "osoba-2"])
    assert history.get_setting(LAST_OK_KEY) is None
    assert history.get_setting(LAST_ERROR_KEY) == "osoba-2: LidlPlusAuthError"


async def test_hourly_run_records_expired_session(history: History) -> None:
    src = PerAccountSource({0: ["a"]})
    sync, _ = _sync(src, history)
    await sync.import_account("osoba-1", full=True)
    history.set_setting(LAST_OK_KEY, "2000-01-01T00:00:00+00:00")
    src.fail["osoba-1"] = LidlPlusAuthError("wygasła")
    assert await sync.run_hourly(["osoba-1"]) == 0
    assert history.get_setting(LAST_OK_KEY) == "2000-01-01T00:00:00+00:00"
    assert history.get_setting(LAST_ERROR_KEY) == "osoba-1: LidlPlusAuthError"


async def test_hourly_success_advances_with_extra_countries_after_clean_morning(history: History) -> None:
    sync = HistorySync(FakeSource({0: ["a"]}), history, pause=0, extra_countries=("CZ",))
    await sync.import_account("osoba-1", full=True)
    await sync.run_hourly(["osoba-1"])
    assert history.get_setting(LAST_OK_KEY) is not None


async def test_hourly_success_does_not_clear_foreign_country_error(history: History) -> None:
    sync = HistorySync(FakeSource({0: ["a"]}), history, pause=0, extra_countries=("CZ",))
    await sync.import_account("osoba-1", full=True)
    history.set_setting(LAST_ERROR_KEY, "osoba-1: LidlPlusError")  # z porannego przebiegu
    history.set_setting(DAILY_ERROR_KEY, "osoba-1: LidlPlusError")
    await sync.run_hourly(["osoba-1"])
    assert history.get_setting(LAST_OK_KEY) is None
    assert history.get_setting(LAST_ERROR_KEY) == "osoba-1: LidlPlusError"
