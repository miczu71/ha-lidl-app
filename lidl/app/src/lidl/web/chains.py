"""Widok zakładki „Sieci” (E28.4.2, E34.2): pary „produkt Biedronki/Kauflanda → produkt Lidla”
i porównanie cen, jeden wiersz na produkt Lidla."""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from lidl.history import CATEGORIES, CatalogItem, ChainPair, History, PlPrice, ShelfPrice
from lidl.packsize import pack_size
from lidl.text import (
    CHAIN_LABELS,
    CHAIN_OF,
    CHAIN_WHERE,
    OTHER_CHAINS,
    chain_of_code,
    fmt_day_month,
    fmt_pln,
    matches,
)
from lidl.web.receipts import chain_where

CATALOG_LIMIT = 100000
UNPAIRED_LIMIT = 50  # produkty bez propozycji AI (ręczne parowanie) pokazywane naraz
SOURCE_LABELS = {"ean": "EAN", "ai": "AI", "manual": "ręcznie"}
NOT_BOUGHT = "brak zakupów w ciągu 12 miesięcy w jednej z sieci"
NOT_COMPARABLE = "nieporównywalne (waga albo opakowanie)"
RECENT_DAYS = 90  # okno mediany ceny
WIDE_DAYS = 365  # okno zapasowe mediany, oszczędności i pokrycia (12 miesięcy)


def lidl_catalog(history: History) -> dict[str, CatalogItem]:
    return {c.art_id: c for c in history.chain_catalog("lidl", limit=CATALOG_LIMIT)}


def _others(history: History) -> dict[str, CatalogItem]:
    """Katalog produktów spoza Lidla (Biedronka i Kaufland)."""
    return {c.art_id: c for c in history.other_catalog()}


def _tag(art_id: str) -> dict[str, str]:
    chain = chain_of_code(art_id)
    return {"chain": chain, "chain_label": CHAIN_LABELS[chain]}


def chains_of(chains: set[str]) -> str:
    """„Biedronki i Kauflanda” dla sieci spoza Lidla obecnych w bazie."""
    return " i ".join(CHAIN_OF[c] for c in OTHER_CHAINS if c in chains)


def _price(item: CatalogItem) -> str:
    return fmt_pln(item.last_price, 2)


def proposal_cards(history: History, pairs: list[ChainPair] | None = None) -> list[dict[str, Any]]:
    """Produkty Biedronki i Kauflanda do decyzji; kandydaci spoza katalogu Lidla są pomijani."""
    lidl, others = lidl_catalog(history), _others(history)
    entries = [
        (p.b_art_id, p.b_name, p.candidates)
        for p in (history.chain_pair_list() if pairs is None else pairs)
        if p.status == "proposed"
    ]
    # produkty bez żadnego wiersza (np. bez klucza AI): do ręcznego sparowania przez wyszukiwarkę
    entries += [(a, n, []) for a, n in history.chain_pending()[:UNPAIRED_LIMIT]]
    return [
        {
            "b_art_id": b_id,
            "name": name,
            **_tag(b_id),
            "price": _price(others[b_id]) if b_id in others else "",
            "candidates": [
                {"art_id": a, "name": lidl[a].name, "price": _price(lidl[a])} for a in cands if a in lidl
            ],
        }
        for b_id, name, cands in entries
    ]


def decided_rows(history: History, status: str, pairs: list[ChainPair] | None = None) -> list[dict[str, Any]]:
    """Zatwierdzone (z nazwą produktu Lidla i źródłem pary) albo odrzucone pary."""
    return [
        {
            "b_art_id": p.b_art_id,
            "name": p.b_name,
            **_tag(p.b_art_id),
            "lidl_name": p.lidl_name or p.lidl_art_id or "",
            "source": SOURCE_LABELS.get(p.source or "", ""),
            "is_ean": p.source == "ean",
        }
        for p in (history.chain_pair_list() if pairs is None else pairs)
        if p.status == status
    ]


def search(history: History, q: str, limit: int = 8) -> list[dict[str, str]]:
    """Wyszukiwarka po katalogu Lidla (bez względu na wielkość liter i ogonki)."""
    q = q.strip()
    if not q:
        return []
    found = [c for c in lidl_catalog(history).values() if matches(c.name, q)]
    return [{"art_id": c.art_id, "name": c.name, "price": _price(c)} for c in found[:limit]]


def has_lidl_item(history: History, art_id: str) -> bool:
    return art_id in lidl_catalog(history)


