"""Dzienny przebieg o stałej godzinie (opcja `run_time`, czas lokalny): paragony, promocje, kupony, nagrody,
powiadomienie; wieczorem (18:00) przypomnienie o zdrapkach wygasających dziś; 1. dnia miesiąca o 10:00
podsumowanie poprzedniego miesiąca (E19); co godzinę w godzinach sklepów sam import paragonów (E24)."""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time, timedelta
from time import monotonic
from typing import Any

import aiohttp

from . import notify, shelf_prices
from .accounts import AccountStore
from .chain_savings import ShakeResult
from .client.exceptions import LidlPlusAuthError
from .coupons import CouponRunner
from .geo import refresh_all_store_geo
from .history import History, elapsed_ms
from .promotions import Promotion, PromotionRunner
from .rewards import Rewards, RewardsRunner
from .shelf_prices import RefreshResult, ShelfOffer, shelf_offers
from .shopdays import is_shopping_day
from .sync import HistorySync
from .text import chain_of_code

log = logging.getLogger(__name__)

EVENING = time(18, 0)
MONTHLY = time(10, 0)  # po porannym imporcie paragonów (`run_time`)
EVENTS_KEEP = timedelta(days=30)  # dziennik zakładki Status (E23)
SYNC_HOURS = range(7, 24)  # pełne godziny godzinnego importu paragonów (E24): 7:00 … 23:00
STATUS_LABELS = {"activated": "aktywowane", "would": "aktywowałbym", "failed": "nieudane"}


def fmt_decisions(statuses: dict[str, int]) -> str:
    """„aktywowane 5, nieudane 1” — nowe decyzje przebiegu; „bez zmian”, gdy żadnej."""
    return ", ".join(f"{STATUS_LABELS.get(k, k)} {n}" for k, n in statuses.items()) or "bez zmian"


def seconds_until(now: datetime, at: time) -> float:
    """Sekundy do najbliższego `at` po `now` (gdy dziś już minęło albo trwa — jutro)."""
    target = datetime.combine(now.date(), at)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


async def scheduled_loop(
    seconds_until_next: Callable[[datetime], float],
    job: Callable[[], Awaitable[None]],
    *,
    now: Callable[[], datetime],
    sleep: Callable[[float], Awaitable[None]],
    label: str,
) -> None:
    """Wspólna pętla harmonogramu: czeka `seconds_until_next(now())` i uruchamia `job`; błąd jednego
    przebiegu (logowany jako `label`) nie zatrzymuje kolejnych."""
    while True:
        await sleep(seconds_until_next(now()))
        try:
            await job()
        except Exception:
            log.exception("%s nieudany", label)


