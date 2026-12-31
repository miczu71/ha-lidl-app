"""Kupony Kauflanda → payload w kształcie `parse_coupons` (E34.3; rozpoznanie w docs/PLAN_E34_3.md).

Czyste funkcje. Kupon z `loyaltyPoints > 0` wydaje punkty użytkownika: nie pokazujemy go i nie aktywujemy.
Bez czytelnej liczby punktów też nie — nie wiadomo, czy jest darmowy.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from .client.exceptions import LidlPlusError
from .text import fmt_pln

log = logging.getLogger(__name__)

ACTIVE = (1, 2)
USED = 3  # zablokowany albo wykorzystany
_UNSAFE_ID = re.compile(r"[/\\?#\"'\s]|\.\.")
_ITEMNO = re.compile(r"(?<!\d)\d{8}(?!\d)")


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _when(value: Any) -> datetime | None:
    """Data API: ISO bez strefy, czas UTC."""
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def raw_coupons(data: Any) -> list[dict[str, Any]]:
    """`storeCoupons.coupons`; inny kształt to błąd, żeby zmiana API nie zarchiwizowała całej listy."""
    store = data.get("storeCoupons") if isinstance(data, dict) else None
    coupons = store.get("coupons") if isinstance(store, dict) else None
    if not isinstance(coupons, list):
        raise LidlPlusError("bad_shape")
    return [c for c in coupons if isinstance(c, dict)]


def is_free(coupon: dict[str, Any]) -> bool:
    points = coupon.get("loyaltyPoints")
    return _number(points) and points == 0


def is_active(coupon: dict[str, Any]) -> bool:
    return coupon.get("status") in ACTIVE


def _discount(coupon: dict[str, Any]) -> str:
    kind, value = coupon.get("facevalueType"), coupon.get("facevalue")
    if kind == "CURRENCY" and _number(value) and value:
        return "-" + fmt_pln(value / 100, 0 if value % 100 == 0 else 2)
    if kind == "PERCENT" and _number(value) and value:
        return f"-{value:g}%"
    buy, free = coupon.get("bbyCountToBuy"), coupon.get("bbyCountForFree")
    if isinstance(free, int) and isinstance(buy, int) and 0 < free < buy:
        return f"{buy - free}+{free} gratis"
    price = coupon.get("bbyFixedPrice")
    if _number(price) and price:
        return fmt_pln(price / 100, 2)
    return ""


def _article_ids(coupon: dict[str, Any], item_keys: Mapping[str, Iterable[str]]) -> list[str]:
    """Numer artykułu z nazwy pliku zdjęcia = `itemno` z paragonu."""
    name = urlparse(str(coupon.get("productImage") or "")).path.rsplit("/", 1)[-1]
    return sorted({code for number in _ITEMNO.findall(name) for code in item_keys.get(number, ())})


def to_payload(data: Any, item_keys: Mapping[str, Iterable[str]], now: datetime) -> dict[str, Any]:
    entries = raw_coupons(data)
    promotions = []
    readable = 0
    for c in entries:
        start, end = _when(c.get("startDate")), _when(c.get("endDate"))
        if not c.get("gcn") or start is None or end is None or not _number(c.get("loyaltyPoints")):
            continue
        readable += 1
        active = is_active(c)
        if not is_free(c) or c.get("status") == USED:
            continue
        if not active and c.get("buttonActive") is not True and start <= now:
            continue
        gcn = str(c["gcn"])
        if _UNSAFE_ID.search(gcn):  # trafia do ścieżki formularza i selektora w panelu
            log.warning("Kupon Kauflanda z nietypowym identyfikatorem: pominięty")
            continue
        promotions.append(
            {
                "id": gcn,
                "promotionId": gcn,
                "title": str(c.get("name") or ""),
                "discount": {"title": _discount(c)},
                "validity": {
                    "start": start.isoformat().replace("+00:00", "Z"),
                    "end": end.isoformat().replace("+00:00", "Z"),
                },
                "articleIds": _article_ids(c, item_keys),
                "isActivated": active,
                "channels": ["Store"],
                "chain": "kaufland",
            }
        )
    total = len(data["storeCoupons"]["coupons"])
    if total and not readable:
        raise LidlPlusError("bad_shape")
    if readable < total:
        log.warning("Kaufland: pominięto %d nieczytelnych kuponów z %d", total - readable, total)
    return {"sections": [{"name": "AllStores", "promotions": promotions}]}