def is_known_product(history: History, b_art_id: str) -> bool:
    """Tylko produkty z paragonów Biedronki i Kauflanda (bez śmieciowych wierszy w `chain_pairs`)."""
    return b_art_id in _others(history)


@dataclass(frozen=True)
class ChainStat:
    last: float  # cena półkowa za jednostkę z ostatniego zakupu
    median: float  # mediana cen za jednostkę (90 d, a gdy pusto 365 d)
    wide: bool  # mediana z okna 365 d


@dataclass(frozen=True)
class CompareRow:
    """Jeden produkt Lidla; `products` = porównane produkty innych sieci (kod, nazwa) wg kodu."""

    lidl_art_id: str
    lidl_name: str
    products: list[tuple[str, str]]
    unit: str  # „kg” | „l” | „szt”
    lidl: ChainStat
    biedronka: ChainStat | None
    kaufland: ChainStat | None
    diff_pct: float  # najdroższa / najtańsza − 1, w procentach
    cheaper: str  # sieć z najniższą medianą | „” (remis)
    cheaper_label: str  # nazwa sieci, „Tak samo” albo remisujące („Lidl i Biedronka”)
    wide: bool
    category: str


@dataclass(frozen=True)
class NoPrice:
    b_art_id: str
    b_name: str
    lidl_name: str
    reason: str


@dataclass(frozen=True)
class ChainComparison:
    rows: list[CompareRow]
    no_price: list[NoPrice]
    savings: dict[str, float]  # sieć zakupu → ile taniej po najniższej medianie pozostałych (12 mies.)
    savings_total: float
    covered_products: int
    total_products: int
    covered_spend: float
    total_spend: float


@dataclass(frozen=True)
class _Unit:
    price: float  # cena półkowa za jednostkę
    paid: float  # zapłacone za jednostkę (po rabatach)
    qty: float  # ilość w jednostkach


def _mode(last_l: PlPrice, last_b: PlPrice) -> tuple[str, str] | None:
    """(rodzaj, jednostka): ważone → kg; gramatura w tej samej jednostce kg/l → kg/l;
    inaczej szt (tylko gdy gramatury obu nazw się zgadzają albo żadna jej nie ma).

    None = nieporównywalne (ważone vs sztuki — zł/kg ≠ zł/szt; różne albo jednostronne gramatury).
    """
    if last_l.is_weight != last_b.is_weight:
        return None
    if last_l.is_weight:
        return "weight", "kg"
    pl, pb = pack_size(last_l.name), pack_size(last_b.name)
    if pl and pb and pl[1] == pb[1] and pl[1] in ("kg", "l"):
        return "pack", pl[1]
    if pl != pb:  # różne/jednostronne gramatury → cena za sztukę byłaby fałszywą oszczędnością
        return None
    return "piece", "szt"


def _unit(row: PlPrice, mode: tuple[str, str]) -> _Unit | None:
    kind, unit = mode
    if kind == "weight":
        return _Unit(row.price, row.paid / row.qty, row.qty) if row.is_weight else None
    if kind == "pack":
        pack = pack_size(row.name)
        if pack is None or pack[1] != unit:
            return None
        return _Unit(row.price / pack[0], row.paid / row.qty / pack[0], row.qty * pack[0])
    return _Unit(row.price, row.paid / row.qty, row.qty)


def _stat(series: list[tuple[date, _Unit]], today: date) -> ChainStat | None:
    if not series:
        return None
    recent = [u.price for d, u in series if d >= today - timedelta(days=RECENT_DAYS)]
    wide = not recent
    prices = recent or [u.price for _d, u in series]
    return ChainStat(series[-1][1].price, round(statistics.median(prices), 4), wide)