async def at_time_loop(
    at: time,
    job: Callable[[], Awaitable[None]],
    *,
    now: Callable[[], datetime] = datetime.now,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Codziennie o `at` uruchamia `job`; błąd jednego przebiegu nie zatrzymuje kolejnych."""
    await scheduled_loop(lambda n: seconds_until(n, at), job, now=now, sleep=sleep, label="Dzienny przebieg")


def next_hour(now: datetime) -> datetime:
    """Najbliższa pełna godzina po `now`."""
    return now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)


def sync_due(at: datetime, run_time: time) -> bool:
    """Czy o pełnej godzinie `at` startuje godzinny import: godziny sklepów, dzień handlowy, a godzinę
    porannego przebiegu (`run_time`) zajmuje poranny import."""
    return at.hour in SYNC_HOURS and at.hour != run_time.hour and is_shopping_day(at.date())


async def hourly_loop(
    job: Callable[[], Awaitable[None]],
    run_time: time,
    *,
    now: Callable[[], datetime] = datetime.now,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """O każdej pełnej godzinie sklepów uruchamia `job`; błąd jednego przebiegu nie zatrzymuje kolejnych."""
    target = datetime.min
    while True:
        started = now()
        # budzik bywa o ułamek sekundy za wcześnie — wtedy `started` jest jeszcze przed `target`
        target = next_hour(max(started, target))
        await sleep((target - started).total_seconds())
        if not sync_due(target, run_time):
            continue
        try:
            await job()
        except Exception:
            log.exception("Godzinny import nieudany")


def _unsent(prefix: str, promos: list[Promotion], sent: set[str]) -> dict[str, Promotion]:
    """Promocje jeszcze niezgłoszone, po kluczu w `watched_sent` (`<prefix>:<kod>:<start>`)."""
    return {k: p for p in promos if (k := f"{prefix}:{p.art_id}:{p.start.isoformat()}") not in sent}


def _watched_code(watched: set[str], ean: str) -> str | None:
    """Kod obserwowanego produktu dla EAN-u (`b:` albo `n:`); `None`, gdy nieobserwowany."""
    return next((c for c in (f"b:{ean}", f"n:{ean}") if c in watched), None)


class DailyJob:
    """Nowe paragony i promocje, potem kupony i nagrody wszystkich połączonych kont i jedno powiadomienie."""

    def __init__(
        self,
        store: AccountStore,
        sync: HistorySync,
        runner: CouponRunner,
        rewards: RewardsRunner,
        promotions: PromotionRunner,
        history: History,
        session: aiohttp.ClientSession,
        *,
        dry_run: bool,
        shakeomat: Callable[[], Awaitable[list[ShakeResult]]] | None = None,
        shelf: Callable[[], Awaitable[RefreshResult | None]] | None = None,
    ) -> None:
        self._shakeomat = shakeomat  # E28.5.4: tylko przy opcji biedronka_auto_shakeomat
        self._shelf = shelf  # E29.3: ceny półkowe Biedronki (bez sklepu w ustawieniach → None)
        self._store, self._sync, self._runner, self._rewards = store, sync, runner, rewards
        self._promotions, self._history = promotions, history
        self._session = session
        self.dry_run = dry_run
        self.last_check: datetime | None = None
        self.running = False  # kupony w toku (rano); panel odświeża się wtedy sam
        self.in_progress = False  # cały poranny przebieg w toku (zakładka Status)

    def _accounts(self) -> list[tuple[str, str]]:
        """Połączone konta Lidla: kupony i nagrody Lidl Plus (Biedronka ich nie ma)."""
        return [(a.slug, a.label) for a in self._store.list() if a.connected and a.chain == "lidl"]

    def _kaufland_accounts(self) -> list[tuple[str, str]]:
        """Połączone konta Kauflanda (nazwa z siecią): kupony tylko pobierane, bez aktywacji."""
        return [
            (a.slug, a.display_label) for a in self._store.list() if a.connected and a.chain == "kaufland"
        ]

    def _import_slugs(self) -> list[str]:
        """Wszystkie połączone konta (obie sieci): import paragonów."""
        return [a.slug for a in self._store.list() if a.connected]

    async def __call__(self) -> None:
        """Przebieg z wpisem w dzienniku (E23): wynik kroków albo krok, na którym przerwał."""
        began = monotonic()
        self._history.prune_events(datetime.now() - EVENTS_KEEP)
        accounts = self._accounts()
        report: dict[str, Any] = {"run": "morning", "accounts": len(accounts)}
        step = "paragony"
        self.in_progress = True
        try:
            await self._sync.run_daily(self._import_slugs())
            self._history.warm()  # nowe paragony unieważniły wyniki zakładek
            step = "promocje"
            await self._promotions.refresh()
            if self._shelf is not None:
                step = "ceny"  # przed obserwowanymi (`_watched` czyta zapisane ceny półkowe)
                await self._morning_shelf(self._shelf)
            step = "kupony"  # z nagrodami i powiadomieniem
            report.update(await self._coupons(accounts))
            if self._shakeomat is not None:
                step = "shakeomat"  # po imporcie: migawka ma dzisiejszą ofertę
                try:
                    await self._morning_shakeomat(self._shakeomat)
                except Exception as err:  # push/etykiety nie mogą zatrzymać geokodowania sklepów
                    log.exception("Shakeomat Biedronki: krok poranny nieudany")
                    self._history.log_event(
                        "daily",
                        "error",
                        f"Shakeomat Biedronki: {type(err).__name__}: {err}",
                        {"run": "shakeomat"},
                    )
            step = "sklepy"  # nowy sklep z dzisiejszych paragonów, na końcu
            await refresh_all_store_geo(self._session, self._history)
        except Exception as err:
            self._history.log_event(
                "daily", "error", f"Poranny przebieg przerwany ({step}): {type(err).__name__}: {err}",
                {**report, "step": step}, duration_ms=elapsed_ms(began),
            )  # fmt: skip
            raise
        finally:
            self.in_progress = False
        self._history.log_event(
            "daily", "ok",
            f"Poranny przebieg: kupony {fmt_decisions(report['coupons'])}, promocje {report['promotions']}, "
            + ("powiadomienie wysłane" if report["notified"] else "bez powiadomienia"),
            report, duration_ms=elapsed_ms(began),
        )  # fmt: skip

    async def _morning_shakeomat(self, run: Callable[[], Awaitable[list[ShakeResult]]]) -> None:
        labels = {a.slug: a.label for a in self._store.list()}
        message = notify.compose_shakeomat(await run(), labels)
        if message:
            await notify.send(self._session, message, tag=notify.TAG_SHAKEOMAT)

    async def _morning_shelf(self, run: Callable[[], Awaitable[RefreshResult | None]]) -> None:
        """Ceny półkowe Biedronki (E29.3): błąd nie zatrzymuje porannego przebiegu."""
        try:
            await run()
        except LidlPlusAuthError:
            self._history.log_event(
                "shelf", "error", "Ceny półkowe Biedronki: wymagane ponowne logowanie", {"run": "shelf"}
            )
        except Exception as err:
            log.exception("Ceny półkowe Biedronki: krok poranny nieudany")
            self._history.log_event(
                "daily", "error", f"Ceny półkowe Biedronki: {type(err).__name__}: {err}", {"run": "shelf"}
            )

    async def hourly(self) -> None:
        """Godzinny import paragonów (E24): bez kuponów i powiadomień; pomija, gdy trwa poranny przebieg.
        Nowe paragony unieważniają wyniki zakładek (jak po porannym imporcie)."""
        if self.in_progress:
            return
        if await self._sync.run_hourly(self._import_slugs()):
            self._history.warm()

    async def refresh_rewards(self) -> dict[str, Rewards]:
        """Nagrody połączonych kont (też przy starcie add-onu, żeby panel nie czekał do rana)."""
        return await self._rewards.run_all(self._accounts())

    async def evening(self) -> None:
        """Zdrapki wygasające dziś — osobne powiadomienie (nie zastępuje porannego)."""
        message = notify.compose_expiring(await self.refresh_rewards(), date.today())
        sent = await notify.send(self._session, message, tag=notify.TAG_SCRATCH) if message else False
        summary = (
            "przypomnienie wysłane" if sent else "nieudane" if message else "brak zdrapek wygasających dziś"
        )
        level = "warn" if message and not sent else "ok"
        self._history.log_event("daily", level, f"Zdrapki 18:00: {summary}", {"run": "evening"})

    async def monthly(self, today: date | None = None) -> None:
        """1. dnia miesiąca podsumowanie poprzedniego; raz (klucz `s:<RRRR-MM>` w `watched_sent`), bez
        powiadomienia, gdy w miesiącu nie było zakupów."""
        today = today or date.today()
        if today.day != 1:
            return
        month = (today - timedelta(days=1)).strftime("%Y-%m")
        key = f"s:{month}"
        if key in self._history.watched_sent_keys():
            return
        summary = self._history.month_summary(month)
        if summary and await notify.send(
            self._session,
            notify.compose_month(summary, self._history.month_chain_totals(month)),
            tag=notify.TAG_MONTH,
        ):
            self._history.mark_watched_sent([key], datetime.now().isoformat())
            self._history.log_event("daily", "ok", f"Podsumowanie {month}: wysłane", {"run": "month"})

    async def _coupons(self, accounts: list[tuple[str, str]]) -> dict[str, Any]:
        """Kupony, nagrody i poranne powiadomienie; zwraca wyniki do wpisu w dzienniku."""
        self.running = True
        try:
            results = await self._runner.run_all(accounts, dry_run=self.dry_run)
            rewards = await self._rewards.run_all(accounts)
            self.last_check = datetime.now()
            promos = self._promotions.active(date.today())
            sent = self._history.watched_sent_keys()
            fresh = _unsent("m", promos, sent)  # poranne: każda promocja raz, choć trwa kilka dni
            try:
                bdr = notify.bdr_line(self._history.savings_list(), date.today())
            except Exception:  # dodatkowa linia nie może zatrzymać głównego powiadomienia
                log.exception("Linia Biedronki w powiadomieniu nieudana")
                bdr = None
            message = notify.compose(
                results, rewards, dry_run=self.dry_run, promos=list(fresh.values()), bdr=bdr
            )
            notified = await notify.send(self._session, message) if message else False
            if notified and not self.dry_run:
                self._history.mark_watched_sent(fresh, datetime.now().isoformat())
            kaufland = self._kaufland_accounts()
            await self._kaufland_coupons(kaufland)
        finally:
            self.running = False
        await self._watched(dict(accounts + kaufland), promos, sent)
        statuses = Counter(a.status for r in results.values() for a in r.activations if a.new)
        return {
            "promotions": len(promos),
            "coupons": dict(statuses),
            "rewards": len(rewards),
            "notified": notified,
        }

    async def _kaufland_coupons(self, accounts: list[tuple[str, str]]) -> None:
        """Poza wynikami: bez porannego powiadomienia i oceny karty. Błąd jednego konta nie zatrzymuje
        pozostałych ani przebiegu."""
        for slug, label in accounts:
            try:
                await self._runner.run_all([(slug, label)], dry_run=self.dry_run, auto=False)
            except Exception as err:
                log.exception("Kupony Kauflanda konta %s: przebieg nieudany", slug)
                self._history.log_event(
                    "coupons", "error", f"Kupony {slug}: przebieg przerwany ({type(err).__name__})",
                    {"account": slug, "auth": False},
                )  # fmt: skip

    async def _watched(self, labels: dict[str, str], promos: list[Promotion], sent: set[str]) -> None:
        """Osobne powiadomienie o kuponach i promocjach na obserwowane produkty (E15); każdy kupon konta
        i każda promocja tylko raz (`watched_sent`; w trybie próbnym bez zapisu)."""
        watched = self._history.watched_codes()
        if not watched:
            if not self.dry_run:  # nic nie jest obserwowane: „wróciło na półkę” nie ma komu pójść
                shelf_prices.clear_back(self._history, shelf_prices.pending_back(self._history))
            return
        today = date.today()
        coupons = {
            key: (labels[c.account], c)
            for c in self._history.watched_coupons(today)
            if c.account in labels and (key := f"c:{c.account}:{c.promotion_id}") not in sent
        }
        found = _unsent("p", [p for p in promos if p.art_id in watched], sent)
        shelf = self._shelf_fresh(watched, today, sent)
        # E30.3: „wróciło na półkę” czeka trwale w ustawieniu; w pushu tylko obserwowane EAN-y
        pending = shelf_prices.pending_back(self._history)
        back_codes: dict[str, str] = {}
        for ean in pending:
            if (code := _watched_code(watched, ean)) is not None:
                back_codes[ean] = code
        names = self._history.product_names(back_codes.values())
        back = [names.get(code) or ean for ean, code in back_codes.items()]
        if pending and not back and not self.dry_run:  # same nieobserwowane: nie czekają w nieskończoność
            shelf_prices.clear_back(self._history, pending)
        kaufland = {slug for slug, _ in self._kaufland_accounts()}
        only_kaufland = (
            not shelf
            and not back
            and all(c.account in kaufland for _, c in coupons.values())
            and all(chain_of_code(p.art_id) == "kaufland" for p in found.values())
        )  # E34.4: samo Kaufland otwiera zakładkę Kauflanda
        message = notify.compose_watched(
            list(coupons.values()),
            list(found.values()),
            today,
            [(name, offer) for _, name, offer in shelf],
            back=back,
            other=[label for _, label in self._kaufland_accounts()],
        )
        if not message:
            return
        path = "/kaufland" if only_kaufland else ""
        if await notify.send(self._session, message, tag=notify.TAG_WATCHED, path=path) and not self.dry_run:
            keys = [*coupons, *found, *(key for key, _, _ in shelf)]
            self._history.mark_watched_sent(keys, datetime.now().isoformat())
            shelf_prices.clear_back(self._history, pending)  # także EAN-y już nieobserwowane

    def _shelf_fresh(
        self, watched: set[str], today: date, sent: set[str]
    ) -> list[tuple[str, str, ShelfOffer]]:
        """Niezgłoszone promocje półkowe obserwowanych: (klucz `bs:<ean>:<koniec|cena>`, nazwa, oferta)."""
        store = self._history.get_setting("biedronka_store")
        if not store:
            return []
        offers = shelf_offers(self._history, store, today)
        codes = {o.ean: _watched_code(watched, o.ean) or o.ean for o in offers}
        names = self._history.product_names(codes.values())  # jedno zapytanie zamiast nazwy na ofertę
        fresh: list[tuple[str, str, ShelfOffer]] = []
        for offer in offers:
            key = f"bs:{offer.ean}:{offer.end.isoformat() if offer.end else f'{offer.price:.2f}'}"
            if key in sent:
                continue
            fresh.append((key, names.get(codes[offer.ean]) or offer.ean, offer))
        return fresh
