"""Import historii paragonów: ręczny pełny (wszystkie lata) i dzienny (tylko bieżący rok + nowe).

Import jest sekwencyjny i z pauzą między paragonami (nie obciążamy API Lidla). Postęp żyje w bazie
(paragon bez `detail_fetched` czeka w kolejce), więc przerwanie — błąd sieci, limit żądań, restart —
nic nie psuje, a kolejny przebieg bierze tylko to, co zostało.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic
from typing import Any, Protocol

import aiohttp

from .client.exceptions import LidlPlusAuthError, LidlPlusCannotConnect, LidlPlusError
from .fx import NbpRates, currency_code
from .history import History, elapsed_ms
from .receipt import parse_detail, sanitize_detail
from .receipt_biedronka import parse_biedronka
from .receipt_html import ParsedReceipt
from .receipt_kaufland import parse_kaufland, sanitize_kaufland
from .settings import COUNTRY

log = logging.getLogger(__name__)

MAX_YEAR_OFFSET = 10  # bezpiecznik; zwykle historia kończy się HTTP 400 przy yearOffset=6

# Wynik przebiegu dziennego/godzinnego (encja „Ostatni udany import”, ha_mqtt).
LAST_OK_KEY = "receipts_import_last_ok"
LAST_ATTEMPT_KEY = "receipts_import_last_attempt"
LAST_ERROR_KEY = "receipts_import_last_error"
DAILY_ERROR_KEY = "receipts_import_daily_error"  # błąd porannego przebiegu (ten obejmuje `extra_countries`)
NO_HISTORY_ERROR = "brak kont z historią"


SKIPPED_STATUSES = (400, 403, 404)  # kraj bez konta/historii Lidl Plus: pomijany, nie przerywa konta


class TicketSource(Protocol):
    async def tickets(self, slug: str, year_offset: int, country: str = ...) -> list[dict[str, Any]]: ...

    async def ticket(self, slug: str, ticket_id: str, country: str = ...) -> dict[str, Any]: ...


@dataclass
class SyncProgress:
    running: bool = False
    done: int = 0
    total: int = 0
    error: str | None = None


@dataclass(frozen=True)
class SyncResult:
    new_tickets: int
    details: int
    skipped: int
    stopped: str | None
    unparsed: int = 0
    error_type: str | None = None  # nazwa typu wyjątku, bez treści


def is_fatal(err: LidlPlusError) -> bool:
    """Błąd, po którym dalsze żądania nie mają sensu (autoryzacja, sieć, limit, awaria serwera)."""
    if isinstance(err, (LidlPlusAuthError, LidlPlusCannotConnect)) or err.status is None:
        return True
    return err.status == 429 or err.status >= 500


class HistorySync:
    def __init__(
        self,
        source: TicketSource,
        history: History,
        *,
        pause: float = 2.5,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        after: Callable[[], Coroutine[Any, Any, None]] | None = None,
        extra_countries: tuple[str, ...] = (),
        rates: NbpRates | None = None,
        session: aiohttp.ClientSession | None = None,
        chain_of: Callable[[str], str] = lambda slug: "lidl",
    ) -> None:
        self._source = source
        self._chain_of = chain_of
        self._extra = extra_countries  # K1: dodatkowe kraje w przebiegu dziennym (i „Sprawdź teraz”)
        self._rates = rates or NbpRates(history)
        self._session = session
        self._history = history
        self._after_task: asyncio.Task[None] | None = None
        self._after = after  # po imporcie (E6: kategorie i plik dla Budżetu): ręcznym konta, porannym raz
        self._pause = pause
        self._sleep = sleep
        self._progress: dict[str, SyncProgress] = {}
        self._tasks: dict[str, asyncio.Task[SyncResult]] = {}

    @property
    def pause(self) -> float:
        return self._pause

    def progress(self, slug: str) -> SyncProgress:
        return self._progress.setdefault(slug, SyncProgress())

    def start(
        self,
        slug: str,
        *,
        full: bool,
        after: bool = True,
        quiet: bool = False,
        countries: tuple[str, ...] | None = None,
    ) -> bool:
        """Uruchamia import w tle (potem hook `after`); False, jeśli to konto już się synchronizuje.
        Bez `countries` bierze PL i kraje z opcji `extra_countries` (ręczny import historii z panelu)."""
        progress = self.progress(slug)
        if progress.running:
            return False
        progress.running = True
        countries = countries or (COUNTRY, *self._extra)
        self._tasks[slug] = asyncio.create_task(self._import(slug, full, after, quiet, countries))
        return True

    async def _import(
        self, slug: str, full: bool, after: bool, quiet: bool, countries: tuple[str, ...]
    ) -> SyncResult:
        result = await self.import_account(slug, full=full, quiet=quiet, countries=countries)
        if after:
            self._run_after()
        return result

    def _run_after(self) -> None:
        """Hook w tle: model językowy (do kilku minut) nie trzyma importu ani porannych kuponów."""
        if self._after is not None:
            self._after_task = asyncio.create_task(self._after())

    async def close(self) -> None:
        """Przerywa trwające importy (zamykanie add-onu); postęp zostaje w bazie."""
        tasks = [t for t in [*self._tasks.values(), self._after_task] if t is not None and not t.done()]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def wait(self, slug: str) -> SyncResult | None:
        task = self._tasks.get(slug)
        return await task if task else None

    async def run_daily(self, slugs: list[str]) -> None:
        """Dzienny przebieg; konta, których nikt jeszcze ręcznie nie zaimportował, pomija."""
        await self._run_accounts(slugs, quiet=False, countries=(COUNTRY, *self._extra))
        self._run_after()  # raz po wszystkich kontach

    async def _run_accounts(
        self, slugs: list[str], *, quiet: bool, countries: tuple[str, ...]
    ) -> list[SyncResult]:
        """Przebieg po kontach z historią; zapisuje wynik (LAST_*) i zwraca wyniki kont, które ruszyły.
        Sukces = wszystkie konta z historią zaimportowane i nieprzerwane; pominięte konto bez błędów
        pozostałych nic nie zapisuje. Przebieg godzinny (`quiet`, tylko PL)
        przy `extra_countries` nie zapisuje sukcesu po nieudanym porannym (błąd kraju dodatkowego zostaje)."""
        with_history = [slug for slug in slugs if self._history.ticket_count(slug) > 0]
        if not with_history:
            self._save_run([NO_HISTORY_ERROR])
            return []
        results: list[SyncResult] = []
        failures: list[str] = []
        for slug in with_history:
            if not self.start(slug, full=False, after=False, quiet=quiet, countries=countries):
                continue  # trwa ręczny import tego konta
            try:
                result = await self.wait(slug)
            except Exception as exc:  # błąd spoza LidlPlusError: porażka zapisana, wyjątek idzie dalej
                failures.append(f"{slug}: {type(exc).__name__}")
                self._save_run(failures)
                raise
            if result is None:
                continue
            results.append(result)
            if result.stopped:
                failures.append(f"{slug}: {result.error_type}")
        complete = len(results) == len(with_history)
        if quiet:
            complete = complete and not (self._extra and self._history.get_setting(DAILY_ERROR_KEY))
        elif failures or complete:
            self._history.set_setting(DAILY_ERROR_KEY, ", ".join(failures))
        if failures or complete:
            self._save_run(failures)
        return results

    def _save_run(self, failures: list[str]) -> None:
        now = datetime.now(UTC).isoformat(timespec="seconds")
        self._history.set_setting(LAST_ATTEMPT_KEY, now)
        self._history.set_setting(LAST_ERROR_KEY, ", ".join(failures))
        if not failures:
            self._history.set_setting(LAST_OK_KEY, now)

    async def run_hourly(self, slugs: list[str]) -> int:
        """Godzinny przebieg (E24): tylko paragony, bez kuponów i powiadomień. Konta bez historii i te,
        które już się synchronizują (ręczny import), pomija. Zwraca liczbę nowych paragonów (największa z: na
        liście, ze szczegółami); hook `after` (plik dla Budżetu, kategorie) idzie tylko, gdy coś przyszło."""
        results = await self._run_accounts(slugs, quiet=True, countries=(COUNTRY,))
        imported = sum(max(result.new_tickets, result.details) for result in results)
        if imported:
            self._run_after()
        return imported

    async def import_account(
        self, slug: str, *, full: bool, quiet: bool = False, countries: tuple[str, ...] = (COUNTRY,)
    ) -> SyncResult:
        progress = self.progress(slug)
        progress.running, progress.done, progress.total, progress.error = True, 0, 0, None
        new = details = skipped = unparsed = 0
        stopped: str | None = None
        error_type: str | None = None
        auth = False
        began = monotonic()
        chain = self._chain_of(slug)
        if chain != "lidl":
            countries = (COUNTRY,)  # Biedronka i Kaufland: tylko Polska
        try:
            try:
                new = await self._import_lists(slug, full, COUNTRY, chain)
                for country in countries:
                    if country != COUNTRY:
                        new += await self._import_lists(slug, full, country)
                pending = [(t, COUNTRY) for t in self._history.pending_details(slug)]
                if not quiet:  # godzinny przebieg: tylko PL
                    pending += self._history.pending_foreign_details(slug, tuple(countries))
                progress.total = len(pending)
                for ticket_id, ticket_country in pending:
                    if chain != "kaufland":  # jego szczegół jest już w pamięci z listy
                        await self._sleep(self._pause)
                    try:
                        detail = await self._source.ticket(slug, ticket_id, ticket_country)
                    except LidlPlusError as err:
                        if is_fatal(err):
                            raise
                        skipped += 1
                        if err.status == 404 and self._history.keep_details(ticket_id):
                            continue
                        if (
                            not quiet
                        ):  # godzinny przebieg: świeży paragon bywa jeszcze niegotowy — zostaje w kolejce
                            self._history.save_detail(
                                ticket_id, None, ParsedReceipt(), country=ticket_country
                            )
                        continue
                    if chain == "biedronka":
                        parsed, raw = parse_biedronka(detail), sanitize_detail(detail)
                    elif chain == "kaufland":
                        parsed, raw = parse_kaufland(detail), sanitize_kaufland(detail)
                    else:
                        parsed, raw = parse_detail(detail, ticket_country), sanitize_detail(detail)
                    if not self._history.save_detail(
                        ticket_id,
                        _store_name(detail),
                        parsed,
                        raw=raw,
                        country=ticket_country,
                    ):
                        unparsed += 1
                    details += 1
                    progress.done = details
            except LidlPlusError as err:
                stopped = str(err) or type(err).__name__
                error_type = type(err).__name__
                auth = isinstance(err, LidlPlusAuthError)
                progress.error = stopped
                log.warning("Import konta %s przerwany: %s", slug, stopped)
        finally:
            progress.running = False
        if quiet and not (new or details) and (not stopped or auth):
            # godzinny przebieg bez nowości; wygasłą sesję zgłasza poranny przebieg, nie 17 wpisów dziennie
            return SyncResult(new, details, skipped, stopped, unparsed, error_type)
        log.info(
            "Import konta %s: %d nowych, %d szczegółów, %d pominiętych, %d nierozpoznanych",
            slug, new, details, skipped, unparsed,
        )  # fmt: skip
        self._history.log_event(
            "sync",
            "error" if stopped else "ok",
            f"Import {slug}: {new} nowych, {details} szczegółów"
            + (f", przerwany: {stopped}" if stopped else ""),
            {"account": slug, "auth": auth, "new": new, "details": details, "stopped": stopped},
            duration_ms=elapsed_ms(began),
        )
        return SyncResult(new, details, skipped, stopped, unparsed, error_type)

    async def _import_lists(self, slug: str, full: bool, country: str = COUNTRY, chain: str = "lidl") -> int:
        new = 0
        for offset in range(MAX_YEAR_OFFSET if full else 1):
            try:
                batch = await self._source.tickets(slug, offset, country=country)
            except LidlPlusError as err:
                if err.status == 400 and offset > 0:
                    break  # koniec historii
                if country != COUNTRY and err.status in SKIPPED_STATUSES:
                    log.info("Konto %s: kraj %s pominięty (HTTP %s)", slug, country, err.status)
                    break
                raise
            if country == COUNTRY:
                new += self._history.upsert_tickets(slug, batch, chain=chain)
                continue
            codes = [(currency_code(t.get("currency"), country), str(t["date"])[:10]) for t in batch]
            await self._rates.prefetch(codes, self._session)
            new += self._history.upsert_tickets(slug, batch, country, self._rates.cached)
        return new


def _store_name(detail: dict[str, Any]) -> str | None:
    store = detail.get("store")
    name = store.get("name") if isinstance(store, dict) else None
    name = name or detail.get("store_name")
    return str(name) if name else None
