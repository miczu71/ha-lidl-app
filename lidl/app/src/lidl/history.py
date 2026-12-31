"""Historia zakupów w SQLite (`<data>/history.db`): paragony, pozycje, ranking i KPI oszczędności.

Produkt = kod artykułu z paragonu HTML (`art_id`) albo `n:<EAN>` ze starszych paragonów NATIVE. Kody obu
formatów się nie pokrywają, więc pozycja NATIVE dostaje kod HTML, gdy jej znormalizowana nazwa pasuje do
dokładnie jednego kodu HTML (most po nazwie, liczony przy zapytaniach); reszta zostaje pod `n:<EAN>`.
Zapis szczegółów paragonu jest atomowy (pozycje wymieniane w jednej transakcji), więc import
można przerwać i wznowić w dowolnym miejscu.
"""

from __future__ import annotations

import calendar
import json
import logging
import re
import sqlite3
import statistics
import zlib
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from itertools import groupby
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Any, TypeVar

from .fx import currency_code
from .packsize import base_name, pack_size
from .receipt import PARSER_VERSION
from .receipt_html import ParsedReceipt
from .receipt_kaufland import item_numbers
from .savings import (
    CouponRow,
    PromoGroup,
    Savings,
    SavingsMonth,
    is_coupon_label,
    match_title,
    promo_group,
    split_promo,
)
from .text import CHAIN_LABELS, OTHER_CHAINS, ean_of, matches, month_bounds

if TYPE_CHECKING:
    from .coupons import Coupon
    from .promotions import Promotion

_T = TypeVar("_T")

log = logging.getLogger(__name__)


def elapsed_ms(began: float) -> int:
    """Czas od `began` (`time.monotonic()`) w ms — do `log_event(duration_ms=…)`."""
    return round((monotonic() - began) * 1000)


