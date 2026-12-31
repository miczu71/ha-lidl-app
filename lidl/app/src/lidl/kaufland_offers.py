"""Oferta tygodnia Kauflanda → `Promotion` na nasze produkty (E34.4; rozpoznanie w docs/PLAN_E34_4.md).

Strona `aktualny-tydzien` (publiczna) ma w HTML-u JSON z tablicami `"offers":[…]`. Ta sama oferta bywa w kilku
kategoriach, więc powtórki odsiewamy. Czysta funkcja, bez sieci. Import `Promotion` jest lokalny, żeby uniknąć
cyklu z `promotions.py`, który importuje tę funkcję.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping
from datetime import date
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .promotions import Promotion

log = logging.getLogger(__name__)

_OPEN = '"offers":['


def _tables(html: str) -> list[list[Any]]:
    """Wszystkie tablice `"offers":[…]` ze strony; zepsuta tablica jest pomijana."""
    decoder = json.JSONDecoder()
    tables: list[list[Any]] = []
    pos = 0
    while (at := html.find(_OPEN, pos)) != -1:
        start = at + len(_OPEN) - 1  # indeks nawiasu `[`
        try:
            value, pos = decoder.raw_decode(html, start)
        except ValueError:
            log.warning("Kaufland: zepsuta tablica ofert pominięta")
            pos = start + 1
            continue
        if isinstance(value, list):
            tables.append(value)
    return tables


def _discount(offer: dict[str, Any]) -> str | None:
    """Cena z kartą ma pierwszeństwo; sam procent rabatu daje „-16%”; bez obu to nie promocja."""
    loyalty = str(offer.get("loyaltyFormattedPrice") or "").strip()
    if loyalty:
        return f"z kartą {loyalty.removesuffix('zł').strip()} zł"
    value = offer.get("discount")
    if value is None or isinstance(value, bool):
        return None
    try:
        percent = float(str(value))
    except ValueError:
        return None
    return f"-{percent:g}%" if percent > 0 else None


def _title(offer: dict[str, Any]) -> str:
    return " ".join(str(x) for x in (offer.get("title"), offer.get("subtitle")) if x).strip()


def parse_offers(html: str, item_keys: Mapping[str, Iterable[str]]) -> list[Promotion]:
    """Oferty z `klNr` pasującym do `itemno` z paragonów (kody `k:`); pozostałe pomija.

    Strona bez żadnej tablicy z polem `klNr` to `ValueError`, żeby zmiana strony trafiła do logu.
    """
    from .promotions import Promotion

    index: dict[str, list[str]] = {}
    for number, codes in item_keys.items():
        key = str(number).lstrip("0")
        if key:
            index.setdefault(key, []).extend(codes)
    offers = [o for table in _tables(html) for o in table if isinstance(o, dict) and "klNr" in o]
    if not offers:
        raise ValueError("kaufland: brak tablicy ofert z klNr")
    out: list[Promotion] = []
    seen: set[tuple[str, str]] = set()
    for offer in offers:
        try:
            codes = index.get(str(offer["klNr"]).lstrip("0"), [])
            discount = _discount(offer)
            if not codes or discount is None:
                continue
            title = _title(offer)
            start = date.fromisoformat(str(offer["dateFrom"])[:10])
            end = date.fromisoformat(str(offer["dateTo"])[:10])
        except (KeyError, TypeError, ValueError):
            log.warning("Kaufland: oferta z nieczytelnym polem pominięta")
            continue
        for code in sorted(set(codes)):
            marker = (str(offer.get("offerId")), code)
            if marker in seen:
                continue
            seen.add(marker)
            out.append(Promotion(code, title, discount, start, end))
    return out