def compare(
    pairs: list[ChainPair],
    rows: list[PlPrice],
    categories: dict[str, str],
    today: date,
    category: str | None = None,
) -> ChainComparison:
    """Porównanie cen Lidla z Biedronką i Kauflandem dla zatwierdzonych par (czysta funkcja, bez I/O).

    `categories`: kod produktu spoza Lidla → kategoria pary (tylko ustalona); wiersz bierze pierwszą
    wg kodu produktu. Pokrycie liczone bez filtra kategorii.
    """
    start = today - timedelta(days=WIDE_DAYS)
    by_art: dict[str, list[PlPrice]] = {}
    for r in sorted(rows, key=lambda r: r.day):
        if start <= r.day <= today:
            by_art.setdefault(r.art_id, []).append(r)
    approved = [p for p in pairs if p.status == "approved" and p.lidl_art_id]
    groups: dict[str, list[ChainPair]] = {}
    for p in sorted(approved, key=lambda p: p.b_art_id):
        groups.setdefault(p.lidl_art_id or "", []).append(p)
    out: list[CompareRow] = []
    no_price: list[NoPrice] = []
    savings: dict[str, float] = {}
    for lidl_id, group in groups.items():
        cat = next((categories[p.b_art_id] for p in group if p.b_art_id in categories), "food")
        if category is not None and cat != category:
            continue
        lidl_name = group[0].lidl_name or lidl_id
        lrows = by_art.get(lidl_id, [])
        products: list[tuple[str, str]] = []
        series: dict[str, list[tuple[date, _Unit]]] = {}
        unit = ""
        for p in group:
            brows = by_art.get(p.b_art_id, [])
            mode = _mode(lrows[-1], brows[-1]) if lrows and brows else None
            units = [(r.day, u) for r in brows if mode and (u := _unit(r, mode))]
            if mode is None or not units:
                reason = NOT_COMPARABLE if lrows and brows else NOT_BOUGHT
                no_price.append(NoPrice(p.b_art_id, p.b_name, lidl_name, reason))
                continue
            # tryb wynika z ostatniego zakupu w Lidlu, więc jest wspólny dla porównywalnych produktów
            unit = mode[1]
            if "lidl" not in series:
                series["lidl"] = [(r.day, u) for r in lrows if (u := _unit(r, mode))]
            series.setdefault(chain_of_code(p.b_art_id), []).extend(units)
            products.append((p.b_art_id, p.b_name))
        stats: dict[str, ChainStat] = {}
        for chain in CHAIN_LABELS:
            series.get(chain, []).sort(key=lambda s: s[0])
            if stat := _stat(series.get(chain, []), today):
                stats[chain] = stat
        if "lidl" not in stats or len(stats) < 2:
            continue
        lo = min(s.median for s in stats.values())
        hi = max(s.median for s in stats.values())
        winners = [c for c, s in stats.items() if s.median == lo]
        cheaper = winners[0] if len(winners) == 1 else ""
        label = " i ".join(CHAIN_LABELS[c] for c in winners) if len(winners) < len(stats) else "Tak samo"
        out.append(
            CompareRow(
                lidl_id,
                lidl_name,
                products,
                unit,
                stats["lidl"],
                stats.get("biedronka"),
                stats.get("kaufland"),
                (hi / lo - 1) * 100 if lo > 0 else 0.0,
                cheaper,
                label,
                any(s.wide for s in stats.values()),
                cat,
            )
        )
        for chain in stats:
            best_other = min(s.median for c, s in stats.items() if c != chain)
            savings.setdefault(chain, 0.0)
            for _d, u in series[chain]:
                if best_other < u.paid:
                    savings[chain] += u.qty * (u.paid - best_other)
    out.sort(key=lambda r: (r.lidl_name.lower(), r.lidl_art_id))
    no_price.sort(key=lambda n: (n.b_name.lower(), n.b_art_id))
    # pokrycie: wszystkie zakupy z 12 miesięcy, niezależnie od filtra kategorii
    paired_other = {p.b_art_id for p in approved}
    paired = paired_other | {p.lidl_art_id for p in approved if p.lidl_art_id}
    other_products = {r.art_id for r in rows if r.chain in OTHER_CHAINS and start <= r.day <= today}
    in_window = [r for r in rows if start <= r.day <= today]
    return ChainComparison(
        out,
        no_price,
        savings,
        sum(savings.values()),
        len(other_products & paired_other),
        len(other_products),
        sum(r.paid for r in in_window if r.art_id in paired),
        sum(r.paid for r in in_window),
    )


def category_filter(value: str | None) -> str | None:
    """`?kat=`: nieznana wartość = brak filtra."""
    return value if value in CATEGORIES else None


def _pct(v: float) -> str:
    return f"{round(v, 1):+.1f}".replace(".", ",").replace("-", "\u2212") + "%"


def _shelf_by_ean(history: History) -> dict[str, ShelfPrice]:
    """Ceny i stan półki wybranego sklepu Biedronki (E29.4, E30.3); bez sklepu w ustawieniach albo bez
    odczytów → pusto, a kolumna „Dziś na półce” się nie pokazuje."""
    store = history.get_setting("biedronka_store")
    if not store:
        return {}
    rows = history.shelf_list(store)
    return {row.ean: row for row in rows if row.price is not None or row.stock is not None}