SCHEMA_VERSION = 19
_PAIR_BACK_TO_PROPOSED = "SET status = 'proposed', lidl_art_id = NULL, source = 'ai', decided_at = NULL"
FOREIGN_PARSER_VERSION = 1  # własna wersja szczegółów zagranicznych (PARSER_VERSION dotyczy tylko PL)
CANDIDATE_MIN_PURCHASES = 3
ADDON_START = date(2026, 10, 7)  # pierwsza aktywacja kuponów przez add-on; granica „przed / po” w E16
EFFECT_DAYS = 30
MONTH_TOP = 5  # E19: długość list produktów w podsumowaniu miesiąca
CATEGORIES = ("food", "drugstore", "kids", "nonfood")  # E6: kategorie produktu dla Budżetu Domowego
UNSET: tuple[str, str | None] = (
    "food",
    None,
)  # produkt bez kategorii: liczony jako spożywczy, „do sprawdzenia”
PRICE_WINDOW_DAYS = 182  # E7: okno mediany ceny (ok. 6 miesięcy), porównywane z tym samym oknem rok wcześniej

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    id TEXT PRIMARY KEY,
    account TEXT NOT NULL,
    day TEXT NOT NULL,
    total REAL NOT NULL,
    savings REAL NOT NULL,
    coupons_used INTEGER NOT NULL,
    store TEXT,
    detail_fetched INTEGER NOT NULL DEFAULT 0,
    articles INTEGER NOT NULL DEFAULT -1,
    parsed INTEGER NOT NULL DEFAULT 0,
    purchased_at TEXT,
    store_code TEXT,
    store_name TEXT,
    store_address TEXT,
    store_postal TEXT,
    store_locality TEXT,
    payment TEXT,
    deposit_charged REAL NOT NULL DEFAULT 0,
    deposit_refunded REAL NOT NULL DEFAULT 0,
    detail_version INTEGER NOT NULL DEFAULT 0,
    country TEXT NOT NULL DEFAULT 'PL',
    currency TEXT NOT NULL DEFAULT 'PLN',
    total_orig REAL,
    fx_rate REAL NOT NULL DEFAULT 1,
    chain TEXT NOT NULL DEFAULT 'lidl'
);
CREATE TABLE IF NOT EXISTS items (
    ticket_id TEXT NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    line INTEGER NOT NULL,
    art_id TEXT NOT NULL,
    name TEXT NOT NULL,
    quantity REAL NOT NULL,
    unit_price REAL NOT NULL,
    total REAL NOT NULL,
    discount REAL NOT NULL,
    coupon REAL NOT NULL DEFAULT 0,
    is_weight INTEGER NOT NULL DEFAULT 0,
    promo TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (ticket_id, line)
);
CREATE INDEX IF NOT EXISTS items_art ON items(art_id);
-- kursy średnie NBP (tabela A) z ostatniego dnia roboczego przed dniem zakupu; `day` = dzień zakupu
CREATE TABLE IF NOT EXISTS fx_rates (
    code TEXT NOT NULL,
    day TEXT NOT NULL,
    mid REAL NOT NULL,
    PRIMARY KEY (code, day)
);
-- pozycje paragonów zagranicznych (osobno od `items`); art_id z prefiksem kraju (`CZ:`, `IT:`)
CREATE TABLE IF NOT EXISTS foreign_items (
    ticket_id TEXT NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    line INTEGER NOT NULL,
    art_id TEXT NOT NULL,
    name TEXT NOT NULL,
    quantity REAL NOT NULL,
    unit_price REAL NOT NULL,
    total REAL NOT NULL,
    discount REAL NOT NULL,
    coupon REAL NOT NULL DEFAULT 0,
    is_weight INTEGER NOT NULL DEFAULT 0,
    promo TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (ticket_id, line)
);
-- K6: para „nazwa zagraniczna → produkt PL”; proposed = propozycja AI do zatwierdzenia
CREATE TABLE IF NOT EXISTS country_pairs (
    country TEXT NOT NULL,
    foreign_name TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('proposed', 'approved', 'rejected')),
    pl_art_id TEXT,
    candidates TEXT NOT NULL DEFAULT '[]',
    decided_at TEXT,
    PRIMARY KEY (country, foreign_name)
);
-- E28.4: para „produkt Biedronki/Kauflanda → produkt Lidla”;
-- źródło: ean (auto), ai (propozycja), manual (user)
CREATE TABLE IF NOT EXISTS chain_pairs (
    b_art_id TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK(status IN ('proposed', 'approved', 'rejected')),
    lidl_art_id TEXT,
    source TEXT CHECK(source IN ('ean', 'ai', 'manual')),
    candidates TEXT NOT NULL DEFAULT '[]',
    decided_at TEXT
);
-- E28.5: oferty i vouchery Biedronki (migawka z ostatniego importu, per konto i rodzaj)
CREATE TABLE IF NOT EXISTS chain_savings (
    slug TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('voucher', 'offer', 'shakeomat')),
    ext_id TEXT NOT NULL,
    name TEXT NOT NULL,
    price REAL,
    regular_price REAL,
    valid_from TEXT,
    valid_to TEXT,
    extra TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (slug, kind, ext_id)
);
-- E29.2: ostatni odczyt ceny półkowej Biedronki per sklep i EAN (nadpisywany; „dziś na półce”)
CREATE TABLE IF NOT EXISTS shelf_prices (
    store TEXT NOT NULL,
    ean TEXT NOT NULL,
    price REAL,
    regular REAL,
    omnibus REAL,
    promo_from TEXT,
    promo_to TEXT,
    card_only INTEGER NOT NULL DEFAULT 0,
    is_promotion INTEGER NOT NULL DEFAULT 0,
    fetched_at TEXT NOT NULL,
    stock TEXT,
    PRIMARY KEY (store, ean)
);
-- E6b.3b: EAN-y, na które Biedronka odpowiedziała 404 („brak w Biedronce”), per sklep
CREATE TABLE IF NOT EXISTS shelf_absent (
    store TEXT NOT NULL,
    ean TEXT NOT NULL,
    seen_at TEXT NOT NULL,
    PRIMARY KEY (store, ean)
);
-- E6b.1: katalog cen (produkt po EAN / kodzie Lidla; obserwacje tylko dopisywane)
CREATE TABLE IF NOT EXISTS catalog_products (
    id INTEGER PRIMARY KEY,
    ean TEXT UNIQUE,
    name TEXT,
    brand TEXT,
    size REAL,
    size_unit TEXT,
    frisco_id TEXT UNIQUE,
    sap TEXT,
    lidl_art TEXT UNIQUE,
    aliases TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS catalog_obs (
    id INTEGER PRIMARY KEY,
    product_id INTEGER NOT NULL REFERENCES catalog_products(id),
    source TEXT NOT NULL,
    store TEXT,
    price REAL,
    regular REAL,
    promo_from TEXT,
    promo_to TEXT,
    observed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS catalog_obs_product ON catalog_obs(product_id, source, observed_at);
-- E29.2: ustawienia aplikacji (klucz → wartość), np. `biedronka_store`
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ticket_coupons (
    ticket_id TEXT NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    line INTEGER NOT NULL,
    title TEXT NOT NULL,
    coupon_title TEXT NOT NULL,
    description TEXT NOT NULL,
    discount TEXT NOT NULL,
    PRIMARY KEY (ticket_id, line)
);
CREATE TABLE IF NOT EXISTS coupon_optout (art_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS watched (art_id TEXT PRIMARY KEY);
-- połączenia stary kod `n:` → nowy kod HTML dopasowane jednorazowo poza add-onem (E21)
CREATE TABLE IF NOT EXISTS merges (old TEXT PRIMARY KEY, new TEXT NOT NULL);
-- wysłane powiadomienia: obserwowane (`c:`/`p:`, E15) i promocje w porannym (`m:`)
CREATE TABLE IF NOT EXISTS watched_sent (key TEXT PRIMARY KEY, sent_at TEXT NOT NULL);
-- współrzędne naszych sklepów z publicznej listy Lidl Plus (E9, `geo.py`); zamknięte sklepy zostają,
-- sklep spoza listy ma NULL (żeby nie pobierać listy co dzień)
-- współrzędne sklepów; klucz z siecią, żeby kody dwóch sieci nigdy się nie zderzyły (v15)
CREATE TABLE IF NOT EXISTS store_geo (
    chain TEXT NOT NULL DEFAULT 'lidl', code TEXT NOT NULL, lat REAL, lon REAL, PRIMARY KEY (chain, code)
);
CREATE TABLE IF NOT EXISTS coupons (
    account TEXT NOT NULL,
    promotion_id TEXT NOT NULL,
    coupon_id TEXT NOT NULL,
    title TEXT NOT NULL,
    discount TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    valid_to TEXT NOT NULL,
    activated INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT '',
    seen_at TEXT NOT NULL,
    article_ids TEXT NOT NULL DEFAULT '',
    gone_at TEXT,
    online INTEGER NOT NULL DEFAULT 0,
    chain TEXT NOT NULL DEFAULT 'lidl',
    PRIMARY KEY (account, promotion_id)
);
CREATE TABLE IF NOT EXISTS ticket_raw (
    ticket_id TEXT PRIMARY KEY REFERENCES tickets(id) ON DELETE CASCADE,
    data BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS leaflet_batches (
    flyer_id TEXT NOT NULL,
    batch INTEGER NOT NULL,
    pages TEXT NOT NULL,
    start TEXT NOT NULL,
    end TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_try TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (flyer_id, batch)
);
CREATE TABLE IF NOT EXISTS leaflet_matches (
    flyer_id TEXT NOT NULL,
    art_id TEXT NOT NULL,
    start TEXT NOT NULL,
    title TEXT NOT NULL,
    discount TEXT NOT NULL,
    end TEXT NOT NULL,
    PRIMARY KEY (flyer_id, art_id, start)
);
-- kategoria produktu (E6) po kodzie z mostu nazw; brak wiersza = spożywcze „do sprawdzenia”;
-- `manual` (karta produktu) wygrywa z `claude` (jednorazowa klasyfikacja historii) i `ai` (nowe produkty)
CREATE TABLE IF NOT EXISTS product_category (
    art_id TEXT PRIMARY KEY,
    category TEXT NOT NULL CHECK (category IN ('food', 'drugstore', 'kids', 'nonfood')),
    source TEXT NOT NULL CHECK (source IN ('claude', 'ai', 'manual'))
);
-- licznik zmian pozycji i połączeń (E22.2): klucz cache wyników `History._cached`, liczony przez SQLite,
-- więc żaden zapis nie omija unieważnienia
CREATE TABLE IF NOT EXISTS revision (n INTEGER NOT NULL);
INSERT INTO revision SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM revision);
CREATE TRIGGER IF NOT EXISTS items_ins AFTER INSERT ON items BEGIN UPDATE revision SET n = n + 1; END;
CREATE TRIGGER IF NOT EXISTS items_upd AFTER UPDATE ON items BEGIN UPDATE revision SET n = n + 1; END;
CREATE TRIGGER IF NOT EXISTS items_del AFTER DELETE ON items BEGIN UPDATE revision SET n = n + 1; END;
CREATE TRIGGER IF NOT EXISTS merges_ins AFTER INSERT ON merges BEGIN UPDATE revision SET n = n + 1; END;
CREATE TRIGGER IF NOT EXISTS merges_del AFTER DELETE ON merges BEGIN UPDATE revision SET n = n + 1; END;
-- dziennik techniczny dla zakładki Status (E23): przebiegi, import, gazetka, AI, powiadomienia, sesje; 30 dni
CREATE TABLE IF NOT EXISTS events (
    ts TEXT NOT NULL,
    area TEXT NOT NULL,
    level TEXT NOT NULL CHECK (level IN ('ok', 'warn', 'error')),
    summary TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '{}',
    duration_ms INTEGER
);
CREATE INDEX IF NOT EXISTS events_ts ON events (ts);
"""


@dataclass(frozen=True)
class CatalogItem:
    """Produkt PL do parowania z zagranicznym (K6): ostatnia nazwa i cena, wydatek z 12 miesięcy."""

    art_id: str
    name: str
    last_price: float
    spend: float


@dataclass(frozen=True)
class ChainPair:
    """Para „produkt spoza Lidla → produkt Lidla” (E28.4, E34.2); nazwy z ostatnich zakupów.

    `b_art_id` to kod produktu Biedronki (`b:`) albo Kauflanda (`k:`)."""

    b_art_id: str
    b_name: str
    status: str
    lidl_art_id: str | None
    lidl_name: str | None
    source: str | None
    candidates: list[str]


@dataclass(frozen=True)
class ShelfPrice:
    """Cena półkowa Biedronki z odczytu aplikacji (E29.2); `promo_from` trzyma tekst okresu bez parsowania."""

    store: str
    ean: str
    price: float | None
    regular: float | None
    omnibus: float | None
    promo_from: str | None
    promo_to: str | None
    card_only: bool
    is_promotion: bool
    fetched_at: str
    stock: str | None = None  # E30.2: 'yes' | 'low' | 'no' | None (nieznany)


@dataclass(frozen=True)
class PairLine:
    """Pozycja z paragonu zagranicznego z zatwierdzoną parą (K6c); `name` to nazwa z paragonu."""

    country: str
    foreign_name: str
    pl_art_id: str
    name: str
    day: date
    quantity: float
    unit_price: float
    fx_rate: float
    is_weight: bool


@dataclass(frozen=True)
class PlPrice:
    """Zakup produktu PL (cena półkowa) do porównania z pozycją zagraniczną (K6c)."""

    art_id: str
    name: str
    day: date
    price: float
    qty: float
    is_weight: bool
    paid: float = 0.0  # zapłacone za pozycję (po rabatach); tylko `chain_price_rows`
    chain: str = ""  # sieć paragonu; tylko `chain_price_rows`


@dataclass(frozen=True)
class RankedProduct:
    art_id: str
    name: str
    purchases: int
    quantity: float
    last_price: float
    last_date: str
    cycle_days: float | None


@dataclass(frozen=True)
class CouponCandidate:
    art_id: str
    name: str
    purchases: int  # paragony z ostatnich 365 dni
    last_date: str
    coupon_uses: int  # pozycje z rabatem z kuponu Lidl Plus
    coupon_saved: float
    promo_saved: float
    matchable: bool  # kod z paragonu HTML = kod w `articleIds` kuponu; `n:<EAN>` się nie dopasuje
    enabled: bool  # do auto-aktywacji w E3 (domyślnie tak, chyba że odznaczony)
    watched: bool  # gwiazdka E15: osobne powiadomienie o kuponach i promocjach
    regular: bool = True  # False: spoza progu, na liście tylko dzięki gwiazdce (zakupy z całej historii)


@dataclass(frozen=True)
class WatchedCoupon:
    """Bieżący kupon konta na obserwowany produkt (E15)."""

    account: str
    promotion_id: str
    title: str
    discount: str
    valid_to: date


@dataclass(frozen=True)
class Event:
    """Wpis dziennika technicznego (E23); `detail` bez tokenów i kluczy — liczby, kody HTTP, nazwy modeli."""

    ts: datetime
    area: str
    level: str  # ok | warn | error
    summary: str
    detail: dict[str, Any]
    duration_ms: int | None


@dataclass(frozen=True)
class LeafletProgress:
    flyer_id: str
    start: date
    end: date
    done: int
    pending: int
    failed: int
    next_try: datetime | None  # najbliższa próba czekającej paczki
    matches: int

    @property
    def total(self) -> int:
        return self.done + self.pending + self.failed


@dataclass(frozen=True)
class SavingsKpi:
    tickets: int
    with_details: int
    unparsed: int
    total: float
    coupons: float
    promotions: float
    last_12m: float
    coupons_used: int
    first_date: str | None
    last_date: str | None


@dataclass(frozen=True)
class CouponEffect:
    """Rabaty z paragonów z ostatnich `EFFECT_DAYS` dni i średnia z takiego okresu sprzed add-onu."""

    coupons: float
    coupons_before: float
    promotions: float
    promotions_before: float
    delta: float
    delta_pct: float | None


@dataclass(frozen=True)
class ActivatedCoupon:
    account: str
    title: str
    discount: str
    valid_to: str
    status: str  # used | lost | pending | unknown (brak kodów artykułów — nie rozstrzygamy)


@dataclass(frozen=True)
class PurchaseTotals:
    paid: float  # suma kwot paragonów (po rabatach, z saldem kaucji)
    charged: float  # kaucje pobrane (z paragonów odczytanych bieżącym parserem)
    refunded: float  # kaucje i opakowania zwrócone
    tickets: int  # paragonów w zakresie
    with_deposits: int  # z nich z odczytanymi kaucjami


@dataclass(frozen=True)
class SpendBucket:
    start: str
    spend: float
    quantity: float  # tylko sztuki (is_weight = 0)
    purchases: int
    weight: float = 0.0  # kg pozycji ważonych (is_weight = 1)
    charged: float = 0.0  # kaucje pobrane (cały dom, bez filtra produktu)
    refunded: float = 0.0  # kaucje zwrócone (cały dom, bez filtra produktu)
    weight_spend: float = 0.0  # wydatek na pozycje ważone (is_weight = 1); sztuki = spend - weight_spend
    weight_purchases: int = 0  # paragony z pozycją ważoną
    piece_purchases: int = 0  # paragony z pozycją na sztuki (paragon z obiema formami liczy się w obu)


@dataclass(frozen=True)
class PriceChange:
    """Zmiana ceny półkowej r/r: mediana z ostatnich `PRICE_WINDOW_DAYS` dni vs to samo okno rok wcześniej."""

    art_id: str
    name: str
    is_weight: bool  # ceny za kg
    old: float
    new: float
    pct: float
    spend: float  # zapłacono za produkt w ostatnich 365 dniach (waga w koszyku)


@dataclass(frozen=True)
class BasketInflation:
    pct: float | None  # średnia zmian r/r ważona wydatkami; None bez produktów do porównania
    products: int
    coverage: float  # udział porównanych produktów w wydatkach z ostatnich 365 dni (0–1)


@dataclass(frozen=True)
class PricePoint:
    day: str
    shelf: float
    paid: float  # za jednostkę po rabatach pozycji


@dataclass(frozen=True)
class PriceOverview:
    changes: list[PriceChange]
    basket: BasketInflation
    series: list[tuple[str, BasketInflation]]  # koszyk na koniec każdego miesiąca (bieżący: na dziś)
    split: dict[str, SpendGroup]  # wydatki z 365 dni wg grup `_spend_split`


SPLIT_EXAMPLES = 8


@dataclass(frozen=True)
class SpendGroup:
    spend: float
    products: int
    legacy_spend: float  # z tego pod starymi kodami `n:<EAN>` (paragony NATIVE bez mostu po nazwie)
    legacy_products: int
    examples: list[str]  # nazwy z nowymi kodami, od największych wydatków (do `SPLIT_EXAMPLES`)
    legacy_examples: list[str]  # nazwy ze starymi kodami `n:`


@dataclass(frozen=True)
class ProductPrices:
    name: str  # z ostatniego zakupu
    weight: bool  # ceny za kg
    points: list[PricePoint]
    change: PriceChange | None  # bez zakupu w którymś z okien r/r: None
    unit: str | None = None  # 'kg'|'l', gdy każdy zakup ma gramaturę w tej jednostce
    unit_points: list[PricePoint] | None = None  # ceny za kg/l (półkowa i zapłacona), inaczej None


@dataclass(frozen=True)
class Shrink:
    """Mniej w opakowaniu przy tej samej albo wyższej cenie (E18)."""

    art_id: str  # kod ostatniego zakupu
    name: str  # z ostatniego zakupu
    unit: str  # 'kg'|'l'|'szt'
    old_pack: float  # ilość w opakowaniu przed zmianą (jednostka bazowa)
    new_pack: float
    old_shelf: float  # mediana ceny półkowej serii przed i po zmianie
    new_shelf: float
    day: str  # pierwszy zakup nowej gramatury

    @property
    def old_unit(self) -> float:
        return round(self.old_shelf / self.old_pack, 2)

    @property
    def new_unit(self) -> float:
        return round(self.new_shelf / self.new_pack, 2)

    @property
    def pct(self) -> float:
        return round((self.new_shelf / self.new_pack) / (self.old_shelf / self.old_pack) * 100 - 100, 1)


@dataclass(frozen=True)
class ReceiptFilter:
    """Filtry listy paragonów (E8); None = bez filtra, daty domknięte."""

    account: str | None = None
    store: str | None = None  # kod sklepu (`store_code`, bez niego `store` z listy API)
    start: date | None = None
    end: date | None = None
    country: str | None = None  # kod kraju paragonu (`PL`, `CZ`...)
    chain: str | None = None  # sieć paragonu (`lidl`, `biedronka`, `kaufland`)


@dataclass(frozen=True)
class TicketSummary:
    id: str
    account: str
    day: str
    time: str | None  # „19:39” z paragonu (czas lokalny), starsze bez godziny
    store: str  # nazwa z koperty, inaczej z listy API, inaczej pusta
    total: float  # zapłacono
    savings: float  # rabaty pozycji (dodatnie)
    items: int
    status: str  # ok | pending (bez szczegółów) | unparsed (nierozpoznany)
    country: str = "PL"
    currency: str = "PLN"
    total_orig: float | None = None  # kwota w walucie paragonu (tylko zagranica)
    chain: str = "lidl"


@dataclass(frozen=True)
class ReceiptLine:
    product: str  # kod produktu po moście nazw (do linków i podświetlenia)
    name: str
    quantity: float
    unit_price: float
    total: float
    discount: float  # ujemny; część z kuponów w `coupon`
    coupon: float
    is_weight: bool
    promo: str

    @property
    def paid(self) -> float:
        """Wartość po rabatach pozycji (bez kaucji)."""
        return round(self.total + self.discount, 2)


@dataclass(frozen=True)
class Purchase:
    ticket: TicketSummary
    line: ReceiptLine


@dataclass(frozen=True)
class TicketDetail:
    ticket: TicketSummary
    payment: str | None
    deposit_charged: float
    deposit_refunded: float
    lines: list[ReceiptLine]
    coupons: list[dict[str, str]]


@dataclass(frozen=True)
class StoreStats:
    code: str
    name: str
    address: str  # „ulica, kod miejscowość” z najnowszego paragonu ze szczegółami; pusty bez nich
    paid: float
    savings: float  # rabaty pozycji (dodatnie), jak w `TicketSummary`
    last_day: str
    accounts: dict[str, int]  # konto → paragony
    # (szerokość, długość) z `store_geo`; None przed pobraniem albo dla sklepu spoza listy Lidla
    location: tuple[float, float] | None
    chain: str = (
        "lidl"  # sieć sklepu; kody Biedronki (`1892`) i Lidla (`PL1120`) się nie zderzają w `store_geo`
    )

    @property
    def tickets(self) -> int:
        return sum(self.accounts.values())

    @property
    def average(self) -> float:
        return round(self.paid / self.tickets, 2)


@dataclass(frozen=True)
class Rhythm:
    visits: dict[tuple[int, int], int]  # (dzień tygodnia 0 = pon., godzina) → paragony
    spend: dict[tuple[int, int], float]
    tickets: int  # wszystkie w filtrze; starsze bez godziny są tylko tu

    @property
    def timed(self) -> int:
        return sum(self.visits.values())


@dataclass(frozen=True)
class MonthProduct:
    art_id: str
    name: str
    value: (
        float  # zapłacono po rabatach (top, nowości), sztuki (top sztuk) albo rabat (największa oszczędność)
    )


@dataclass(frozen=True)
class MonthSummary:
    """Podsumowanie miesiąca (E19), wspólne dla domu; porównania i historia liczone do końca miesiąca."""

    month: str  # „2026-09”
    totals: PurchaseTotals
    savings: float  # rabaty pozycji (dodatnie), w tym kupony
    coupons: float
    prev_paid: float | None  # poprzedni miesiąc; None bez zakupów
    year_ago_paid: float | None
    top_spend: list[MonthProduct]
    top_quantity: list[MonthProduct]  # tylko sztuki (bez ważonych)
    new_products: list[MonthProduct]  # pierwszy zakup w historii w tym miesiącu
    best_saving: MonthProduct | None
    biggest: TicketSummary
    weekday: int  # najczęstszy dzień tygodnia (0 = poniedziałek)
    hour: int | None  # najczęstsza godzina; None, gdy paragony bez godziny
    store: StoreStats | None
    accounts: dict[str, tuple[int, float]]  # konto → (paragony, zapłacono)
    all_time_paid: float  # od pierwszego paragonu do końca miesiąca
    first_no: int  # numer pierwszego paragonu miesiąca w całej historii
    rank: int  # miejsce miesiąca wg wydatków (1 = najdroższy)
    months: int  # miesięcy z zakupami do końca tego miesiąca
    abroad_total: float = 0.0  # zapłacono za granicą (PLN)
    abroad_countries: tuple[str, ...] = ()  # kody krajów paragonów spoza PL, posortowane


# kolumny `TicketSummary` (alias `t` = tickets)
_TICKET_COLS = (
    "t.id, t.account, t.day, t.purchased_at, COALESCE(NULLIF(t.store_name, ''), t.store, ''), t.total,"
    " CASE WHEN t.country = 'PL' THEN (SELECT -COALESCE(SUM(discount), 0) FROM items WHERE ticket_id = t.id)"
    " ELSE (SELECT -COALESCE(SUM(discount), 0) * t.fx_rate FROM foreign_items WHERE ticket_id = t.id) END,"
    " CASE WHEN t.country = 'PL' THEN (SELECT COUNT(*) FROM items WHERE ticket_id = t.id)"
    " ELSE (SELECT COUNT(*) FROM foreign_items WHERE ticket_id = t.id) END, t.detail_fetched, t.parsed,"
    " t.country, t.currency, t.total_orig, t.chain"
)
_TICKET_N = 14  # liczba kolumn `_TICKET_COLS`; dalsze kolumny zapytania idą po nich
_STORE_KEY = "COALESCE(NULLIF(t.store_code, ''), t.store, '')"


def _summary(row: tuple[Any, ...]) -> TicketSummary:
    tid, account, day, at, store, total, savings, items, fetched, parsed, country, currency, orig, chain = row
    status = "pending" if not fetched else "ok" if parsed else "unparsed"
    time = at[11:16] if at and len(at) >= 16 else None
    return TicketSummary(
        tid,
        account,
        day,
        time,
        store,
        total,
        round(savings, 2),
        items,
        status,
        country or "PL",
        currency or "PLN",
        orig,
        chain or "lidl",
    )


def _receipt_where(f: ReceiptFilter) -> tuple[str, list[str]]:
    where, args = "", []
    for sql, value in (
        ("t.account = ?", f.account),
        ("t.country = ?", f.country),
        ("t.chain = ?", f.chain),
        (f"{_STORE_KEY} = ?", f.store),
        ("t.day >= ?", f.start and f.start.isoformat()),
        ("t.day <= ?", f.end and f.end.isoformat()),
    ):
        if value:
            where += f" AND {sql}"
            args.append(value)
    return where, args


def _bucket_start(d: date, step: str) -> date:
    if step == "week":
        return d - timedelta(days=d.weekday())
    if step == "month":
        return d.replace(day=1)
    if step == "quarter":
        return d.replace(month=(d.month - 1) // 3 * 3 + 1, day=1)
    return d.replace(month=1, day=1)


def _next_bucket(d: date, step: str) -> date:
    if step == "week":
        return d + timedelta(days=7)
    months = {"month": 1, "quarter": 3, "year": 12}[step]
    month = d.month - 1 + months
    return date(d.year + month // 12, month % 12 + 1, 1)


def _year_ago(today: date | None) -> date:
    return (today or date.today()) - timedelta(days=365)


# pozycja do analizy cen: (produkt po moście nazw, nazwa, dzień, cena półkowa, zapłacono, ilość, ważony)
_PriceRow = tuple[str, str, date, float, float, float, bool]


def _windows(today: date) -> tuple[date, date, date]:
    """Granice r/r: (rok temu, początek okna bieżącego, początek okna sprzed roku) — okna (od, do]."""
    year = today - timedelta(days=365)
    return year, today - timedelta(days=PRICE_WINDOW_DAYS), year - timedelta(days=PRICE_WINDOW_DAYS)


def _price_changes(rows: list[_PriceRow], days: list[date], today: date) -> tuple[list[PriceChange], float]:
    """Zmiany r/r produktów kupionych w obu oknach (od największej podwyżki) i wydatki z 365 dni do dziś.
    `rows` posortowane po dniu, `days` to ich dni; liczymy tylko wycinek z okien (seria koszyka woła to dla
    każdego miesiąca)."""
    year, new_from, old_from = _windows(today)
    acc: dict[str, dict[str, Any]] = {}
    total = 0.0
    window = rows[bisect_right(days, old_from) : bisect_right(days, today)]
    for key, name, day, price, paid, _qty, weight in window:
        p = acc.setdefault(key, {"old": [], "new": [], "spend": 0.0})
        p["name"], p["weight"] = name, weight
        if old_from < day <= year:
            p["old"].append(price)
        if day > new_from:
            p["new"].append(price)
        if day > year:
            p["spend"] += paid
            total += paid
    changes = []
    for key, p in acc.items():
        if not p["old"] or not p["new"]:
            continue
        old, new = statistics.median(p["old"]), statistics.median(p["new"])
        pct = round((new - old) / old * 100, 1)
        changes.append(PriceChange(key, p["name"], p["weight"], old, new, pct, round(p["spend"], 2)))
    changes.sort(key=lambda c: (-c.pct, c.name))
    return changes, total


def _spend_split(rows: list[_PriceRow], today: date, compared: set[str]) -> dict[str, SpendGroup]:
    """Wydatki z 365 dni wg tego, czemu produkt jest (nie)porównany: `compared`, `no_recent` (bez zakupu
    w ostatnich `PRICE_WINDOW_DAYS` dniach), `no_old_window` (kupowany ponad rok, ale nie w tych samych
    miesiącach rok temu), `no_history` (pierwszy zakup w ostatnim roku: nowy albo zmieniony kod/nazwa)."""
    year, new_from, _ = _windows(today)
    first: dict[str, date] = {}
    recent: set[str] = set()
    spend: dict[str, float] = {}
    names: dict[str, str] = {}
    for key, name, day, _price, paid, _qty, _weight in rows:
        if day > today:
            break
        first.setdefault(key, day)
        names[key] = name
        if day > new_from:
            recent.add(key)
        if day > year:
            spend[key] = spend.get(key, 0.0) + paid
    members: dict[str, list[str]] = {g: [] for g in ("compared", "no_recent", "no_old_window", "no_history")}
    for key in sorted(spend, key=lambda k: -spend[k]):
        if key in compared:
            group = "compared"
        elif key not in recent:
            group = "no_recent"
        else:
            group = "no_old_window" if first[key] <= year else "no_history"
        members[group].append(key)
    out = {}
    for group, keys in members.items():
        legacy = [k for k in keys if k.startswith("n:")]
        current = [k for k in keys if not k.startswith("n:")]
        out[group] = SpendGroup(
            round(sum(spend[k] for k in keys), 2),
            len(keys),
            round(sum(spend[k] for k in legacy), 2),
            len(legacy),
            [names[k] for k in current[:SPLIT_EXAMPLES]],
            [names[k] for k in legacy[:SPLIT_EXAMPLES]],
        )
    return out


SHRINK_MIN_RUN = 2  # tyle dni zakupu (nie wierszy) musi mieć przebieg przed i po zmianie gramatury


def _shrinkflation(rows: list[_PriceRow], today: date) -> list[Shrink]:
    """Produkty, w których opakowanie zmalało (0,5–1× poprzedniej gramatury) przy cenie półkowej nie niższej
    niż przedtem; w ostatnich 365 dniach. Grupa = kody o tej samej `base_name`; `rows` posortowane po dniu."""
    year = _year_ago(today)
    parent: dict[str, str] = {}

    def find(k: str) -> str:
        while parent.setdefault(k, k) != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    first_code: dict[str, str] = {}
    packed: list[tuple[_PriceRow, tuple[float, str]]] = []
    for row in rows:
        key, name, day, _price, _paid, _qty, weight = row
        pack = pack_size(name)
        if weight or day > today or pack is None:
            continue
        base = base_name(name)
        if base:
            parent[find(key)] = find(first_code.setdefault(base, key))
        packed.append((row, pack))
    groups: dict[str, list[tuple[_PriceRow, tuple[float, str]]]] = defaultdict(list)
    for row, pack in packed:
        groups[find(row[0])].append((row, pack))
    found = []
    for members in groups.values():
        runs = [list(g) for _, g in groupby(members, key=lambda m: m[1])]
        for i in range(len(runs) - 1, 0, -1):
            old, new = runs[i - 1], runs[i]
            (old_pack, unit), (new_pack, new_unit) = old[0][1], new[0][1]
            changed = new[0][0][2]
            if len({r[0][2] for r in old}) < SHRINK_MIN_RUN or len({r[0][2] for r in new}) < SHRINK_MIN_RUN:
                continue
            if unit != new_unit or not 0.5 <= new_pack / old_pack < 1 or changed <= year:
                continue
            old_shelf = statistics.median(r[0][3] for r in old)
            new_shelf = statistics.median(r[0][3] for r in new)
            if (
                new_shelf < old_shelf
                or any(m[1] == (old_pack, unit) for run in runs[i:] for m in run)
                or any(m[1] == (new_pack, unit) for run in runs[:i] for m in run)
            ):
                continue
            last = members[-1][0]
            found.append(
                Shrink(
                    last[0],
                    last[1],
                    unit,
                    old_pack,
                    new_pack,
                    old_shelf,
                    new_shelf,
                    changed.isoformat(),
                )
            )
            break  # najwyżej jedno (najnowsze) przejście na grupę
    found.sort(key=lambda s: (-s.pct, s.name))
    return found


def _basket(changes: list[PriceChange], total: float) -> BasketInflation:
    spend = sum(c.spend for c in changes)
    pct = round(sum(c.pct * c.spend for c in changes) / spend, 1) if spend > 0 else None
    return BasketInflation(pct, len(changes), round(spend / total, 3) if total > 0 else 0.0)


def _norm(name: str) -> str:
    return " ".join(name.lower().split())


def _clean_addr(value: str | None) -> str:
    """Pole adresu sklepu z paragonu; API Biedronki oddaje `---` zamiast braku."""
    value = (value or "").strip()
    return "" if value == "---" else value


_KAUFLAND_STORE = re.compile(r"PL\d{4}")


class History:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("PRAGMA foreign_keys = ON")
        has_tables = self._db.execute("SELECT 1 FROM sqlite_master WHERE name = 'tickets'").fetchone()
        version = self._db.execute("PRAGMA user_version").fetchone()[0] if has_tables else SCHEMA_VERSION
        if version < 2:
            self._migrate_v1()
        if version < 3:
            self._migrate_v2()
        if version < 4:
            self._migrate_v3()
        if version < 5:
            self._migrate_v4()
        if version < 6:
            self._migrate_v5(path)
        if version < 7:
            self._migrate_v6(path)
        if version < 8:
            self._migrate_v7(path)
        if version < 9:
            self._migrate_v8(path)
        if version < 10:
            self._migrate_v9(path)
        self._db.executescript(_SCHEMA)
        if has_tables and version < 11:
            self._migrate_v10()
        if has_tables and version < 12:
            self._migrate_v11(path)
        if has_tables and version < 13:
            self._migrate_v12(path)
        if has_tables and version < 14:
            self._migrate_v13(path)
        if has_tables and version < 15:
            self._migrate_v14(path)
        if has_tables and version < 16:
            self._migrate_v15(path)
        if has_tables and version < 17:
            self._migrate_v16(path)
        if has_tables and version < 18:
            self._refetch_kaufland(path, ".pre-kaufland-dept")  # v18: działy alkoholi
        if has_tables and version < 19:
            self._refetch_kaufland(path, ".pre-kaufland-itemno")  # v19: `itemno` do kuponów
            self._add_coupon_chain()
        self._db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self._bulk = False
        self._memo: dict[tuple[Any, ...], Any] = {}
        self._memo_stamp: tuple[int, date] | None = None

    def _cached(self, key: tuple[Any, ...], compute: Callable[[], _T]) -> _T:
        """Wynik liczony z pozycji paragonów, trzymany do następnego zapisu pozycji lub połączeń i do końca
        dnia (zakładki nie liczą historii od nowa przy każdym wejściu, E22.2). Wyników nie modyfikować."""
        stamp = (self._db.execute("SELECT n FROM revision").fetchone()[0], date.today())
        if stamp != self._memo_stamp:
            self._memo, self._memo_stamp = {}, stamp
        if key not in self._memo:
            self._memo[key] = compute()
        result: _T = self._memo[key]
        return result

    def warm(self) -> None:
        """Liczy z góry najdroższe wyniki Kuponów i Cen (E22.2): po starcie i po porannym imporcie."""
        self.coupon_candidates()
        self.price_overview()
        self.shrinkflation()

    def _migrate_v1(self) -> None:
        """v1 → v2: nowe kolumny, a pozycje i znacznik pobrania zerowane, więc szczegóły pobiorą się od nowa
        (v1 nie znał formatu NATIVE i nie rozdzielał kuponów od promocji)."""
        with self._db:
            self._db.execute("ALTER TABLE items ADD COLUMN coupon REAL NOT NULL DEFAULT 0")
            self._db.execute("ALTER TABLE tickets ADD COLUMN articles INTEGER NOT NULL DEFAULT -1")
            self._db.execute("ALTER TABLE tickets ADD COLUMN parsed INTEGER NOT NULL DEFAULT 0")
            self._db.execute("DELETE FROM items")
            self._db.execute("UPDATE tickets SET detail_fetched = 0")

    def _migrate_v2(self) -> None:
        """v2 → v3: koperta paragonu, kaucje pobrane/zwrócone, opis rabatu i flaga ważenia przy pozycjach.
        Pozycje zostają (wykres i KPI działają dalej); `detail_version` = 0 oznacza ponowne pobranie."""
        with self._db:
            for sql in (
                "ALTER TABLE tickets ADD COLUMN purchased_at TEXT",
                "ALTER TABLE tickets ADD COLUMN store_code TEXT",
                "ALTER TABLE tickets ADD COLUMN store_name TEXT",
                "ALTER TABLE tickets ADD COLUMN store_address TEXT",
                "ALTER TABLE tickets ADD COLUMN store_postal TEXT",
                "ALTER TABLE tickets ADD COLUMN store_locality TEXT",
                "ALTER TABLE tickets ADD COLUMN payment TEXT",
                "ALTER TABLE tickets ADD COLUMN deposit_charged REAL NOT NULL DEFAULT 0",
                "ALTER TABLE tickets ADD COLUMN deposit_refunded REAL NOT NULL DEFAULT 0",
                "ALTER TABLE tickets ADD COLUMN detail_version INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE items ADD COLUMN is_weight INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE items ADD COLUMN promo TEXT NOT NULL DEFAULT ''",
            ):
                self._db.execute(sql)

    def _add_coupon_chain(self) -> None:
        """v18 → v19: sieć kuponu (skuteczność i wyszukiwarka pomijają Kauflanda)."""
        columns = {r[1] for r in self._db.execute("PRAGMA table_info(coupons)")}
        if columns and "chain" not in columns:
            with self._db:
                self._db.execute("ALTER TABLE coupons ADD COLUMN chain TEXT NOT NULL DEFAULT 'lidl'")

    def _migrate_v3(self) -> None:
        """v3 → v4: archiwum kuponów — kody artykułów i znacznik zniknięcia z listy Lidla (E16)."""
        if not self._db.execute("SELECT 1 FROM sqlite_master WHERE name = 'coupons'").fetchone():
            return
        with self._db:
            self._db.execute("ALTER TABLE coupons ADD COLUMN article_ids TEXT NOT NULL DEFAULT ''")
            self._db.execute("ALTER TABLE coupons ADD COLUMN gone_at TEXT")

    def _migrate_v4(self) -> None:
        """v4 → v5: kupon tylko do sklepu online (znacznik w panelu)."""
        if not self._db.execute("SELECT 1 FROM sqlite_master WHERE name = 'coupons'").fetchone():
            return
        with self._db:
            self._db.execute("ALTER TABLE coupons ADD COLUMN online INTEGER NOT NULL DEFAULT 0")

    def _migrate_v5(self, path: Path) -> None:
        """v5 → v6: kraj, waluta, kwota oryginalna i kurs paragonu; wcześniej kopia `.pre-countries`."""
        if not self._db.execute("SELECT 1 FROM sqlite_master WHERE name = 'tickets'").fetchone():
            return
        backup = path.with_name(path.name + ".pre-countries")
        dest = sqlite3.connect(backup)
        try:
            self._db.backup(dest)
        finally:
            dest.close()
        with self._db:
            for sql in (
                "ALTER TABLE tickets ADD COLUMN country TEXT NOT NULL DEFAULT 'PL'",
                "ALTER TABLE tickets ADD COLUMN currency TEXT NOT NULL DEFAULT 'PLN'",
                "ALTER TABLE tickets ADD COLUMN total_orig REAL",
                "ALTER TABLE tickets ADD COLUMN fx_rate REAL NOT NULL DEFAULT 1",
            ):
                self._db.execute(sql)

    def _migrate_v6(self, path: Path) -> None:
        """v6 → v7: tabela `country_pairs` (powstaje ze _SCHEMA); wcześniej kopia `.pre-countries-pairs`."""
        if not self._db.execute("SELECT 1 FROM sqlite_master WHERE name = 'tickets'").fetchone():
            return
        backup = path.with_name(path.name + ".pre-countries-pairs")
        dest = sqlite3.connect(backup)
        try:
            self._db.backup(dest)
        finally:
            dest.close()

    def _migrate_v7(self, path: Path) -> None:
        """v7 → v8: sieć paragonu (`tickets.chain`, domyślnie `lidl`); wcześniej kopia `.pre-biedronka`."""
        if not self._db.execute("SELECT 1 FROM sqlite_master WHERE name = 'tickets'").fetchone():
            return
        backup = path.with_name(path.name + ".pre-biedronka")
        dest = sqlite3.connect(backup)
        try:
            self._db.backup(dest)
        finally:
            dest.close()
        if any(r[1] == "chain" for r in self._db.execute("PRAGMA table_info(tickets)")):
            return
        with self._db:
            self._db.execute("ALTER TABLE tickets ADD COLUMN chain TEXT NOT NULL DEFAULT 'lidl'")

    def _migrate_v8(self, path: Path) -> None:
        """v8 → v9: tabela `chain_pairs` (powstaje ze _SCHEMA); wcześniej kopia `.pre-chain-pairs`."""
        if not self._db.execute("SELECT 1 FROM sqlite_master WHERE name = 'tickets'").fetchone():
            return
        backup = path.with_name(path.name + ".pre-chain-pairs")
        dest = sqlite3.connect(backup)
        try:
            self._db.backup(dest)
        finally:
            dest.close()

    def _migrate_v11(self, path: Path) -> None:
        """v11 → v12: pozycje Biedronki miały rabat dodatni, a kod (ceny, oszczędności) zakłada
        ujemny jak w Lidlu — negujemy `items.discount` Biedronki; wcześniej kopia `.pre-bdr-discount`."""
        if "chain" not in {r[1] for r in self._db.execute("PRAGMA table_info(tickets)")}:
            return  # baza sprzed Biedronki nie ma jej pozycji
        dest = sqlite3.connect(path.with_name(path.name + ".pre-bdr-discount"))
        try:
            self._db.backup(dest)
        finally:
            dest.close()
        with self._db:
            self._db.execute(
                "UPDATE items SET discount = -ABS(discount) WHERE ticket_id IN"
                " (SELECT id FROM tickets WHERE chain = 'biedronka')"
            )

    def _backup(self, path: Path, suffix: str) -> None:
        dest = sqlite3.connect(path.with_name(path.name + suffix))
        try:
            self._db.backup(dest)
        finally:
            dest.close()

    def _refetch_kaufland(self, path: Path, suffix: str) -> None:
        """Paragony Kauflanda do ponownego pobrania (nowe pole w kopii); przedtem kopia bazy."""
        if not self._db.execute(
            "SELECT 1 FROM pragma_table_info('tickets') WHERE name = 'detail_version'"
        ).fetchone():
            return
        self._backup(path, suffix)
        with self._db:
            self._db.execute("UPDATE tickets SET detail_version = 0 WHERE chain = 'kaufland'")

    def _migrate_v16(self, path: Path) -> None:
        """v16 → v17: tabela `shelf_absent` (z _SCHEMA); kopia `.pre-absent`."""
        self._backup(path, ".pre-absent")

    def _migrate_v15(self, path: Path) -> None:
        """v15 → v16: tabele `catalog_products` i `catalog_obs` (z _SCHEMA); kopia `.pre-catalog`."""
        self._backup(path, ".pre-catalog")

    def _migrate_v14(self, path: Path) -> None:
        """v14 → v15: `store_geo` z kluczem (sieć, kod) zamiast samego kodu; sieć istniejących punktów wynika
        z paragonów (kod z paragonu Biedronki → `biedronka`, reszta → `lidl`); wcześniej kopia
        `.pre-geo-chain`."""
        if "chain" in {r[1] for r in self._db.execute("PRAGMA table_info(store_geo)")}:
            return
        dest = sqlite3.connect(path.with_name(path.name + ".pre-geo-chain"))
        try:
            self._db.backup(dest)
        finally:
            dest.close()
        with self._db:
            self._db.execute("ALTER TABLE store_geo RENAME TO store_geo_v14")
            self._db.execute(
                "CREATE TABLE store_geo (chain TEXT NOT NULL DEFAULT 'lidl', code TEXT NOT NULL,"
                " lat REAL, lon REAL, PRIMARY KEY (chain, code))"
            )
            self._db.execute(
                "INSERT INTO store_geo (chain, code, lat, lon)"
                " SELECT CASE WHEN code IN (SELECT store_code FROM tickets WHERE chain = 'biedronka')"
                " THEN 'biedronka' ELSE 'lidl' END, code, lat, lon FROM store_geo_v14"
            )
            self._db.execute("DROP TABLE store_geo_v14")

    def _migrate_v13(self, path: Path) -> None:
        """v13 → v14: kolumna `shelf_prices.stock` (E30.2); wcześniej kopia `.pre-stock`."""
        if not self._db.execute("SELECT 1 FROM sqlite_master WHERE name = 'tickets'").fetchone():
            return
        dest = sqlite3.connect(path.with_name(path.name + ".pre-stock"))
        try:
            self._db.backup(dest)
        finally:
            dest.close()
        if "stock" not in {r[1] for r in self._db.execute("PRAGMA table_info(shelf_prices)")}:
            with self._db:
                self._db.execute("ALTER TABLE shelf_prices ADD COLUMN stock TEXT")

    def _migrate_v12(self, path: Path) -> None:
        """v12 → v13: tabele `shelf_prices` i `settings` (z _SCHEMA); kopia `.pre-shelf`."""
        if not self._db.execute("SELECT 1 FROM sqlite_master WHERE name = 'tickets'").fetchone():
            return
        dest = sqlite3.connect(path.with_name(path.name + ".pre-shelf"))
        try:
            self._db.backup(dest)
        finally:
            dest.close()

    def _migrate_v10(self) -> None:
        """v10 → v11: wersja 1.5.0 zapisała kodom Biedronki puste punkty (pytała o nie listę Lidla), co
        blokuje geokodowanie adresów (E28.6) — kasujemy te puste punkty."""
        if "store_code" not in {r[1] for r in self._db.execute("PRAGMA table_info(tickets)")}:
            return  # bardzo stara baza bez kodów sklepów nie miała też punktów 1.5.0
        with self._db:
            self._db.execute(
                "DELETE FROM store_geo WHERE lat IS NULL AND code IN"
                " (SELECT store_code FROM tickets WHERE chain = 'biedronka')"
            )

    def _migrate_v9(self, path: Path) -> None:
        """v9 → v10: tabela `chain_savings` (powstaje ze _SCHEMA); wcześniej kopia `.pre-chain-savings`."""
        if not self._db.execute("SELECT 1 FROM sqlite_master WHERE name = 'tickets'").fetchone():
            return
        dest = sqlite3.connect(path.with_name(path.name + ".pre-chain-savings"))
        try:
            self._db.backup(dest)
        finally:
            dest.close()

    def savings_replace(self, slug: str, kinds: set[str], rows: list[Any]) -> None:
        """Podmienia migawkę konta tylko dla odświeżonych rodzajów; pozostałe rodzaje zostają."""
        with self._db:
            for kind in kinds:
                self._db.execute("DELETE FROM chain_savings WHERE slug = ? AND kind = ?", (slug, kind))
            for r in rows:
                if r.kind not in kinds:
                    continue
                self._db.execute(
                    "INSERT OR REPLACE INTO chain_savings"
                    " (slug, kind, ext_id, name, price, regular_price, valid_from, valid_to, extra)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        slug,
                        r.kind,
                        r.ext_id,
                        r.name,
                        r.price,
                        r.regular_price,
                        r.valid_from,
                        r.valid_to,
                        json.dumps(r.extra, ensure_ascii=False),
                    ),
                )

    def savings_mark_revealed(self, slug: str, ext_id: str, day: date) -> None:
        """Zapisuje w `extra` kafelka Shakeomatu dzień odsłonięcia (znacznik przeżywa odświeżenie migawki)."""
        with self._db:
            row = self._db.execute(
                "SELECT extra FROM chain_savings WHERE slug = ? AND kind = 'shakeomat' AND ext_id = ?",
                (slug, ext_id),
            ).fetchone()
            if row is None:
                return
            extra = {**json.loads(row[0]), "revealed_on": day.isoformat()}
            self._db.execute(
                "UPDATE chain_savings SET extra = ? WHERE slug = ? AND kind = 'shakeomat' AND ext_id = ?",
                (json.dumps(extra, ensure_ascii=False), slug, ext_id),
            )

    def savings_list(self) -> list[Any]:
        from .chain_savings import SavedSaving

        return [
            SavedSaving(slug, kind, ext_id, name, price, regular, vfrom, vto, json.loads(extra))
            for slug, kind, ext_id, name, price, regular, vfrom, vto, extra in self._db.execute(
                "SELECT slug, kind, ext_id, name, price, regular_price, valid_from, valid_to, extra"
                " FROM chain_savings ORDER BY slug, kind, valid_to, name"
            )
        ]

    def fx_get(self, code: str, day: str) -> float | None:
        row = self._db.execute("SELECT mid FROM fx_rates WHERE code = ? AND day = ?", (code, day)).fetchone()
        return float(row[0]) if row else None

    def fx_put(self, code: str, day: str, mid: float) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO fx_rates (code, day, mid) VALUES (?, ?, ?)"
                " ON CONFLICT(code, day) DO UPDATE SET mid = excluded.mid",
                (code, day, mid),
            )

    def upsert_tickets(
        self,
        account: str,
        tickets: list[dict[str, Any]],
        country: str = "PL",
        fx: Callable[[str, str], float | None] | None = None,
        chain: str = "lidl",
    ) -> int:
        """Dodaje nowe paragony z listy API (zwraca ich liczbę); istniejącym odświeża tylko `articles`.

        Dla kraju innego niż PL kwoty idą w PLN po kursie `fx(waluta, dzień)`; brak kursu = paragon pomijany
        (wróci w następnym przebiegu). Oryginał zostaje w `total_orig`."""
        if country != "PL" and fx is None:
            raise ValueError("fx is required for a foreign country")
        before = self.ticket_count()
        rows: list[tuple[Any, ...]] = []
        for t in tickets:
            day = str(t["date"])[:10]
            total = float(t.get("totalAmount") or 0)
            savings = float(t.get("savings") or 0)
            currency, rate, total_orig = "PLN", 1.0, None
            if country != "PL":
                assert fx is not None
                currency = currency_code(t.get("currency"), country)
                known = self._db.execute("SELECT 1 FROM tickets WHERE id = ?", (str(t["id"]),)).fetchone()
                found = fx(currency, day)
                if found is None and not known:
                    log.warning(
                        "Brak kursu %s z %s — paragon %s wróci w następnym przebiegu", currency, day, t["id"]
                    )
                    continue
                rate = found if found is not None else 1.0
                total_orig = total
                total, savings = round(total * rate, 2), round(savings * rate, 2)
            rows.append(
                (
                    str(t["id"]),
                    account,
                    day,
                    total,
                    savings,
                    int(t.get("couponsUsedCount") or 0),
                    t.get("storeCode"),
                    int(t.get("articlesCount", -1)),
                    country,
                    currency,
                    total_orig,
                    rate,
                    chain,
                )
            )
        with self._db:
            self._db.executemany(
                "INSERT INTO tickets (id, account, day, total, savings, coupons_used, store, articles,"
                " country, currency, total_orig, fx_rate, chain)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(id) DO UPDATE SET articles = excluded.articles",
                rows,
            )
        return self.ticket_count() - before

    def ticket_count(self, account: str | None = None) -> int:
        sql, args = (
            ("SELECT COUNT(*) FROM tickets", ())
            if account is None
            else (
                "SELECT COUNT(*) FROM tickets WHERE account = ?",
                (account,),
            )
        )
        return int(self._db.execute(sql, args).fetchone()[0])

    def last_ticket_date(self) -> date | None:
        row = self._db.execute("SELECT MAX(day) FROM tickets").fetchone()
        return date.fromisoformat(str(row[0])[:10]) if row and row[0] else None

    def pending_details(self, account: str) -> list[str]:
        """Paragony bez pobranych pozycji albo zapisane starszym parserem, od najnowszych."""
        rows = self._db.execute(
            "SELECT id FROM tickets WHERE account = ? AND country = 'PL'"
            " AND (detail_fetched = 0 OR detail_version < ?)"
            " ORDER BY day DESC, id DESC",
            (account, PARSER_VERSION),
        )
        return [r[0] for r in rows]

    def keep_details(self, ticket_id: str) -> bool:
        """Źródło nie oddaje już pobranego paragonu: zostają zapisane pozycje, a paragon schodzi z kolejki.
        False, gdy pozycji jeszcze nigdy nie pobrano."""
        with self._db:
            done = self._db.execute(
                "UPDATE tickets SET detail_version = ? WHERE id = ? AND detail_fetched = 1",
                (PARSER_VERSION, ticket_id),
            )
        return done.rowcount > 0

    def pending_foreign_details(self, account: str, countries: tuple[str, ...]) -> list[tuple[str, str]]:
        """Zagraniczne paragony (id, kraj) z podanych krajów bez pozycji albo zapisane starszym parserem
        zagranicznym; kraj usunięty z `extra_countries` nie jest już odpytywany."""
        wanted = [c for c in countries if c != "PL"]
        if not wanted:
            return []
        marks = ",".join("?" * len(wanted))
        rows = self._db.execute(
            f"SELECT id, country FROM tickets WHERE account = ? AND country IN ({marks})"
            " AND (detail_fetched = 0 OR detail_version < ?)"
            " ORDER BY day DESC, id DESC",
            (account, *wanted, FOREIGN_PARSER_VERSION),
        )
        return [(r[0], r[1]) for r in rows]

    def save_detail(
        self,
        ticket_id: str,
        store: str | None,
        receipt: ParsedReceipt,
        raw: dict[str, Any] | None = None,
        country: str = "PL",
    ) -> bool:
        """Zapisuje pozycje i kopertę paragonu; zwraca False, gdy paragon miał artykuły, a nic nie rozpoznano.

        `raw` to oczyszczona kopia szczegółu (zapisywana skompresowana); bez niej istniejąca kopia zostaje.
        Dla kraju innego niż PL pozycje idą do `foreign_items` (art_id z prefiksem kraju) i tylko wtedy,
        gdy suma (kwota + rabat) zgadza się z `total_orig` paragonu w tolerancji 0,01 — inaczej `parsed = 0`
        i brak pozycji (nigdy zgadywanych).
        """
        row = self._db.execute(
            "SELECT articles, total_orig FROM tickets WHERE id = ?", (ticket_id,)
        ).fetchone()
        foreign = country != "PL"
        if foreign:
            total_orig = row[1] if row is not None else None
            matches = (
                total_orig is not None
                and abs(sum(i.total + i.discount for i in receipt.items) - total_orig) <= 0.01
            )
            parsed = matches if receipt.items else (row is not None and row[0] == 0)
            items = receipt.items if matches else []
            table, version = "foreign_items", FOREIGN_PARSER_VERSION
        else:
            parsed = bool(receipt.items) or (row is not None and row[0] == 0)
            items = receipt.items
            table, version = "items", PARSER_VERSION
        prefix = f"{country}:" if foreign else ""
        st = receipt.store or {}
        with self._db:
            self._db.execute(f"DELETE FROM {table} WHERE ticket_id = ?", (ticket_id,))
            self._db.executemany(
                f"INSERT INTO {table} (ticket_id, line, art_id, name, quantity, unit_price, total, discount,"
                " coupon, is_weight, promo) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (ticket_id, n, prefix + i.art_id, i.name, i.quantity, i.unit_price, i.total, i.discount,
                     i.coupon, int(i.is_weight), i.promo)
                    for n, i in enumerate(items)
                ],
            )  # fmt: skip
            self._db.execute("DELETE FROM ticket_coupons WHERE ticket_id = ?", (ticket_id,))
            self._db.executemany(
                "INSERT INTO ticket_coupons VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (ticket_id, n, c.title, c.coupon_title, c.description, c.discount)
                    for n, c in enumerate(receipt.coupons)
                ],
            )
            self._db.execute(
                "UPDATE tickets SET detail_fetched = 1, parsed = ?, store = COALESCE(?, store),"
                " purchased_at = ?, store_code = ?, store_name = ?, store_address = ?, store_postal = ?,"
                " store_locality = ?, payment = ?, deposit_charged = ?, deposit_refunded = ?,"
                " detail_version = ? WHERE id = ?",
                (
                    int(parsed), store, receipt.purchased_at, st.get("code"), st.get("name"),
                    st.get("address"), st.get("postal"), st.get("locality"), receipt.payment,
                    receipt.deposit_charged, receipt.deposit_refunded, version, ticket_id,
                ),
            )  # fmt: skip
            if raw is not None:
                blob = zlib.compress(json.dumps(raw, ensure_ascii=False).encode(), 6)
                self._db.execute("INSERT OR REPLACE INTO ticket_raw VALUES (?, ?)", (ticket_id, blob))
        if not foreign:
            from .catalog import ingest_receipts  # lokalnie: catalog.py importuje History

            try:
                ingest_receipts(self, ticket_id)
            except Exception:  # katalog cen nigdy nie blokuje zapisu paragonu
                log.exception("Katalog cen: ingest paragonu %s nieudany", ticket_id)
        return parsed

    def ticket_row(self, ticket_id: str) -> dict[str, Any] | None:
        cur = self._db.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,))
        row = cur.fetchone()
        return dict(zip([c[0] for c in cur.description], row, strict=True)) if row else None

    def coupons(self, ticket_id: str) -> list[dict[str, str]]:
        rows = self._db.execute(
            "SELECT title, coupon_title, description, discount FROM ticket_coupons"
            " WHERE ticket_id = ? ORDER BY line",
            (ticket_id,),
        )
        return [{"title": r[0], "coupon_title": r[1], "description": r[2], "discount": r[3]} for r in rows]

    def raw_detail(self, ticket_id: str) -> dict[str, Any] | None:
        row = self._db.execute("SELECT data FROM ticket_raw WHERE ticket_id = ?", (ticket_id,)).fetchone()
        if row is None:
            return None
        detail: dict[str, Any] = json.loads(zlib.decompress(row[0]))
        return detail

    def kaufland_item_keys(self) -> dict[str, list[str]]:
        """Numer artykułu (`itemno`) → kody `k:` z zapisanych paragonów Kauflanda (kupony, E34.3)."""

        def compute() -> dict[str, list[str]]:
            found: dict[str, set[str]] = {}
            for (data,) in self._db.execute(
                "SELECT r.data FROM ticket_raw r JOIN tickets t ON t.id = r.ticket_id"
                " WHERE t.chain = 'kaufland'"
            ):
                for number, code in item_numbers(json.loads(zlib.decompress(data))):
                    found.setdefault(number, set()).add(code)
            return {number: sorted(codes) for number, codes in found.items()}

        return self._cached(("kaufland-items",), compute)

    def reparse(self, parse: Callable[[dict[str, Any]], ParsedReceipt]) -> int:
        """Przetwarza ponownie paragony z zapisanej kopii (po zmianie parsera), bez pytania Lidla."""
        rows = self._db.execute(
            "SELECT t.id FROM tickets t JOIN ticket_raw r ON r.ticket_id = t.id"
            # kopia Kauflanda nie ma wydruku (wagi): te paragony pobiera od nowa import
            " WHERE t.detail_version < ? AND t.country = 'PL' AND t.chain <> 'kaufland'",
            (PARSER_VERSION,),
        ).fetchall()
        done = 0
        for (ticket_id,) in rows:
            detail = self.raw_detail(ticket_id)
            if detail is not None:
                self.save_detail(ticket_id, None, parse(detail))
                done += 1
        return done

    def _resolver(self) -> Callable[[str, str], str]:
        """Most kodu `n:` → kod HTML: najpierw połączenia z `merges`, potem nazwa pasująca do dokładnie
        jednego kodu HTML."""
        return self._cached(("resolver",), self._build_resolver)

    def _build_resolver(self) -> Callable[[str, str], str]:
        merges = dict(self._db.execute("SELECT old, new FROM merges").fetchall())
        names: dict[str, set[str]] = {}
        for art_id, name in self._db.execute(
            # tylko kody Lidla: `n:` to stare paragony, `b:`/`k:` to inne sieci
            "SELECT DISTINCT art_id, name FROM items"
            " WHERE art_id NOT LIKE 'n:%' AND art_id NOT LIKE 'b:%' AND art_id NOT LIKE 'k:%'"
        ):
            names.setdefault(_norm(name), set()).add(art_id)
        unique = {n: next(iter(ids)) for n, ids in names.items() if len(ids) == 1}

        def resolve(art_id: str, name: str) -> str:
            if not art_id.startswith("n:"):
                return art_id
            return merges.get(art_id) or unique.get(_norm(name), art_id)

        return resolve

    def set_merges(self, pairs: Iterable[tuple[str, str]]) -> int:
        """Zastępuje wszystkie połączenia E21 (pusta lista cofa całość); zwraca ich liczbę."""
        rows = {old: new for old, new in pairs if old.startswith("n:")}
        with self._db:
            self._db.execute("DELETE FROM merges")
            self._db.executemany("INSERT INTO merges VALUES (?, ?)", rows.items())
            # kategoria nadana staremu kodowi przechodzi na nowy, jeśli ten jeszcze jej nie ma (E6)
            self._db.executemany(
                "INSERT OR IGNORE INTO product_category SELECT ?, category, source FROM product_category"
                " WHERE art_id = ?",
                [(new, old) for old, new in rows.items()],
            )
        return len(rows)

    def category_of(self, art_id: str) -> tuple[str, str | None]:
        """Kategoria produktu (kod po moście) i jej źródło; bez wiersza `("food", None)` = do sprawdzenia."""
        row = self._db.execute(
            "SELECT category, source FROM product_category WHERE art_id = ?", (art_id,)
        ).fetchone()
        return (row[0], row[1]) if row else UNSET

    def _categories(self) -> dict[str, tuple[str, str | None]]:
        """Kod → (kategoria, źródło)."""
        return {
            a: (c, s) for a, c, s in self._db.execute("SELECT art_id, category, source FROM product_category")
        }

    def set_categories(self, rows: Iterable[tuple[str, str]], source: str) -> int:
        """Zapisuje kategorie produktów; poza `manual` nie nadpisuje ręcznych. Zwraca liczbę zapisanych."""
        rows = list(rows)
        if any(category not in CATEGORIES for _, category in rows):
            raise ValueError(f"kategoria spoza {CATEGORIES}")
        keep = "" if source == "manual" else " WHERE product_category.source <> 'manual'"
        with self._db:
            before = self._db.total_changes
            self._db.executemany(
                "INSERT INTO product_category VALUES (?, ?, ?) ON CONFLICT(art_id) DO UPDATE"
                f" SET category = excluded.category, source = excluded.source{keep}",
                [(art_id, category, source) for art_id, category in rows],
            )
            return self._db.total_changes - before

    def pending_categories(self) -> list[tuple[str, str, float]]:
        """Produkty bez kategorii (Budżet liczy je jako spożywcze): kod, ostatnia nazwa, wydatek; od
        największego wydatku (karta „Kategorie do sprawdzenia”, E6.4)."""
        known = self._categories()
        rows = [(c, p["name"], round(p["spend"], 2)) for c, p in self._products().items() if c not in known]
        return sorted(rows, key=lambda r: (-r[2], r[0]))

    def uncategorized(self, since: date | None = None) -> dict[str, str]:
        """Produkty (po moście) bez kategorii, pierwszy raz kupione od `since` — kod → ostatnia nazwa; do
        klasyfikacji AI (E6.3). Historię sprzed E6 klasyfikuje jednorazowo Claude (E6.2), nie AI."""
        known = self._categories()
        out = {
            code: p["name"]
            for code, p in sorted(self._products().items())
            if code not in known and (since is None or min(p["days"]) >= since.isoformat())
        }
        out.update(self._uncategorized_foreign(known, since))
        return out

    def _uncategorized_foreign(
        self, known: dict[str, tuple[str, str | None]], since: date | None
    ) -> dict[str, str]:
        """Pozycje zagraniczne (art_id z prefiksem kraju) bez kategorii; pusty kod (`CZ:`) pomijamy."""
        first: dict[str, str] = {}
        names: dict[str, str] = {}
        for art_id, name, day in self._db.execute(
            "SELECT i.art_id, i.name, t.day FROM foreign_items i JOIN tickets t ON t.id = i.ticket_id"
            " ORDER BY t.day, i.ticket_id, i.line"
        ):
            if art_id.endswith(":") or art_id in known:
                continue
            first.setdefault(art_id, day)
            names[art_id] = name
        return {a: names[a] for a in sorted(names) if since is None or first[a] >= since.isoformat()}

    def receipt_parts(self, ticket_id: str) -> dict[str, float]:
        """Kwota zapłacona paragonu podzielona na kategorie produktów (jak w pliku dla Budżetu)."""
        parts: dict[str, float] = self.receipts_export(ticket_id)[0]["parts"]
        return parts

    def receipts_export(self, ticket_id: str | None = None) -> list[dict[str, Any]]:
        """E6.5: paragony dla Budżetu Domowego z kwotą zapłaconą podzieloną na kategorie produktów. Część =
        suma pozycji po rabatach i kuponach; kaucja i różnica groszy idą do spożywczych (bez nich: do
        największej części), więc `sum(parts) == paid`. Paragon bez pozycji (niepobrany, nierozpoznany) =
        całość `food`."""
        resolve, known = self._resolver(), self._categories()
        args = () if ticket_id is None else (ticket_id,)
        sums: dict[str, dict[str, float]] = {}
        for tid, art_id, name, total, discount in self._db.execute(
            "SELECT ticket_id, art_id, name, total, discount FROM items"
            + (" WHERE ticket_id = ?" if args else ""),
            args,
        ):
            # po zmianie mostu (nowy kod o tej samej nazwie) zostaje kategoria samego kodu z paragonu
            category = known.get(resolve(art_id, name), known.get(art_id, UNSET))[0]
            parts = sums.setdefault(tid, {})
            parts[category] = parts.get(category, 0.0) + total + discount
        for tid, art_id, total, discount in self._db.execute(
            "SELECT ticket_id, art_id, total, discount FROM foreign_items"
            + (" WHERE ticket_id = ?" if args else ""),
            args,
        ):  # część w walucie paragonu; przeliczana na PLN niżej
            category = known.get(art_id, UNSET)[0]
            parts = sums.setdefault(tid, {})
            parts[category] = parts.get(category, 0.0) + total + discount
        out = []
        for (
            tid,
            account,
            day,
            purchased_at,
            paid,
            payment,
            country,
            currency,
            total_orig,
            fx_rate,
            chain,
        ) in self._db.execute(
            "SELECT id, account, day, purchased_at, total, payment, country, currency, total_orig,"
            " fx_rate, chain FROM tickets" + (" WHERE id = ?" if args else "") + " ORDER BY day, id",
            args,
        ):
            paid = round(paid, 2)
            rate = fx_rate  # PL ma 1.0 z DEFAULT
            parts = {c: round(v * rate, 2) for c, v in sums.get(tid, {}).items() if round(v * rate, 2)}
            if parts:  # kaucja (butelki) i grosze różnicy: do spożywczych, bez nich do największej części
                rest = "food" if "food" in parts else max(parts, key=lambda c: abs(parts[c]))
                parts[rest] = round(parts[rest] + paid - sum(parts.values()), 2)
            parts = {c: v for c, v in parts.items() if v} or {"food": paid}
            out.append(
                {
                    "id": tid,
                    "account": account,
                    "day": day,
                    "purchased_at": purchased_at,
                    "paid": paid,
                    "payment": payment,
                    "url_path": f"/paragony/{tid}",
                    "parts": parts,
                    "country": country,
                    "currency": currency,
                    "paid_orig": total_orig,
                    "fx_rate": rate,
                    "chain": chain,
                }
            )
        return out

    def category_candidates(self) -> list[dict[str, Any]]:
        """E6: wszystkie produkty po moście z nazwami, liczbą zakupów, wydatkiem i obecną kategorią — do
        jednorazowej klasyfikacji historii; od największego wydatku."""
        known, out = self._categories(), []
        for code, p in self._products().items():
            category, source = known.get(code, UNSET)
            out.append(
                {
                    "code": code,
                    "names": sorted(p["names"]),
                    "purchases": len(p["days"]),
                    "spend": round(p["spend"], 2),
                    "category": category,
                    "source": source,
                }
            )
        out.sort(key=lambda c: (-c["spend"], c["code"]))
        return out

    def _products(
        self, start: date | None = None, end: date | None = None, chain: str | None = None
    ) -> dict[str, dict[str, Any]]:
        """Pozycje z paragonów z dni `start`–`end` (domknięty, bez zakresu: całość) zebrane per produkt
        (po moście nazw); nazwa i cena z ostatniego zakupu."""
        return self._cached(
            ("products", start, end, chain), lambda: self._collect_products(start, end, chain)
        )

    def _collect_products(
        self, start: date | None, end: date | None, chain: str | None
    ) -> dict[str, dict[str, Any]]:
        resolve = self._resolver()
        where, args = _receipt_where(ReceiptFilter(start=start, end=end, chain=chain))
        rows = self._db.execute(
            "SELECT i.art_id, i.name, i.quantity, i.unit_price, i.ticket_id, t.day, i.discount, i.coupon,"
            f" i.total, i.is_weight FROM items i JOIN tickets t ON t.id = i.ticket_id WHERE 1 = 1{where}"
            " ORDER BY t.day, i.ticket_id, i.line",
            args,
        )
        acc: dict[str, dict[str, Any]] = {}
        for art_id, name, qty, price, ticket_id, day, discount, coupon, total, weight in rows:
            p = acc.setdefault(
                resolve(art_id, name),
                {
                    "tickets": set(), "days": set(), "names": set(), "qty": 0.0, "uses": 0,
                    "discount": 0.0, "coupon": 0.0, "spend": 0.0,
                },
            )  # fmt: skip
            p["names"].add(name)
            p["tickets"].add(ticket_id)
            p["days"].add(day)
            p["qty"] += qty
            p["uses"] += coupon < 0
            p["discount"] += discount
            p["coupon"] += coupon
            p["spend"] += total + discount
            p["name"], p["price"], p["last"], p["weight"] = name, price, day, bool(weight)
        return acc

    def purchase_aggregates(self, months: int, today: date | None = None) -> list[dict[str, Any]]:
        """Agregat zakupów per produkt (kod po moście nazw) z ostatnich `months` miesięcy: most do Diety (E2).
        Tylko `items` (bez `foreign_items`); kategoria z `product_category`, brak wiersza = `food`.
        `spend` po rabacie (`total + discount`), jak w zakładce Produkty."""
        end = today or date.today()
        total = end.year * 12 + end.month - 1 - months
        year, month = divmod(total, 12)
        month += 1
        day = min(end.day, calendar.monthrange(year, month)[1])
        start = date(year, month, day).isoformat()
        resolve, categories = self._resolver(), self._categories()
        rows = self._db.execute(
            "SELECT i.art_id, i.name, i.total + i.discount, t.day, t.chain, i.quantity, i.is_weight"
            " FROM items i JOIN tickets t ON t.id = i.ticket_id"
            " WHERE t.day >= ? AND t.day <= ? ORDER BY t.day, i.ticket_id, i.line",
            (start, end.isoformat()),
        )
        acc: dict[str, dict[str, Any]] = {}
        for art_id, name, amount, day_s, chain, quantity, is_weight in rows:
            p = acc.setdefault(
                resolve(art_id, name),
                {"names": Counter(), "days": set(), "spend": 0.0, "units": [], "is_weight": None},
            )
            p["names"][name] += 1
            p["days"].add(day_s)
            p["spend"] += amount
            p["chain"] = chain  # ostatni paragon wygrywa (wiersze rosnąco po dniu)
            if quantity > 0 and amount > 0:  # sztuki albo kg (is_weight); cena za jednostkę, po rabacie
                p["units"].append((bool(is_weight), amount / quantity))
                p["is_weight"] = bool(is_weight)
        out = []
        for code, p in sorted(acc.items()):
            days = sorted(p["days"])
            # jedna jednostka ceny: ta z ostatniego paragonu (kg i szt. tego samego kodu się nie mieszają)
            units = [u for w, u in p["units"] if w == p["is_weight"]]
            out.append(
                {
                    "code": code,
                    "chain": p["chain"],
                    "name": p["names"].most_common(1)[0][0],
                    "names": sorted(p["names"]),
                    "purchases": len(days),
                    "spend": round(p["spend"], 2),
                    "first": days[0],
                    "last": days[-1],
                    "dates": days,
                    "category": categories.get(code, ("food", None))[0],
                    "unit_price": round(statistics.median(units), 2) if units else None,
                    "last_unit_price": round(units[-1], 2) if units else None,
                    "is_weight": p["is_weight"],
                }
            )
        return out

    def product_name(self, art_id: str) -> str | None:
        """Ostatnia nazwa produktu z paragonów (kod po moście nazw albo `n:<EAN>`)."""
        return self.product_names([art_id]).get(art_id)

    def product_names(self, codes: Iterable[str]) -> dict[str, str]:
        """Jak `product_name`, ale dla wielu kodów naraz (jedno zapytanie); kody bez nazwy są pominięte."""
        wanted = set(codes)
        found: dict[str, str] = {}
        if not wanted:
            return found
        resolve = self._resolver()
        for code, name in self._db.execute(
            "SELECT i.art_id, i.name FROM items i JOIN tickets t ON t.id = i.ticket_id ORDER BY t.day DESC"
        ):
            art_id = resolve(code, name)
            if art_id in wanted and art_id not in found:
                found[art_id] = str(name)
                if len(found) == len(wanted):
                    break
        return found

    def ranking(
        self, start: date | None = None, end: date | None = None, query: str = ""
    ) -> list[RankedProduct]:
        """Najczęściej kupowane w dniach `start`–`end` (domyślnie cała historia); z `query` tylko produkty,
        których któraś nazwa z paragonów pasuje do frazy (także stare skróty po moście nazw, E8)."""
        ranked = []
        for key, p in self._products(start, end).items():
            if query and not any(matches(n, query) for n in p["names"]):
                continue
            days = sorted(date.fromisoformat(d) for d in p["days"])
            cycle = (days[-1] - days[0]).days / (len(days) - 1) if len(days) > 1 else None
            ranked.append(
                RankedProduct(
                    key, p["name"], len(p["tickets"]), round(p["qty"], 3), p["price"], p["last"], cycle
                )
            )
        ranked.sort(key=lambda r: (-r.purchases, r.name))
        return ranked

    def coupon_candidates(self, today: date | None = None) -> list[CouponCandidate]:
        """Produkty kupowane regularnie (≥ `CANDIDATE_MIN_PURCHASES` paragonów w ostatnich 365 dniach, cały
        dom) — kandydaci do auto-aktywacji kuponów. Zapisujemy tylko odznaczenia, więc nowy jest włączony.
        Do tego produkty z gwiazdką spoza progu (E15.4, `regular=False`, zakupy z całej historii, zawsze
        włączone) — kupony, promocje i gazetka obejmują je tak samo."""
        opted_out = {r[0] for r in self._db.execute("SELECT art_id FROM coupon_optout")}
        watched = self.watched_codes()

        def candidate(key: str, p: dict[str, Any], regular: bool) -> CouponCandidate:
            matchable = not key.startswith("n:")
            return CouponCandidate(
                key,
                p["name"],
                len(p["tickets"]),
                p["last"],
                p["uses"],
                round(-p["coupon"], 2),
                round(p["coupon"] - p["discount"], 2),
                matchable,
                matchable and key not in opted_out,  # gwiazdka kasuje odznaczenie (`set_watched`)
                matchable and key in watched,
                regular,
            )

        out = [
            candidate(key, p, True)
            for key, p in self._products(_year_ago(today)).items()
            if len(p["tickets"]) >= CANDIDATE_MIN_PURCHASES
        ]
        extra = watched - {c.art_id for c in out}
        if extra:
            out += [candidate(key, p, False) for key, p in self._products().items() if key in extra]
        out.sort(key=lambda c: (-c.purchases, c.name))
        return out

    def merge_candidates(self) -> dict[str, list[dict[str, Any]]]:
        """E21: stare kody `n:` bez mostu po nazwie (`old`) i wszystkie nowe kody (`new`; `bridged` = wskazuje
        na nie któryś stary) — do jednorazowego dopasowania; od najczęściej kupowanych. Nazwy i ceny tylko
        z pozycji pod danym kodem; cena = mediana ceny półkowej."""
        resolve = self._resolver()
        acc: dict[str, dict[str, Any]] = {}
        bridged: set[str] = set()
        for art_id, name, day, price, weight in self._db.execute(
            "SELECT i.art_id, i.name, t.day, i.unit_price, i.is_weight FROM items i"
            " JOIN tickets t ON t.id = i.ticket_id WHERE i.quantity > 0 AND i.unit_price > 0 ORDER BY t.day"
        ):
            key = resolve(art_id, name)
            if key != art_id:
                bridged.add(key)
                continue
            p = acc.setdefault(key, {"names": [], "prices": [], "days": set(), "weight": False})
            if name not in p["names"]:
                p["names"].append(name)
            p["prices"].append(price)
            p["days"].add(day)
            p["weight"] = bool(weight)
        out: dict[str, list[dict[str, Any]]] = {"old": [], "new": []}
        for key, p in acc.items():
            entry = {
                "code": key,
                "names": p["names"],
                "weight": p["weight"],
                "price": statistics.median(p["prices"]),
                "purchases": len(p["days"]),
                "first": min(p["days"]),
                "last": max(p["days"]),
            }
            if key.startswith("n:"):
                out["old"].append(entry)
                continue
            out["new"].append({**entry, "bridged": key in bridged})
        for side in out.values():
            side.sort(key=lambda c: (-c["purchases"], c["code"]))
        return out

    def other_products(self, query: str, listed: set[str], limit: int = 20) -> list[RankedProduct]:
        """Kupione kiedykolwiek produkty z kodem artykułu spoza listy `listed` („Kupowane regularnie”)
        pasujące do frazy — do nadania gwiazdki (E15.4)."""
        found = [
            r
            for r in self.ranking()
            if not r.art_id.startswith("n:") and r.art_id not in listed and matches(r.name, query)
        ]
        return found[:limit]

    def enabled_candidates(self, today: date | None = None) -> list[CouponCandidate]:
        """Lista „Kupowane regularnie” z włączonym przełącznikiem (kupony, promocje, gazetka)."""
        return [c for c in self.coupon_candidates(today) if c.enabled]

    def enabled_codes(self, today: date | None = None) -> set[str]:
        return {c.art_id for c in self.enabled_candidates(today)}

    def set_auto_activate(self, art_id: str, enabled: bool) -> None:
        with self._db:
            if enabled:
                self._db.execute("DELETE FROM coupon_optout WHERE art_id = ?", (art_id,))
            else:
                self._db.execute("INSERT OR IGNORE INTO coupon_optout VALUES (?)", (art_id,))
                self._db.execute("DELETE FROM watched WHERE art_id = ?", (art_id,))

    def watched_codes(self) -> set[str]:
        return {r[0] for r in self._db.execute("SELECT art_id FROM watched")}

    def set_watched(self, art_id: str, on: bool) -> None:
        """Gwiazdka E15; obserwowany produkt jest zawsze auto-aktywowany (i odwrotnie: wyłączenie
        auto-aktywacji zdejmuje gwiazdkę)."""
        with self._db:
            if on:
                self._db.execute("INSERT OR IGNORE INTO watched VALUES (?)", (art_id,))
                self._db.execute("DELETE FROM coupon_optout WHERE art_id = ?", (art_id,))
            else:
                self._db.execute("DELETE FROM watched WHERE art_id = ?", (art_id,))

    def watched_coupons(self, today: date) -> list[WatchedCoupon]:
        """Kupony z bieżącej listy Lidla, ważne co najmniej do dziś, z kodem obserwowanego produktu."""
        watched = self.watched_codes()
        rows = self._db.execute(
            "SELECT account, promotion_id, title, discount, valid_to, article_ids FROM coupons"
            " WHERE gone_at IS NULL AND substr(valid_to, 1, 10) >= ? ORDER BY valid_to, title",
            (today.isoformat(),),
        )
        return [
            WatchedCoupon(account, pid, title, discount, date.fromisoformat(valid_to[:10]))
            for account, pid, title, discount, valid_to, ids in rows
            if watched.intersection(ids.split(","))
        ]

    def watched_sent_keys(self) -> set[str]:
        return {r[0] for r in self._db.execute("SELECT key FROM watched_sent")}

    def log_event(
        self,
        area: str,
        level: str,
        summary: str,
        detail: dict[str, Any] | None = None,
        *,
        duration_ms: int | None = None,
        at: datetime | None = None,
    ) -> None:
        """Wpis dziennika; błąd zapisu tylko w logu — dziennik nigdy nie przerywa przebiegu."""
        ts = (at or datetime.now()).isoformat(timespec="seconds")
        try:
            with self._db:
                self._db.execute(
                    "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)",
                    (ts, area, level, summary, json.dumps(detail or {}, ensure_ascii=False), duration_ms),
                )
        except sqlite3.Error:
            log.exception("Dziennik: zapis nieudany (%s: %s)", area, summary)

    def events(self, since: datetime, area: str | None = None, limit: int = -1) -> list[Event]:
        """Wpisy od `since`, najnowsze pierwsze (-1 = bez limitu: reguły Statusu potrzebują całych 30 dni)."""
        rows = self._db.execute(
            "SELECT * FROM events WHERE ts >= ? AND (? IS NULL OR area = ?)"
            " ORDER BY ts DESC, rowid DESC LIMIT ?",
            (since.isoformat(timespec="seconds"), area, area, limit),
        )
        return [
            Event(datetime.fromisoformat(ts), a, lvl, s, json.loads(d), ms) for ts, a, lvl, s, d, ms in rows
        ]

    def prune_events(self, before: datetime) -> None:
        with self._db:
            self._db.execute("DELETE FROM events WHERE ts < ?", (before.isoformat(timespec="seconds"),))

    def unmark_watched_sent(self, keys: Iterable[str]) -> None:
        with self._db:
            self._db.executemany("DELETE FROM watched_sent WHERE key = ?", [(k,) for k in keys])

    def mark_watched_sent(self, keys: Iterable[str], sent_at: str) -> None:
        with self._db:
            self._db.executemany(
                "INSERT OR IGNORE INTO watched_sent VALUES (?, ?)", [(k, sent_at) for k in keys]
            )

    def save_coupons(self, account: str, coupons: Iterable[Coupon], seen_at: str) -> None:
        """Bieżąca lista kuponów konta; status ostatniej decyzji zostaje, kupony spoza listy trafiają
        do archiwum (`gone_at`) zamiast znikać — z archiwum liczymy skuteczność (E16)."""
        with self._db:
            self._db.executemany(
                "INSERT INTO coupons (account, promotion_id, coupon_id, title, discount, valid_from,"
                " valid_to, activated, seen_at, article_ids, online, chain)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (account, promotion_id) DO UPDATE SET coupon_id = excluded.coupon_id,"
                " title = excluded.title, discount = excluded.discount, valid_from = excluded.valid_from,"
                " valid_to = excluded.valid_to, activated = excluded.activated, seen_at = excluded.seen_at,"
                " article_ids = excluded.article_ids, online = excluded.online, gone_at = NULL",
                [
                    (account, c.promotion_id, c.coupon_id, c.title, c.discount, c.valid_from.isoformat(),
                     c.valid_to.isoformat(), int(c.activated), seen_at, ",".join(c.article_ids),
                     int(c.online), c.chain)
                    for c in coupons
                ],
            )  # fmt: skip
            self._db.execute(
                "UPDATE coupons SET gone_at = ? WHERE account = ? AND seen_at != ? AND gone_at IS NULL",
                (seen_at, account, seen_at),
            )

    def set_coupon_statuses(self, account: str, rows: list[tuple[str, str, str | None]]) -> None:
        """Decyzje przebiegu: (`promotionId`, status, `id` po udanej aktywacji albo None)."""
        with self._db:
            self._db.executemany(
                "UPDATE coupons SET status = ?, coupon_id = COALESCE(?, coupon_id),"
                " activated = MAX(activated, ?) WHERE account = ? AND promotion_id = ?",
                [
                    (status, cid, int(status in ("activated", "manual")), account, pid)
                    for pid, status, cid in rows
                ],
            )

    def account_coupons(self, account: str) -> list[dict[str, Any]]:
        cur = self._db.execute(
            "SELECT * FROM coupons WHERE account = ? AND gone_at IS NULL ORDER BY valid_to, title", (account,)
        )
        names = [d[0] for d in cur.description]
        return [dict(zip(names, row, strict=True)) for row in cur]

    def main_store(self, today: date | None = None) -> str | None:
        """Sklep z największą liczbą paragonów w ostatnich 365 dniach (kod jak `PL0001`)."""
        row = self._db.execute(
            "SELECT store_code FROM tickets WHERE store_code IS NOT NULL AND chain = 'lidl'"
            " AND country = 'PL' AND day >= ?"
            " GROUP BY store_code ORDER BY COUNT(*) DESC LIMIT 1",
            (_year_ago(today).isoformat(),),
        ).fetchone()
        return row[0] if row else None

    def main_kaufland_store(self, today: date | None = None) -> str | None:
        """Sklep Kauflanda z największą liczbą paragonów w ostatnich 365 dniach, jako cookie `PL<numer>`
        (E34.4); kod `k:PL1234` i `k:1234` dają to samo, inny kształt to None."""
        row = self._db.execute(
            "SELECT store_code FROM tickets WHERE store_code IS NOT NULL AND chain = 'kaufland'"
            " AND country = 'PL' AND day >= ?"
            " GROUP BY store_code ORDER BY COUNT(*) DESC LIMIT 1",
            (_year_ago(today).isoformat(),),
        ).fetchone()
        if not row:
            return None
        number = str(row[0]).removeprefix("k:")
        store = number if number.startswith("PL") else f"PL{number}"
        return store if _KAUFLAND_STORE.fullmatch(store) else None

    def has_leaflet(self, flyer_id: str) -> bool:
        return (
            self._db.execute("SELECT 1 FROM leaflet_batches WHERE flyer_id = ?", (flyer_id,)).fetchone()
            is not None
        )

    def add_leaflet(
        self, flyer_id: str, batches: list[list[Any]], start: date, end: date, today: date | None = None
    ) -> None:
        """Nowa gazetka: paczki stron (lista [numer, adres obrazu]) do przetworzenia; gazetki starsze niż
        30 dni po końcu znikają razem z trafieniami."""
        old = ((today or date.today()) - timedelta(days=30)).isoformat()
        with self._db:
            self._db.executemany(
                "INSERT OR IGNORE INTO leaflet_batches (flyer_id, batch, pages, start, end)"
                " VALUES (?, ?, ?, ?, ?)",
                [
                    (flyer_id, n, json.dumps(b), start.isoformat(), end.isoformat())
                    for n, b in enumerate(batches)
                ],
            )
            self._db.execute("DELETE FROM leaflet_batches WHERE end < ?", (old,))
            self._db.execute("DELETE FROM leaflet_matches WHERE end < ?", (old,))

    def next_leaflet_batch(self, now: str) -> dict[str, Any] | None:
        """Najstarsza paczka gotowa do próby; paczki gazetki, która już się skończyła, niczego nie zmienią."""
        cur = self._db.execute(
            "SELECT * FROM leaflet_batches WHERE status = 'pending' AND next_try <= ? AND end >= ?"
            " ORDER BY start, flyer_id, batch LIMIT 1",
            (now, now[:10]),
        )
        row = cur.fetchone()
        if row is None:
            return None
        out = dict(zip([c[0] for c in cur.description], row, strict=True))
        out["pages"] = json.loads(out["pages"])
        return out

    def revive_leaflet_batches(self, now: str) -> int:
        """Paczki odłożone po `MAX_ATTEMPTS` próbach wracają do kolejki od ustalonej godziny, dopóki gazetka
        trwa; licznik prób od zera. Zwraca liczbę wskrzeszonych."""
        with self._db:
            cur = self._db.execute(
                "UPDATE leaflet_batches SET status = 'pending', attempts = 0, next_try = ''"
                " WHERE status = 'failed' AND next_try <= ? AND end >= ?",
                (now, now[:10]),
            )
        return cur.rowcount

    def has_pending_leaflet(self, today: date | None = None) -> bool:
        """Czeka paczka trwającej gazetki (po jej końcu paczki niczego już nie zmienią)."""
        row = self._db.execute(
            "SELECT 1 FROM leaflet_batches WHERE status = 'pending' AND end >= ?",
            ((today or date.today()).isoformat(),),
        ).fetchone()
        return row is not None

    def leaflet_progress(self) -> list[LeafletProgress]:
        """Stan paczek każdej zapisanej gazetki (zakładka Status, E23), najnowsza pierwsza."""
        rows = self._db.execute(
            "SELECT b.flyer_id, b.start, b.end, SUM(b.status = 'done'), SUM(b.status = 'pending'),"
            " SUM(b.status = 'failed'), MIN(CASE WHEN b.status = 'pending' THEN b.next_try END),"
            " (SELECT COUNT(*) FROM leaflet_matches m WHERE m.flyer_id = b.flyer_id)"
            " FROM leaflet_batches b GROUP BY b.flyer_id ORDER BY b.start DESC"
        )
        return [
            LeafletProgress(
                fid,
                date.fromisoformat(s),
                date.fromisoformat(e),
                done,
                pending,
                failed,
                datetime.fromisoformat(nt) if nt else None,
                matches,
            )  # fmt: skip
            for fid, s, e, done, pending, failed, nt, matches in rows
        ]

    def set_leaflet_batch(self, flyer_id: str, batch: int, status: str, attempts: int, next_try: str) -> None:
        with self._db:
            self._db.execute(
                "UPDATE leaflet_batches SET status = ?, attempts = ?, next_try = ?"
                " WHERE flyer_id = ? AND batch = ?",
                (status, attempts, next_try, flyer_id, batch),
            )

    def save_leaflet_matches(self, flyer_id: str, promos: Iterable[Promotion]) -> None:
        with self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO leaflet_matches VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (flyer_id, p.art_id, p.start.isoformat(), p.title, p.discount, p.end.isoformat())
                    for p in promos
                ],
            )

    def leaflet_matches_active(self, today: date) -> list[tuple[str, str, str, str, str]]:
        """Promocje z gazetki trwające `today` w kolejności pól `Promotion` (kod, nazwa, rabat, start,
        koniec; daty ISO)."""
        cur = self._db.execute(
            "SELECT art_id, title, discount, start, end FROM leaflet_matches"
            " WHERE start <= ? AND end >= ? ORDER BY title",
            (today.isoformat(), today.isoformat()),
        )
        return list(cur)

    def coupons_active(self, today: date) -> list[tuple[str, str]]:
        """Kupony z bieżącej listy (nie zarchiwizowane), ważne co najmniej do `today`: (tytuł, koniec
        ważności ISO); bez powtórzeń, po tytule (E31.2, wyszukiwarka)."""
        rows = self._db.execute(
            "SELECT DISTINCT title, substr(valid_to, 1, 10) FROM coupons"
            " WHERE gone_at IS NULL AND substr(valid_to, 1, 10) >= ? AND chain <> 'kaufland' ORDER BY title",
            (today.isoformat(),),
        )
        return [(title, valid_to) for title, valid_to in rows]

    def kaufland_coupons_active(self, today: date) -> list[tuple[str, str]]:
        """Kupony Kauflanda z bieżącej listy (nie zarchiwizowane), ważne co najmniej do `today`: (tytuł,
        koniec ważności ISO); bez powtórzeń, po tytule (E34.4, wyszukiwarka)."""
        rows = self._db.execute(
            "SELECT DISTINCT title, substr(valid_to, 1, 10) FROM coupons"
            " WHERE gone_at IS NULL AND substr(valid_to, 1, 10) >= ? AND chain = 'kaufland' ORDER BY title",
            (today.isoformat(),),
        )
        return [(title, valid_to) for title, valid_to in rows]

    def savings_kpi(self, today: date | None = None) -> SavingsKpi:
        """Oszczędności z rabatów na pozycjach (kupony Lidl Plus osobno od promocji); lista API ma to pole
        tylko dla garstki najnowszych paragonów, więc go nie używamy."""
        since = _year_ago(today).isoformat()
        t = self._db.execute(
            "SELECT COUNT(*), COALESCE(SUM(detail_fetched), 0),"
            " COALESCE(SUM(CASE WHEN detail_fetched = 1 AND parsed = 0 THEN 1 ELSE 0 END), 0),"
            " COALESCE(SUM(coupons_used), 0), MIN(day), MAX(day) FROM tickets WHERE country = 'PL'"
        ).fetchone()
        d = self._db.execute(
            "SELECT SUM(i.discount), SUM(i.coupon), SUM(CASE WHEN t.day >= ? THEN i.discount END)"
            " FROM items i JOIN tickets t ON t.id = i.ticket_id",
            (since,),
        ).fetchone()
        total, coupons, last_12m = (round(0.0 - (v or 0.0), 2) for v in d)
        return SavingsKpi(
            tickets=t[0],
            with_details=t[1],
            unparsed=t[2],
            total=total,
            coupons=coupons,
            promotions=round(total - coupons, 2),
            last_12m=last_12m,
            coupons_used=t[3],
            first_date=t[4],
            last_date=t[5],
        )

    def coupon_effect(self, today: date | None = None) -> CouponEffect:
        """Kupony i promocje (zł, rabaty z pozycji) z ostatnich 30 dni vs średnia 30-dniowa z 365 dni przed
        `ADDON_START`; bez paragonów w tamtym okresie nie ma procentu."""
        today = today or date.today()
        return self._cached(("effect", today), lambda: self._coupon_effect(today))

    def _coupon_effect(self, today: date) -> CouponEffect:
        base_start = ADDON_START - timedelta(days=365)
        row = self._db.execute(
            "SELECT"
            " SUM(CASE WHEN t.day > :s AND t.day <= :e THEN i.coupon END),"
            " SUM(CASE WHEN t.day > :s AND t.day <= :e THEN i.discount END),"
            " SUM(CASE WHEN t.day >= :b0 AND t.day < :b1 THEN i.coupon END),"
            " SUM(CASE WHEN t.day >= :b0 AND t.day < :b1 THEN i.discount END)"
            " FROM items i JOIN tickets t ON t.id = i.ticket_id WHERE t.chain <> 'kaufland'",
            {
                "s": (today - timedelta(days=EFFECT_DAYS)).isoformat(),
                "e": today.isoformat(),
                "b0": base_start.isoformat(),
                "b1": ADDON_START.isoformat(),
            },
        ).fetchone()
        coupons, total, coupons_b, total_b = (0.0 - (v or 0.0) for v in row)
        coupons_b, total_b = (v * EFFECT_DAYS / 365 for v in (coupons_b, total_b))
        delta = coupons - coupons_b
        return CouponEffect(
            coupons=round(coupons, 2),
            coupons_before=round(coupons_b, 2),
            promotions=round(total - coupons, 2),
            promotions_before=round(total_b - coupons_b, 2),
            delta=round(delta, 2),
            delta_pct=round(delta / coupons_b * 100, 1) if coupons_b > 0 else None,
        )

    def activated_coupons(self, now: datetime, since: datetime | None = None) -> list[ActivatedCoupon]:
        """Aktywowane kupony (także z archiwum) ze statusem: kupon produktowy jest wykorzystany, gdy na
        paragonie tego konta w oknie ważności jest pozycja z rabatem kuponowym i kodem z `article_ids`.
        Bez kodów (ogólne, sprzed 0.9.2) status to `unknown`. `since` odcina kupony wygasłe wcześniej."""
        out = []
        rows = self._db.execute(
            "SELECT account, title, discount, valid_from, valid_to, article_ids FROM coupons"
            " WHERE activated = 1 AND valid_to >= ? AND chain <> 'kaufland' ORDER BY valid_to DESC, title",
            (since.astimezone(UTC).isoformat() if since else "",),
        ).fetchall()
        for account, title, discount, valid_from, valid_to, codes in rows:
            ids = codes.split(",") if codes else []
            end = datetime.fromisoformat(valid_to)
            if not ids:
                status = "unknown"
            elif self._coupon_used(account, ids, valid_from, valid_to):
                status = "used"
            else:
                status = "lost" if end <= now else "pending"
            out.append(ActivatedCoupon(account, title, discount, valid_to, status))
        return out

    def _coupon_used(self, account: str, ids: list[str], valid_from: str, valid_to: str) -> bool:
        first = datetime.fromisoformat(valid_from).astimezone().date().isoformat()
        last = datetime.fromisoformat(valid_to).astimezone().date().isoformat()
        marks = ",".join("?" * len(ids))
        return (
            self._db.execute(
                "SELECT 1 FROM items i JOIN tickets t ON t.id = i.ticket_id"
                f" WHERE t.account = ? AND i.coupon < 0 AND i.art_id IN ({marks}) AND t.day BETWEEN ? AND ?",
                [account, *ids, first, last],
            ).fetchone()
            is not None
        )

    def purchase_totals(
        self, start: date | None = None, end: date | None = None, chain: str | None = None
    ) -> PurchaseTotals:
        """Ile zapłacono łącznie oraz kaucje pobrane i zwrócone (zakres dat domknięty, bez zakresu: całość).

        „Zapłacono” to suma kwot paragonów (po rabatach, z saldem kaucji). Kaucje liczymy tylko z paragonów
        przetworzonych bieżącym parserem i rozpoznanych; `with_deposits` mówi, z ilu paragonów.
        Zachodzi (dla paragonów PL): pozycje po rabatach + pobrane − zwrócone = zapłacono.
        „Zapłacono” obejmuje też zagranicę w PLN, kaucje tylko PL.
        """
        where, args = _receipt_where(ReceiptFilter(start=start, end=end, chain=chain))
        paid, tickets = self._db.execute(
            f"SELECT SUM(t.total), COUNT(*) FROM tickets t WHERE 1 = 1{where}", args
        ).fetchone()
        charged, refunded, known = self._db.execute(
            "SELECT SUM(t.deposit_charged), SUM(t.deposit_refunded), COUNT(*) FROM tickets t"
            f" WHERE t.country = 'PL' AND t.parsed = 1 AND t.detail_version >= ?{where}",
            [PARSER_VERSION, *args],
        ).fetchone()
        return PurchaseTotals(
            round(paid or 0.0, 2), round(charged or 0.0, 2), round(refunded or 0.0, 2), tickets, known
        )

    def spend_series(self, start: date, end: date, step: str, art_id: str | None = None) -> list[SpendBucket]:
        """Wydatki netto (cena minus rabaty pozycji, bez kaucji) w przedziałach `step`.

        Zakres jest obustronnie domknięty, puste przedziały dostają zera. Bez `art_id` sumuje
        wszystkie pozycje, z `art_id` tylko jeden produkt (łącznie z jego wpisami ze starszych paragonów).
        """
        if step not in ("week", "month", "quarter", "year"):
            raise ValueError("step")
        if start > end:
            raise ValueError("range")
        resolve = self._resolver()
        rows = self._db.execute(
            "SELECT t.day, i.total + i.discount, i.quantity, i.ticket_id, i.art_id, i.name, i.is_weight"
            " FROM items i JOIN tickets t ON t.id = i.ticket_id WHERE t.day BETWEEN ? AND ?",
            (start.isoformat(), end.isoformat()),
        )
        spend: dict[date, float] = {}
        qty: dict[date, float] = {}
        weight: dict[date, float] = {}
        weight_spend: dict[date, float] = {}
        tickets: dict[date, set[str]] = {}
        weight_tickets: dict[date, set[str]] = {}
        piece_tickets: dict[date, set[str]] = {}
        for day, net, quantity, ticket_id, item_art, item_name, is_weight in rows:
            if art_id is not None and resolve(item_art, item_name) != art_id:
                continue
            b = _bucket_start(date.fromisoformat(day), step)
            spend[b] = spend.get(b, 0.0) + net
            target = weight if is_weight else qty
            target[b] = target.get(b, 0.0) + quantity
            tickets.setdefault(b, set()).add(ticket_id)
            if is_weight:
                weight_spend[b] = weight_spend.get(b, 0.0) + net
                weight_tickets.setdefault(b, set()).add(ticket_id)
            else:
                piece_tickets.setdefault(b, set()).add(ticket_id)
        charged: dict[date, float] = {}
        refunded: dict[date, float] = {}
        if art_id is None:  # kaucje są na poziomie paragonu, nie pozycji
            for day, ch, rf in self._db.execute(
                "SELECT t.day, t.deposit_charged, t.deposit_refunded FROM tickets t"
                " WHERE t.parsed = 1 AND t.detail_version >= ? AND t.day BETWEEN ? AND ?",
                (PARSER_VERSION, start.isoformat(), end.isoformat()),
            ):
                b = _bucket_start(date.fromisoformat(day), step)
                charged[b] = charged.get(b, 0.0) + ch
                refunded[b] = refunded.get(b, 0.0) + rf
        series = []
        b = _bucket_start(start, step)
        while b <= end:
            series.append(
                SpendBucket(
                    b.isoformat(),
                    round(spend.get(b, 0.0), 2),
                    round(qty.get(b, 0.0), 3),
                    len(tickets.get(b, ())),
                    round(weight.get(b, 0.0), 3),
                    round(charged.get(b, 0.0), 2),
                    round(refunded.get(b, 0.0), 2),
                    round(weight_spend.get(b, 0.0), 2),
                    len(weight_tickets.get(b, ())),
                    len(piece_tickets.get(b, ())),
                )
            )
            b = _next_bucket(b, step)
        return series

    def _price_rows(self, chain: str | None = None) -> list[_PriceRow]:
        return self._cached(("price_rows", chain), lambda: self._collect_price_rows(chain))

    def _collect_price_rows(self, chain: str | None) -> list[_PriceRow]:
        resolve = self._resolver()
        chain_sql, chain_args = _receipt_where(ReceiptFilter(chain=chain))
        rows = self._db.execute(
            "SELECT i.art_id, i.name, t.day, i.unit_price, i.total + i.discount, i.quantity, i.is_weight"
            " FROM items i JOIN tickets t ON t.id = i.ticket_id WHERE i.quantity > 0 AND i.unit_price > 0"
            + chain_sql
            + " ORDER BY t.day, i.ticket_id, i.line",
            chain_args,
        )
        return [
            (resolve(art_id, name), name, date.fromisoformat(day), price, paid, qty, bool(weight))
            for art_id, name, day, price, paid, qty, weight in rows
        ]

    def pair_pending(self, country: str | None = None) -> list[tuple[str, str, str]]:
        """Nazwy zagraniczne (`base_name`) bez pary: (kraj, nazwa, przykładowa nazwa z paragonu)."""
        done = {(c, n) for c, n in self._db.execute("SELECT country, foreign_name FROM country_pairs")}
        out: dict[tuple[str, str], str] = {}
        for ctry, name in self._db.execute(
            "SELECT t.country, i.name FROM foreign_items i JOIN tickets t ON t.id = i.ticket_id"
            " ORDER BY t.day, i.ticket_id, i.line"
        ):
            base = base_name(name)
            if not base or (country is not None and ctry != country) or (ctry, base) in done:
                continue
            out.setdefault((ctry, base), name)
        return [(c, n, example) for (c, n), example in sorted(out.items())]

    def pair_foreign_sample(self, country: str, foreign_name: str) -> tuple[str, float] | None:
        """Przykład z najnowszego zakupu: nazwa z paragonu i cena jednostkowa w PLN."""
        rows = self._db.execute(
            "SELECT i.name, i.unit_price * t.fx_rate FROM foreign_items i"
            " JOIN tickets t ON t.id = i.ticket_id"
            " WHERE t.country = ? AND t.fx_rate IS NOT NULL"
            " ORDER BY t.day DESC, i.ticket_id DESC, i.line",
            (country,),
        )
        for name, price in rows:
            if base_name(name) == foreign_name:
                return str(name), float(price)
        return None

    def pl_catalog(self, limit: int = 600) -> list[CatalogItem]:
        """Produkty PL kupowane w ostatnich 12 miesiącach, od największego wydatku."""
        return self._cached(("pl_catalog", limit), lambda: self._pl_catalog(limit))

    def _pl_catalog(self, limit: int) -> list[CatalogItem]:
        return self._catalog(limit, None)

    def _catalog(self, limit: int, chain: str | None) -> list[CatalogItem]:
        since = date.today() - timedelta(days=365)
        last: dict[str, tuple[str, float]] = {}
        spend: dict[str, float] = defaultdict(float)
        for art_id, name, day, price, paid, _qty, _weight in self._price_rows(chain):
            if day < since:
                continue
            last[art_id] = (name, price)
            spend[art_id] += paid
        ranked = sorted(last, key=lambda a: (-spend[a], a))[:limit]
        return [CatalogItem(a, last[a][0], last[a][1], round(spend[a], 2)) for a in ranked]

    def chain_catalog(self, chain: str, limit: int = 600) -> list[CatalogItem]:
        """Jak `pl_catalog`, ale tylko produkty jednej sieci (E28.4)."""
        return self._cached(("chain_catalog", chain, limit), lambda: self._catalog(limit, chain))

    def chain_pending(self) -> list[tuple[str, str]]:
        """Produkty Biedronki i Kauflanda z 365 dni bez wiersza `chain_pairs`: (kod, ostatnia nazwa),
        od największego wydatku (łącznie dla obu sieci)."""
        done = {a for (a,) in self._db.execute("SELECT b_art_id FROM chain_pairs")}
        items = sorted(self.other_catalog(), key=lambda c: (-c.spend, c.art_id))
        return [(c.art_id, c.name) for c in items if c.art_id not in done]

    def other_catalog(self) -> list[CatalogItem]:
        """Katalogi produktów spoza Lidla (Biedronka i Kaufland), sklejone."""
        return [c for chain in OTHER_CHAINS for c in self.chain_catalog(chain, limit=10**6)]

    def ean_matches(self, b_ids: Iterable[str]) -> dict[str, str]:
        """`b:<EAN>` / `k:<EAN>` → kod Lidla (po moście), gdy Lidl ma `n:<EAN>`; EAN to 8–14 cyfr."""
        resolve = self._resolver()
        out: dict[str, str] = {}
        for b_id in b_ids:
            ean = ean_of(b_id)
            if ean is None:
                continue
            row = self._db.execute(
                "SELECT name FROM items WHERE art_id = ? ORDER BY ticket_id DESC LIMIT 1", (f"n:{ean}",)
            ).fetchone()
            if row:
                out[b_id] = resolve(f"n:{ean}", row[0])
        return out

    def chain_pair_propose(self, b_id: str, candidates: list[str]) -> bool:
        """Propozycja AI; istniejący wiersz zostaje nietknięty. True = nowy wiersz."""
        with self._db:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO chain_pairs (b_art_id, status, source, candidates)"
                " VALUES (?, 'proposed', 'ai', ?)",
                (b_id, json.dumps(candidates)),
            )
        return cur.rowcount > 0

    def chain_pair_approve(self, b_id: str, lidl_id: str, source: str) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO chain_pairs (b_art_id, status, lidl_art_id, source, decided_at)"
                " VALUES (?, 'approved', ?, ?, ?) ON CONFLICT(b_art_id) DO UPDATE SET status = 'approved',"
                " lidl_art_id = excluded.lidl_art_id, source = excluded.source,"
                " decided_at = excluded.decided_at",
                (b_id, lidl_id, source, datetime.now(UTC).isoformat(timespec="seconds")),
            )

    def chain_pair_decide(self, b_id: str, action: str, lidl_id: str | None = None) -> bool:
        """approve (→ `manual`, wymaga `lidl_id`) / reject / undo (→ proposed; para `ean` → rejected,
        żeby auto-parowanie jej nie przywróciło) / restore (para `ean` odrzucona → znów zatwierdzona,
        gdy EAN nadal pasuje; inaczej proposed). False, gdy pary nie ma albo akcja jest zła."""
        row = self._db.execute(
            "SELECT source, status FROM chain_pairs WHERE b_art_id = ?", (b_id,)
        ).fetchone()
        if row is None:
            return False
        now = datetime.now(UTC).isoformat(timespec="seconds")
        sql: str
        args: tuple[str, ...]
        if action == "approve" and lidl_id:
            sql, args = (
                "SET status = 'approved', lidl_art_id = ?, source = 'manual', decided_at = ?",
                (lidl_id, now),
            )
        elif action == "reject":
            sql, args = "SET status = 'rejected', lidl_art_id = NULL, decided_at = ?", (now,)
        elif action == "undo" and row[0] == "ean":
            sql, args = "SET status = 'rejected', lidl_art_id = NULL, decided_at = ?", (now,)
        elif action == "undo":
            sql, args = _PAIR_BACK_TO_PROPOSED, ()
        elif action == "restore" and row[0] == "ean" and row[1] == "rejected":
            lidl = self.ean_matches([b_id]).get(b_id)
            if lidl:
                sql, args = (
                    "SET status = 'approved', lidl_art_id = ?, source = 'ean', decided_at = ?",
                    (lidl, now),
                )
            else:
                sql, args = _PAIR_BACK_TO_PROPOSED, ()
        else:
            return False
        with self._db:
            self._db.execute(f"UPDATE chain_pairs {sql} WHERE b_art_id = ?", (*args, b_id))
        return True

    def chain_pair_list(self) -> list[ChainPair]:
        names: dict[str, str] = {}
        for art_id, name, *_rest in self._price_rows():
            names[art_id] = name
        rows = self._db.execute(
            "SELECT b_art_id, status, lidl_art_id, source, candidates FROM chain_pairs"
        ).fetchall()
        out = [
            ChainPair(b, names.get(b, b), st, lid, names.get(lid) if lid else None, src, json.loads(c))
            for b, st, lid, src, c in rows
        ]
        return sorted(out, key=lambda p: (p.b_name.lower(), p.b_art_id))

    def get_setting(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return str(row[0]) if row else None

    def set_setting(self, key: str, value: str) -> None:
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))

    def shelf_replace(self, store: str, rows: list[ShelfPrice], cleared: Iterable[str] = ()) -> None:
        """Upsert odczytanych cen półkowych sklepu; `cleared` = EAN-y odczytane bez ceny (stary wiersz znika);
        pozostałe wiersze zostają."""
        with self._db:
            self._db.executemany(
                "DELETE FROM shelf_prices WHERE store = ? AND ean = ?", [(store, e) for e in cleared]
            )
            self._db.executemany(
                "INSERT OR REPLACE INTO shelf_prices (store, ean, price, regular, omnibus, promo_from,"
                " promo_to, card_only, is_promotion, fetched_at, stock)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        store,
                        r.ean,
                        r.price,
                        r.regular,
                        r.omnibus,
                        r.promo_from,
                        r.promo_to,
                        int(r.card_only),
                        int(r.is_promotion),
                        r.fetched_at,
                        r.stock,
                    )
                    for r in rows
                ],
            )

    def shelf_list(self, store: str | None = None) -> list[ShelfPrice]:
        sql = (
            "SELECT store, ean, price, regular, omnibus, promo_from, promo_to, card_only, is_promotion,"
            " fetched_at, stock FROM shelf_prices"
        )
        params: tuple[str, ...] = ()
        if store is not None:
            sql += " WHERE store = ?"
            params = (store,)
        return [
            ShelfPrice(s, e, p, reg, om, pf, pt, bool(co), bool(ip), fa, st)
            for s, e, p, reg, om, pf, pt, co, ip, fa, st in self._db.execute(
                sql + " ORDER BY store, ean", params
            )
        ]

    def shelf_absent_mark(self, store: str, eans: Iterable[str], now: datetime) -> None:
        """Zapisuje EAN-y z HTTP 404 jako „brak w Biedronce” (odświeża `seen_at`)."""
        stamp = now.isoformat(timespec="seconds")
        with self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO shelf_absent (store, ean, seen_at) VALUES (?, ?, ?)",
                [(store, e, stamp) for e in eans],
            )

    def shelf_absent_list(self, store: str, since: datetime) -> list[str]:
        """EAN-y „brak w Biedronce” widziane nie wcześniej niż `since`, posortowane."""
        rows = self._db.execute(
            "SELECT ean FROM shelf_absent WHERE store = ? AND seen_at >= ? ORDER BY ean",
            (store, since.isoformat(timespec="seconds")),
        )
        return [r[0] for r in rows]

    def shelf_absent_clear(self, store: str, eans: Iterable[str]) -> None:
        with self._db:
            self._db.executemany(
                "DELETE FROM shelf_absent WHERE store = ? AND ean = ?", [(store, e) for e in eans]
            )

    @contextmanager
    def catalog_bulk(self) -> Iterator[None]:
        """Zapisy katalogu w jednej transakcji (backfill: jeden commit zamiast dwóch na pozycję)."""
        self._bulk = True
        try:
            with self._db:
                yield
        finally:
            self._bulk = False

    def _catalog_tx(self) -> Any:
        return nullcontext() if self._bulk else self._db

    def catalog_has_receipt_obs(self) -> bool:
        return (
            self._db.execute("SELECT 1 FROM catalog_obs WHERE source = 'receipt' LIMIT 1").fetchone()
            is not None
        )

    def catalog_receipt_lines(self, ticket_id: str | None = None) -> list[tuple[Any, ...]]:
        """Pozycje paragonów dla katalogu cen: (art_id, nazwa, ilość, cena regularna, kwota po rabacie, dzień,
        sieć), rosnąco po dniu; `ticket_id` ogranicza do jednego paragonu."""
        sql = (
            "SELECT i.art_id, i.name, i.quantity, i.unit_price, i.total + i.discount, t.day, t.chain"
            " FROM items i JOIN tickets t ON t.id = i.ticket_id"
        )
        params: tuple[str, ...] = ()
        if ticket_id is not None:
            sql += " WHERE i.ticket_id = ?"
            params = (ticket_id,)
        return self._db.execute(sql + " ORDER BY t.day, i.ticket_id, i.line", params).fetchall()

    def catalog_upsert_product(
        self,
        *,
        ean: str | None = None,
        lidl_art: str | None = None,
        frisco_id: str | None = None,
        name: str | None = None,
        brand: str | None = None,
        size: float | None = None,
        size_unit: str | None = None,
        authoritative: bool = False,
    ) -> int:
        """Id produktu katalogu po EAN albo kodzie Lidla (tworzy, gdy brak). Dane z feedu (`authoritative`)
        nadpisują nazwę, markę i rozmiar; z paragonu tylko uzupełniają braki."""
        if ean is None and lidl_art is None:
            raise ValueError("catalog_upsert_product: potrzebny ean albo lidl_art")
        col, key = ("ean", ean) if ean is not None else ("lidl_art", lidl_art)
        with self._catalog_tx():
            row = self._db.execute(f"SELECT id FROM catalog_products WHERE {col} = ?", (key,)).fetchone()
            if row is None:
                cur = self._db.execute(
                    "INSERT INTO catalog_products (ean, name, brand, size, size_unit, frisco_id, lidl_art)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (ean, name, brand, size, size_unit, frisco_id, lidl_art),
                )
                return int(cur.lastrowid or 0)
            pid = int(row[0])
            fields = {
                "name": name,
                "brand": brand,
                "size": size,
                "size_unit": size_unit,
                "frisco_id": frisco_id,
            }
            for field, value in fields.items():
                if value is None:
                    continue
                guard = "" if authoritative else f" AND {field} IS NULL"
                self._db.execute(f"UPDATE catalog_products SET {field} = ? WHERE id = ?{guard}", (value, pid))
            return pid

    def catalog_add_obs(
        self,
        product_id: int,
        source: str,
        store: str | None,
        price: float | None,
        regular: float | None,
        observed_at: str,
        promo_from: str | None = None,
        promo_to: str | None = None,
    ) -> bool:
        """Dopisuje obserwację ceny; pomija, gdy poprzednia obserwacja tego źródła (z dnia ≤ `observed_at`)
        ma tę samą cenę, cenę regularną i okno promocji. Obserwacji się nie zmienia ani nie usuwa."""
        last = self._db.execute(
            "SELECT price, regular, promo_from, promo_to FROM catalog_obs"
            " WHERE product_id = ? AND source = ? AND observed_at <= ? ORDER BY observed_at DESC, id DESC",
            (product_id, source, observed_at),
        ).fetchone()
        if last is not None and tuple(last) == (price, regular, promo_from, promo_to):
            return False
        with self._catalog_tx():
            self._db.execute(
                "INSERT INTO catalog_obs (product_id, source, store, price, regular, promo_from, promo_to,"
                " observed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (product_id, source, store, price, regular, promo_from, promo_to, observed_at),
            )
        return True

    def catalog_products(
        self,
        since: str | None = None,
        source: str | None = None,
        history: bool = False,
        eans: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Produkty katalogu z obserwacjami: domyślnie ostatnia per źródło, z `history` wszystkie (rosnąco).
        `since` (data ISO): produkty z obserwacją z tego dnia lub późniejszą; `source` zawęża źródło;
        `eans` — produkty o tych EAN-ach.
        """
        rows = self._db.execute(
            "SELECT p.id, p.ean, p.name, p.brand, p.size, p.size_unit, p.frisco_id, p.sap, p.lidl_art,"
            " p.aliases, o.source, o.store, o.price, o.regular, o.promo_from, o.promo_to, o.observed_at"
            " FROM catalog_products p JOIN catalog_obs o ON o.product_id = p.id"
            " WHERE (? IS NULL OR o.source = ?) ORDER BY p.id, o.observed_at, o.id",
            (source, source),
        )
        out: dict[int, dict[str, Any]] = {}
        newest: dict[int, str] = {}
        latest: dict[int, dict[str, dict[str, Any]]] = {}
        for r in rows:
            pid = r[0]
            if pid not in out:
                out[pid] = {
                    "id": pid, "ean": r[1], "name": r[2], "brand": r[3], "size": r[4], "size_unit": r[5],
                    "frisco_id": r[6], "sap": r[7], "lidl_art": r[8], "aliases": json.loads(r[9]),
                    "observations": [],
                }  # fmt: skip
                latest[pid] = {}
            obs = {
                "source": r[10], "store": r[11], "price": r[12], "regular": r[13],
                "promo_from": r[14], "promo_to": r[15], "observed_at": r[16],
            }  # fmt: skip
            newest[pid] = max(newest.get(pid, ""), r[16])
            latest[pid][r[10]] = obs
            if history:
                out[pid]["observations"].append(obs)
        result = []
        for pid, product in out.items():
            if since is not None and newest[pid] < since:
                continue
            if eans is not None and product["ean"] not in eans:
                continue
            if not history:
                product["observations"] = sorted(latest[pid].values(), key=lambda o: o["source"])
            result.append(product)
        return result

    def pair_propose(self, country: str, foreign_name: str, candidates: list[str]) -> bool:
        """Propozycja pary; istniejący wiersz (też zatwierdzony) zostaje nietknięty. True = nowy wiersz."""
        with self._db:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO country_pairs (country, foreign_name, status, candidates)"
                " VALUES (?, ?, 'proposed', ?)",
                (country, foreign_name, json.dumps(candidates)),
            )
        return cur.rowcount > 0

    def pair_decide(self, country: str, foreign_name: str, status: str, pl_art_id: str | None = None) -> bool:
        """Decyzja usera; 'proposed' cofa ją (czyści produkt i datę). False, gdy pary nie ma."""
        if status == "proposed":
            pl_art_id, decided = None, None
        else:
            decided = datetime.now(UTC).isoformat(timespec="seconds")
        with self._db:
            cur = self._db.execute(
                "UPDATE country_pairs SET status = ?, pl_art_id = ?, decided_at = ?"
                " WHERE country = ? AND foreign_name = ?",
                (status, pl_art_id, decided, country, foreign_name),
            )
        return cur.rowcount > 0

    def pair_list(self, status: str) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT country, foreign_name, pl_art_id, candidates, decided_at FROM country_pairs"
            " WHERE status = ? ORDER BY country, foreign_name",
            (status,),
        )
        return [
            {
                "country": c,
                "foreign_name": n,
                "pl_art_id": a,
                "candidates": json.loads(cands),
                "decided_at": d,
            }
            for c, n, a, cands, d in rows
        ]

    def pair_lines(self) -> list[PairLine]:
        """Pozycje zagraniczne z kursem, których para (kraj, `base_name`) jest zatwierdzona; po dniu."""
        approved = {
            (c, n): a
            for c, n, a in self._db.execute(
                "SELECT country, foreign_name, pl_art_id FROM country_pairs"
                " WHERE status = 'approved' AND pl_art_id IS NOT NULL AND pl_art_id != ''"
            )
        }
        out: list[PairLine] = []
        for country, name, day, qty, price, fx_rate, weight in self._db.execute(
            "SELECT t.country, i.name, t.day, i.quantity, i.unit_price, t.fx_rate, i.is_weight"
            " FROM foreign_items i JOIN tickets t ON t.id = i.ticket_id"
            " WHERE t.fx_rate IS NOT NULL AND i.quantity > 0 AND i.unit_price > 0"
            " ORDER BY t.day, i.ticket_id, i.line"
        ):
            base = base_name(name)
            if (country, base) in approved:
                out.append(
                    PairLine(
                        country, base, approved[(country, base)], name, date.fromisoformat(day),
                        qty, price, fx_rate, bool(weight),
                    )
                )  # fmt: skip
        return out

    def pl_price_history(self, art_ids: set[str]) -> list[PlPrice]:
        return [
            PlPrice(art_id, name, day, price, qty, weight)
            for art_id, name, day, price, _paid, qty, weight in self._price_rows()
            if art_id in art_ids
        ]

    def chain_price_rows(self, art_ids: set[str]) -> list[PlPrice]:
        """Zakupy produktów ze wszystkich sieci (cena półkowa, zapłacone, sieć) do porównania (E28.4.3)."""
        return [
            PlPrice(art_id, name, day, price, qty, weight, paid, chain)
            for chain in CHAIN_LABELS
            for art_id, name, day, price, paid, qty, weight in self._price_rows(chain)
            if art_id in art_ids
        ]

    def foreign_line_counts(self) -> dict[str, int]:
        """Kraj → liczba pozycji zagranicznych z kursem (mianownik pokrycia koszyka)."""
        rows = self._db.execute(
            "SELECT t.country, COUNT(*) FROM foreign_items i JOIN tickets t ON t.id = i.ticket_id"
            " WHERE t.fx_rate IS NOT NULL GROUP BY t.country"
        )
        return {c: int(n) for c, n in rows}

    def price_changes(self, today: date | None = None) -> list[PriceChange]:
        """Zmiany ceny półkowej r/r (E7), od największej podwyżki."""
        return self.price_overview(today).changes

    def price_overview(self, today: date | None = None, chain: str | None = None) -> PriceOverview:
        """Zmiany cen r/r, inflacja koszyka (zmiany ważone wydatkami z 365 dni) i jej seria miesięczna od
        pierwszego miesiąca z rokiem historii (miesiące bez porównania pominięte), z jednego odczytu."""
        today = today or date.today()
        return self._cached(("prices", today, chain), lambda: self._price_overview(today, chain))

    def _price_overview(self, today: date, chain: str | None) -> PriceOverview:
        rows = self._price_rows(chain)
        days = [r[2] for r in rows]
        changes, total = _price_changes(rows, days, today)
        series = []
        month = _bucket_start(days[0] + timedelta(days=365), "month") if days else today + timedelta(days=1)
        while month <= today:
            following = _next_bucket(month, "month")
            basket = _basket(*_price_changes(rows, days, min(following - timedelta(days=1), today)))
            if basket.products:
                series.append((month.isoformat(), basket))
            month = following
        split = _spend_split(rows, today, {c.art_id for c in changes})
        return PriceOverview(changes, _basket(changes, total), series, split)

    def product_prices(self, art_id: str, today: date | None = None) -> ProductPrices | None:
        """Każdy zakup produktu (cena półkowa i zapłacona za jednostkę po rabatach) i jego zmiana r/r."""
        rows = [r for r in self._price_rows() if r[0] == art_id]
        if not rows:
            return None
        changes, _ = _price_changes(rows, [r[2] for r in rows], today or date.today())
        points = [
            PricePoint(day.isoformat(), price, round(paid / qty, 2))
            for _, _, day, price, paid, qty, _ in rows
        ]
        packs = [pack_size(r[1]) for r in rows]
        unit = packs[0][1] if packs[0] else None
        per_unit = None
        if unit in ("kg", "l") and not any(r[6] for r in rows) and all(p and p[1] == unit for p in packs):
            per_unit = [
                PricePoint(day.isoformat(), round(price / pack[0], 2), round(paid / qty / pack[0], 2))
                for (_, _, day, price, paid, qty, _), pack in zip(rows, packs, strict=True)
                if pack
            ]
        else:
            unit = None
        return ProductPrices(
            rows[-1][1], rows[-1][6], points, changes[0] if changes else None, unit, per_unit
        )

    def shrinkflation(self, today: date | None = None, chain: str | None = None) -> list[Shrink]:
        """Mniejsze opakowanie przy nie niższej cenie (E18), od największej podwyżki ceny jednostkowej."""
        today = today or date.today()
        return self._cached(("shrink", today, chain), lambda: _shrinkflation(self._price_rows(chain), today))

    def tickets(self, f: ReceiptFilter, limit: int) -> tuple[list[TicketSummary], int]:
        """Paragony od najnowszych (do `limit`) i liczba wszystkich pasujących do filtrów (E8)."""
        where, args = _receipt_where(f)
        rows = self._db.execute(
            f"SELECT {_TICKET_COLS} FROM tickets t WHERE 1 = 1{where}"
            " ORDER BY t.day DESC, t.purchased_at DESC, t.id DESC LIMIT ?",
            [*args, limit],
        )
        found = [_summary(r) for r in rows]
        total = self._db.execute(f"SELECT COUNT(*) FROM tickets t WHERE 1 = 1{where}", args).fetchone()[0]
        return found, int(total)

    def countries(self) -> set[str]:
        """Kody krajów paragonów spoza PL (do filtra `?kraj=`)."""
        rows = self._db.execute("SELECT DISTINCT country FROM tickets WHERE country != 'PL'")
        return {c for (c,) in rows if c}

    def ticket_months(self, f: ReceiptFilter) -> dict[str, tuple[int, float]]:
        """Liczba paragonów i zapłacona suma na miesiąc (`2026-10`), filtry jak w `tickets`, bez limitu."""
        where, args = _receipt_where(f)
        rows = self._db.execute(
            f"SELECT substr(t.day, 1, 7), COUNT(*), SUM(t.total) FROM tickets t WHERE 1 = 1{where}"
            " GROUP BY 1",
            args,
        )
        return {m: (n, round(s, 2)) for m, n, s in rows}

    def has_chains(self) -> set[str]:
        """Sieci, z których są paragony (do pigułek `?siec=`)."""
        return {c for (c,) in self._db.execute("SELECT DISTINCT chain FROM tickets") if c}

    def month_chain_totals(self, month: str) -> dict[str, tuple[int, float]]:
        """Sieć → (paragony, zapłacono) w miesiącu `2026-09`."""
        start, end = month_bounds(month)
        rows = self._db.execute(
            "SELECT t.chain, COUNT(*), SUM(t.total) FROM tickets t WHERE t.day >= ? AND t.day <= ?"
            " GROUP BY 1",
            (start.isoformat(), end.isoformat()),
        )
        return {c: (n, round(total, 2)) for c, n, total in rows}

    def month_summary(self, month: str, chain: str | None = None) -> MonthSummary | None:
        """Podsumowanie miesiąca `2026-09` (E19); None, gdy w miesiącu nie było paragonów."""
        start, end = month_bounds(month)
        f = ReceiptFilter(start=start, end=end, chain=chain)
        where, args = _receipt_where(f)
        tickets = [
            _summary(r)
            for r in self._db.execute(f"SELECT {_TICKET_COLS} FROM tickets t WHERE 1 = 1{where}", args)
        ]
        if not tickets:
            return None
        abroad = [t for t in tickets if t.country != "PL"]
        by_month = self.ticket_months(ReceiptFilter(end=end, chain=chain))
        paid = {m: total for m, (_, total) in by_month.items()}
        resolve = self._resolver()
        products = self._products(start, end, chain)
        earlier = {resolve(art, name) for art, name in self._db.execute(
            "SELECT DISTINCT i.art_id, i.name FROM items i JOIN tickets t ON t.id = i.ticket_id"
            " WHERE t.day < ?",
            (start.isoformat(),),
        )}  # fmt: skip

        def item(key: str, p: dict[str, Any], value: float) -> MonthProduct:
            return MonthProduct(key, p["name"], round(value, 3))

        by_spend = sorted(products.items(), key=lambda kp: -kp[1]["spend"])
        pieces = sorted(
            ((k, p) for k, p in products.items() if not p["weight"]),
            key=lambda kp: (-kp[1]["qty"], -kp[1]["spend"]),
        )
        saver = min(products.items(), key=lambda kp: kp[1]["discount"], default=None)
        hours = Counter(int(t.time[:2]) for t in tickets if t.time)
        accounts: dict[str, tuple[int, float]] = {}
        for t in tickets:
            n, total = accounts.get(t.account, (0, 0.0))
            accounts[t.account] = (n + 1, round(total + t.total, 2))
        stores = self.stores(f)
        return MonthSummary(
            month=month,
            totals=self.purchase_totals(start, end, chain),
            savings=round(-sum(p["discount"] for p in products.values()), 2),
            coupons=round(-sum(p["coupon"] for p in products.values()), 2),
            prev_paid=paid.get((start - timedelta(days=1)).strftime("%Y-%m")),
            year_ago_paid=paid.get(f"{start.year - 1}-{month[5:]}"),
            top_spend=[item(k, p, p["spend"]) for k, p in by_spend[:MONTH_TOP]],
            top_quantity=[item(k, p, p["qty"]) for k, p in pieces[:MONTH_TOP]],
            new_products=[item(k, p, p["spend"]) for k, p in by_spend if k not in earlier][:MONTH_TOP],
            best_saving=item(*saver, -saver[1]["discount"]) if saver and saver[1]["discount"] < 0 else None,
            biggest=max(tickets, key=lambda t: (t.total, t.day)),
            weekday=Counter(date.fromisoformat(t.day).weekday() for t in tickets).most_common(1)[0][0],
            hour=hours.most_common(1)[0][0] if hours else None,
            store=stores[0] if stores else None,
            accounts=accounts,
            all_time_paid=round(sum(paid.values()), 2),
            first_no=1 + sum(n for m, (n, _) in by_month.items() if m < month),
            rank=1 + sum(total > paid[month] for total in paid.values()),
            months=len(paid),
            abroad_total=round(sum(t.total for t in abroad), 2),
            abroad_countries=tuple(sorted({t.country for t in abroad})),
        )

    def stores(self, f: ReceiptFilter | None = None) -> list[StoreStats]:
        """Sklepy z paragonów (nazwa i adres z najnowszego), od najczęstszych; bez kodu sklepu pomijane."""
        found: dict[str, dict[str, Any]] = {}
        where, args = _receipt_where(f or ReceiptFilter())
        for row in self._db.execute(
            f"SELECT {_TICKET_COLS}, {_STORE_KEY}, NULLIF(t.store_name, ''), t.store_address, t.store_postal,"
            f" t.store_locality, t.chain FROM tickets t WHERE t.country = 'PL'{where} ORDER BY t.day",
            args,
        ):
            t = _summary(row[:_TICKET_N])
            code, name, street, postal, locality, chain = row[_TICKET_N:]
            if not code:
                continue
            s = found.setdefault(
                code,
                {
                    "name": code,
                    "address": "",
                    "paid": 0.0,
                    "savings": 0.0,
                    "accounts": Counter(),
                    "chain": chain,
                },
            )
            s["name"] = name or s["name"]
            if street:
                s["address"] = ", ".join(x for x in (street, f"{postal or ''} {locality or ''}".strip()) if x)
            s["paid"] += t.total
            s["savings"] += t.savings
            s["last_day"] = t.day
            s["accounts"][t.account] += 1
        geo = {chain: self._store_geo(chain) for chain in CHAIN_LABELS}
        return sorted(
            (
                StoreStats(
                    c, s["name"], s["address"], round(s["paid"], 2), round(s["savings"], 2),
                    s["last_day"], dict(s["accounts"]), geo.get(s["chain"] or "lidl", {}).get(c),
                    s["chain"] or "lidl",
                )
                for c, s in found.items()
            ),
            key=lambda s: (-s.tickets, s.name),
        )  # fmt: skip

    def _store_geo(self, chain: str) -> dict[str, tuple[float, float] | None]:
        rows = self._db.execute("SELECT code, lat, lon FROM store_geo WHERE chain = ?", (chain,))
        return {code: None if lat is None else (lat, lon) for code, lat, lon in rows}

    def stores_without_geo(self) -> set[str]:
        """Kody sklepów z paragonów jeszcze nie sprawdzone na liście Lidla (do pobrania w `geo.py`)."""
        rows = self._db.execute(
            f"SELECT DISTINCT {_STORE_KEY} FROM tickets t WHERE t.country = 'PL' AND t.chain = 'lidl'"
        )
        return {code for (code,) in rows if code} - self._store_geo("lidl").keys()

    def address_stores_without_geo(self, chain: str) -> dict[str, tuple[str, str, str]]:
        """Sklepy Biedronki (albo Kauflanda) jeszcze nie geokodowane: kod → (ulica, kod pocztowy,
        miejscowość) z najnowszego
        paragonu (do `geo.py`). Brak adresu (API oddaje `---`) = puste pola."""
        rows = self._db.execute(
            "SELECT t.store_code, t.store_address, t.store_postal, t.store_locality FROM tickets t"
            " WHERE t.country = 'PL' AND t.chain = ? AND COALESCE(t.store_code, '') <> ''"
            " ORDER BY t.day",
            (chain,),
        )
        known = self._store_geo(chain).keys()

        return {
            code: (_clean_addr(street), _clean_addr(postal), _clean_addr(locality))
            for code, street, postal, locality in rows
            if code not in known
        }

    def biedronka_stores(self) -> dict[str, str]:
        """Sklepy z paragonów Biedronki: kod → „ulica, miejscowość” z najnowszego paragonu (puste = brak
        adresu); lista wyboru sklepu dla cen półkowych (E29.4)."""
        rows = self._db.execute(
            "SELECT t.store_code, t.store_address, t.store_locality FROM tickets t"
            " WHERE t.country = 'PL' AND t.chain = 'biedronka' AND COALESCE(t.store_code, '') <> ''"
            " ORDER BY t.day"
        )

        stores: dict[str, str] = {}
        for code, street, city in rows:
            label = ", ".join(part for part in (_clean_addr(street), _clean_addr(city)) if part)
            if label or code not in stores:  # nowszy paragon bez adresu nie kasuje znanego
                stores[code] = label
        return stores

    def save_store_geo(
        self, rows: Iterable[tuple[str, float | None, float | None]], chain: str = "lidl"
    ) -> None:
        with self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO store_geo (chain, code, lat, lon) VALUES (?, ?, ?, ?)",
                [(chain, *row) for row in rows],
            )

    def rhythm(self, f: ReceiptFilter | None = None) -> Rhythm:
        """Paragony wg dnia tygodnia i godziny z paragonu (E9); czas jest lokalny, bez przeliczania strefy."""
        where, args = _receipt_where(f or ReceiptFilter())
        visits: Counter[tuple[int, int]] = Counter()
        spend: defaultdict[tuple[int, int], float] = defaultdict(float)
        tickets = 0
        for row in self._db.execute(
            f"SELECT {_TICKET_COLS} FROM tickets t WHERE t.country = 'PL'{where}", args
        ):
            t = _summary(row)
            tickets += 1
            if t.time:
                key = (date.fromisoformat(t.day).weekday(), int(t.time[:2]))
                visits[key] += 1
                spend[key] += t.total
        return Rhythm(dict(visits), {k: round(v, 2) for k, v in spend.items()}, tickets)

    def savings_breakdown(self, f: ReceiptFilter | None = None) -> Savings:
        """Kupony i promocje (zł, dodatnie) z pozycji paragonów w zakresie `f` (E27): produkty z kuponami,
        rodzaje promocji, trend miesięczny. Kupony ogólne (różnica nagłówka i pozycji) osobno, poza sumami."""
        f = f or ReceiptFilter()
        return self._cached(("savings", f), lambda: self._savings_breakdown(f))

    def _savings_breakdown(self, f: ReceiptFilter) -> Savings:
        where, args = _receipt_where(f)
        ticket_rows = self._db.execute(
            "SELECT t.id, t.day, t.total, t.savings, t.detail_fetched FROM tickets t"
            f" WHERE t.country = 'PL'{where}",
            args,
        ).fetchall()
        items = self._db.execute(
            "SELECT t.id, t.day, i.art_id, i.name, i.discount, i.coupon, i.promo FROM items i"
            f" JOIN tickets t ON t.id = i.ticket_id WHERE 1 = 1{where} ORDER BY t.day, t.id, i.line",
            args,
        ).fetchall()
        coupons: defaultdict[str, list[dict[str, str]]] = defaultdict(list)
        for tid, title, coupon_title, description, discount in self._db.execute(
            "SELECT c.ticket_id, c.title, c.coupon_title, c.description, c.discount FROM ticket_coupons c"
            f" JOIN tickets t ON t.id = c.ticket_id WHERE 1 = 1{where} ORDER BY c.ticket_id, c.line",
            args,
        ):
            coupons[tid].append(
                {
                    "title": title,
                    "coupon_title": coupon_title,
                    "description": description,
                    "discount": discount,
                }
            )
        resolve = self._resolver()
        months: dict[str, list[float]] = {}  # miesiąc → [kupony, promocje]
        products: dict[str, list[Any]] = {}  # kod → [nazwa, kwota, paragony, ostatni dzień, tytuł, rabat]
        groups: defaultdict[str, defaultdict[str, float]] = defaultdict(lambda: defaultdict(float))
        item_discount: defaultdict[str, float] = defaultdict(float)
        coupons_sum = promos_sum = 0.0
        for tid, day, art_id, name, discount, coupon, promo in items:
            coupon_amt = -coupon
            promo_amt = round(-discount - coupon_amt, 2)  # `discount` zawiera kupony (jak w SavingsKpi)
            coupons_sum += coupon_amt
            promos_sum += promo_amt
            item_discount[tid] -= discount
            month = months.setdefault(day[:7], [0.0, 0.0])
            month[0] += coupon_amt
            month[1] += promo_amt
            if coupon:
                row = products.setdefault(resolve(art_id, name), [name, 0.0, set(), "", None, None])
                row[0], row[1] = name, row[1] + coupon_amt
                row[2].add(tid)
                row[3] = max(row[3], day)
                matched = match_title(name, coupons.get(tid, []))
                if matched:
                    row[4], row[5] = matched["title"], matched["discount"]
            if promo_amt:
                labels = [p for p in split_promo(promo) if not is_coupon_label(p)]
                group, label = promo_group(labels)
                groups[group][label] += promo_amt
        general = 0.0
        spend = 0.0
        for tid, day, total, savings, fetched in ticket_rows:
            spend += total
            months.setdefault(day[:7], [0.0, 0.0])
            if fetched:  # paragon bez szczegółów nie ma pozycji, więc jego nagłówek nie jest rozbity
                general += max(0.0, savings - item_discount.get(tid, 0.0))
        coupon_rows = [
            CouponRow(key, row[0], round(row[1], 2), len(row[2]), row[3], row[4], row[5])
            for key, row in products.items()
        ]
        coupon_rows.sort(key=lambda r: -r.amount)
        promo_groups = [
            PromoGroup(
                name,
                round(sum(labels.values()), 2),
                [
                    (label, round(amount, 2))
                    for label, amount in sorted(labels.items(), key=lambda kv: -kv[1])
                ],
            )
            for name, labels in groups.items()
        ]
        promo_groups.sort(key=lambda g: -g.amount)
        return Savings(
            coupons_total=round(coupons_sum, 2),
            promos_total=round(promos_sum, 2),
            spend_total=round(spend, 2),
            months=[SavingsMonth(m, round(c, 2), round(p, 2)) for m, (c, p) in sorted(months.items())],
            coupon_rows=coupon_rows,
            general_coupons_amount=round(general, 2),
            repeat_products=sum(1 for r in coupon_rows if r.uses >= 2),
            groups=promo_groups,
        )

    def ticket(self, ticket_id: str) -> TicketDetail | None:
        """Paragon z pozycjami (kod produktu po moście nazw) i użytymi kuponami."""
        row = self._db.execute(
            f"SELECT {_TICKET_COLS}, t.payment, t.deposit_charged, t.deposit_refunded FROM tickets t"
            " WHERE t.id = ?",
            (ticket_id,),
        ).fetchone()
        if row is None:
            return None
        summary = _summary(row[:_TICKET_N])
        foreign = (
            summary.country != "PL"
        )  # pozycje zagraniczne: osobna tabela, waluta paragonu, bez mostu nazw
        resolve = (lambda art, _name: art) if foreign else self._resolver()
        lines = [
            ReceiptLine(resolve(art, name), name, qty, price, total, disc, coupon, bool(weight), promo)
            for art, name, qty, price, total, disc, coupon, weight, promo in self._db.execute(
                "SELECT art_id, name, quantity, unit_price, total, discount, coupon, is_weight, promo"
                f" FROM {'foreign_items' if foreign else 'items'} WHERE ticket_id = ? ORDER BY line",
                (ticket_id,),
            )
        ]
        payment, charged, refunded = row[_TICKET_N:]
        return TicketDetail(summary, payment, charged, refunded, lines, self.coupons(ticket_id))

    def product_purchases(self, art_id: str) -> list[Purchase]:
        """Każdy zakup produktu (po moście nazw) od najnowszych, z paragonem."""
        resolve = self._resolver()
        # most zmienia tylko stare kody `n:`, więc najpierw ich (kod, nazwa) wskazujące na produkt, potem
        # pozycje po indeksie `items_art`
        names: dict[str, set[str] | None] = {} if art_id.startswith("n:") else {art_id: None}  # None = każda
        for art, name in self._db.execute("SELECT DISTINCT art_id, name FROM items WHERE art_id LIKE 'n:%'"):
            if resolve(art, name) == art_id:
                known = names.setdefault(art, set())
                if known is not None:
                    known.add(name)
        if not names:
            return []
        rows = self._db.execute(
            f"SELECT {_TICKET_COLS}, i.art_id, i.name, i.quantity, i.unit_price, i.total, i.discount,"
            " i.coupon, i.is_weight, i.promo FROM items i JOIN tickets t ON t.id = i.ticket_id"
            f" WHERE i.art_id IN ({','.join('?' * len(names))})"
            " ORDER BY t.day DESC, t.purchased_at DESC, t.id DESC, i.line",
            list(names),
        )
        out = []
        for r in rows:
            art, name, qty, price, total, disc, coupon, weight, promo = r[_TICKET_N:]
            allowed = names[art]
            if allowed is None or name in allowed:  # stary kod bywa pod kilkoma nazwami, nie każda się łączy
                line = ReceiptLine(art_id, name, qty, price, total, disc, coupon, bool(weight), promo)
                out.append(Purchase(_summary(r[:_TICKET_N]), line))
        return out
