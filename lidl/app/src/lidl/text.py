"""Polskie teksty wspólne dla panelu i powiadomień: odmiana liczebników, krótkie daty."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta

GENITIVE_MONTHS = [
    "stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca",
    "lipca", "sierpnia", "września", "października", "listopada", "grudnia",
]  # fmt: skip
SHORT_MONTHS = ["sty", "lut", "mar", "kwi", "maj", "cze", "lip", "sie", "wrz", "paź", "lis", "gru"]
_IN_MONTH = [
    "w styczniu", "w lutym", "w marcu", "w kwietniu", "w maju", "w czerwcu",
    "w lipcu", "w sierpniu", "we wrześniu", "w październiku", "w listopadzie", "w grudniu",
]  # fmt: skip


# sieci w kolejności wyświetlania: nazwa i miejscownik („zostawiliśmy w Biedronce”)
CHAIN_LABELS = {"lidl": "Lidl", "biedronka": "Biedronka", "kaufland": "Kaufland"}
CHAIN_WHERE = {"lidl": "w Lidlu", "biedronka": "w Biedronce", "kaufland": "w Kauflandzie"}
OTHER_CHAINS = ("biedronka", "kaufland")  # sieci porównywane z Lidlem
CHAIN_OF = {"biedronka": "Biedronki", "kaufland": "Kauflanda"}  # dopełniacz: „produkty Biedronki”
EAN_RE = re.compile(r"\d{8,14}")
_PREFIX_CHAIN = {"b:": "biedronka", "k:": "kaufland"}  # reszta: Lidl


def chain_of_code(art_id: str) -> str:
    """Sieć produktu po przedrostku kodu."""
    return _PREFIX_CHAIN.get(art_id[:2], "lidl")


def ean_of(art_id: str) -> str | None:
    """EAN z kodu `b:<EAN>` / `k:<EAN>` / `n:<EAN>`; nazwy zastępcze (`b:<nazwa>`) nie są EAN-em."""
    code = art_id[2:] if art_id[:2] in ("b:", "k:", "n:") else ""
    return code if EAN_RE.fullmatch(code) else None


def can_compare(chains: set[str]) -> bool:
    """Strona „Sieci” porównuje inne sieci z Lidlem: potrzebny Lidl i Biedronka albo Kaufland."""
    return "lidl" in chains and bool(chains & set(OTHER_CHAINS))


def chain_label(chain: str) -> str:
    return CHAIN_LABELS.get(chain, chain.capitalize())


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold().replace("ł", "l"))
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def matches(name: str, query: str) -> bool:
    """Wyszukiwanie jak w Budżecie: każde słowo frazy występuje w nazwie (dowolna kolejność), bez względu
    na wielkość liter i polskie znaki."""
    folded = _fold(name)
    return all(word in folded for word in _fold(query).split())


def plural(n: int, one: str, few: str, many: str) -> str:
    if n == 1:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def count_text(n: int, one: str, few: str, many: str) -> str:
    return f"{n} {plural(n, one, few, many)}"


def month_bounds(month: str) -> tuple[date, date]:
    """Pierwszy i ostatni dzień miesiąca `2026-09`."""
    start = date.fromisoformat(f"{month}-01")
    return start, (start + timedelta(days=31)).replace(day=1) - timedelta(days=1)


def _pl_number(value: float, decimals: int) -> str:
    return f"{value:,.{decimals}f}".replace(",", "\u00a0").replace(".", ",")


def fmt_pln(value: float, decimals: int = 0) -> str:
    """„1 234,56 zł” (twarda spacja tysięcy, przecinek dziesiętny)."""
    return _pl_number(value, decimals) + " zł"


def fmt_money(amount: float, currency: str) -> str:
    """„175,40 CZK” (twarda spacja tysięcy, przecinek, dwa miejsca, kod waluty po twardej spacji)."""
    return f"{_pl_number(amount, 2)}\u00a0{currency}"


def fmt_pct(value: float, decimals: int = 1) -> str:
    """„+4,2%”, „−3,0%” (minus typograficzny), „0,0%”."""
    sign = "+" if value > 0 else "−" if value < 0 else ""
    return f"{sign}{abs(value):.{decimals}f}%".replace(".", ",")


def fmt_in_month(d: date, year: bool = False) -> str:
    """„we wrześniu”, z rokiem: „we wrześniu 2025”."""
    return f"{_IN_MONTH[d.month - 1]} {d.year}" if year else _IN_MONTH[d.month - 1]


def fmt_day_month(d: date) -> str:
    return f"{d.day} {SHORT_MONTHS[d.month - 1]}"


def fmt_until(d: date, today: date) -> str:
    """Termin względem dziś: „dziś”, „jutra” albo „8 paź” (po „do …”)."""
    return "dziś" if d == today else "jutra" if d == today + timedelta(days=1) else fmt_day_month(d)


def fmt_date(d: date) -> str:
    return f"{fmt_day_month(d)} {d.year}"


def fmt_recent(d: date) -> str:
    """„13 gru” w bieżącym roku, „13 gru 2024” w innym."""
    return fmt_day_month(d) if d.year == date.today().year else fmt_date(d)


def fmt_time_day_month(dt: datetime) -> str:
    return f"{dt:%H:%M}, {fmt_day_month(dt.date())}"