def _shelf_cell(row: ShelfPrice | None) -> dict[str, Any] | None:
    """Komórka kolumny; `None` → „—” (nie odczytano albo produkt ważony bez EAN-u w kluczu odczytu).
    Stan `stock` ('yes'|'low'|'no') bez ceny też daje komórkę (sam znacznik + odczyt)."""
    if row is None or (row.price is None and row.stock is None):
        return None
    return {
        "price": fmt_pln(row.price, 2) if row.price is not None else None,
        "promo": row.is_promotion,
        "stock": row.stock,
        "read": fmt_day_month(datetime.fromisoformat(row.fetched_at).date()),
    }


def comparison_view(
    history: History, category: str | None, today: date, all_pairs: list[ChainPair] | None = None
) -> dict[str, Any]:
    """Dane sekcji „Porównanie” (I/O + formatowanie); liczy `compare`."""
    pairs = [
        p
        for p in (history.chain_pair_list() if all_pairs is None else all_pairs)
        if p.status == "approved" and p.lidl_art_id
    ]
    # pokrycie wymaga wszystkich zakupów 12 miesięcy wszystkich sieci, nie tylko par
    ids = {c.art_id for chain in CHAIN_LABELS for c in history.chain_catalog(chain, limit=CATALOG_LIMIT)}
    ids |= {p.b_art_id for p in pairs} | {p.lidl_art_id for p in pairs if p.lidl_art_id}
    rows = history.chain_price_rows(ids)
    categories: dict[str, str] = {}
    for p in pairs:
        cat, source = history.category_of(p.lidl_art_id or "")
        if source is None:
            cat, source = history.category_of(p.b_art_id)
        if source is not None:
            categories[p.b_art_id] = cat
    c = compare(pairs, rows, categories, today, category)
    shelf = _shelf_by_ean(history)
    pct_spend = c.covered_spend / c.total_spend * 100 if c.total_spend else 0.0
    # kolumny tylko dla sieci obecnych w wierszach; bez wierszy podsumowanie pokazuje sieci z bazy
    columns = [x for x in OTHER_CHAINS if any(getattr(r, x) for r in c.rows)]
    present = columns
    if not present:
        owned = history.has_chains()
        present = [x for x in OTHER_CHAINS if x in owned]
    out_rows: list[dict[str, Any]] = []
    for r in c.rows:
        cells = []
        for chain in columns:
            stat: ChainStat | None = getattr(r, chain)
            cells.append({"last": fmt_pln(stat.last, 2), "median": fmt_pln(stat.median, 2)} if stat else None)
        # cena z półki tylko dla produktów Biedronki: pierwszy wg kodu, który ma odczyt
        own = [(code, name) for code, name in r.products if chain_of_code(code) == "biedronka"]
        cells_shelf = (
            {**cell, "name": name if len(own) > 1 else ""}
            for code, name in own
            if (cell := _shelf_cell(shelf.get(code.partition(":")[2] or code)))
        )
        out_rows.append(
            {
                "lidl_name": r.lidl_name,
                "products": [{"name": name, **_tag(code)} for code, name in r.products],
                "unit": r.unit,
                "lidl_last": fmt_pln(r.lidl.last, 2),
                "lidl_median": fmt_pln(r.lidl.median, 2),
                "cells": cells,
                "diff": _pct(r.diff_pct),
                "cheaper": r.cheaper,
                "cheaper_label": r.cheaper_label,
                "wide": r.wide,
                "shelf": next(cells_shelf, None),
            }
        )
    return {
        "rows": out_rows,
        "columns": [{"chain": x, "label": CHAIN_LABELS[x]} for x in columns],
        "caption": chain_where(None, {"lidl", *present}),
        "savings_by_chain": [
            {"where": CHAIN_WHERE[x], "amount": fmt_pln(c.savings.get(x, 0.0), 2)} for x in ("lidl", *present)
        ],
        "many_others": len(present) > 1,
        "no_price": [
            {"name": n.b_name, "lidl_name": n.lidl_name, "reason": n.reason, **_tag(n.b_art_id)}
            for n in c.no_price
        ],
        "savings_total": fmt_pln(c.savings_total, 2),
        "covered_products": c.covered_products,
        "total_products": c.total_products,
        "spend_pct": f"{pct_spend:.0f}".replace(".", ",") + "%",
        "category": category or "",
        "has_pairs": bool(pairs),
        "has_shelf": bool(shelf) and "biedronka" in columns,
    }
