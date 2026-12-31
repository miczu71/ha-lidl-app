"""Paragon Kauflanda (pełny wpis z listy transakcji) → wspólny model paragonu i kopia do bazy.

Kwoty są w groszach, `positions[].total` to kwota zapłacona po rabacie. Waga i kwota przed rabatem towarów
ważonych oraz nagłówki działów są tylko w wydruku (`receiptText`, base64), który nie trafia do bazy.
Klucz produktu to `k:<GTIN>` (brak: `k:<nazwa małymi>`). Kaucja nie jest pozycją (jak w Biedronce).
"""

from __future__ import annotations

import base64
import binascii
import re
from typing import Any

from .receipt_biedronka import _num
from .receipt_html import ParsedReceipt, ReceiptItem
from .savings import _norm

_AMOUNT = re.compile(r"\d+,\d{2}(?!\d)")
_WEIGHT = re.compile(r"(\d+,\d{3})\s*KG\b\s+(\d+,\d{2})(?!\d)", re.IGNORECASE)
# reszta linii po nazwie pozycji: kwota, waga albo „2 * …” (nie dalszy ciąg innej, dłuższej nazwy);
# przed nimi może stać gwiazdka (alkohol)
_AFTER_NAME = re.compile(r"(?:\*\s*)?(?:-?\d+,\d{2,3}(?![\d%])|\d+\s*[*x×])", re.IGNORECASE)

_RECEIPT_KEYS = ("id", "timestamp", "currency", "sum", "saving", "bonusPoints")
_STORE_KEYS = ("id", "name", "street", "city")
_POSITION_KEYS = ("name", "quantity", "quantityUnit", "unitPrice", "total", "gtin", "itemno")


def money(value: Any) -> float:
    return round(_num(value) / 100, 2)


def is_complete(receipt: dict[str, Any]) -> bool:
    """Ma id, datę i liczbowe kwoty; bez tego brak pola w API dałby po cichu paragon za 0 zł."""
    amounts = [receipt.get("sum"), *(p.get("total") for p in _positions(receipt, "positions"))]
    return (
        receipt.get("id") is not None
        and bool(receipt.get("timestamp"))
        and all(isinstance(a, int | float) for a in amounts)
    )


def store_code(store: Any) -> str:
    """Kod sklepu z przedrostkiem: Kaufland numeruje jak Lidl (`PL1234`), a sklepy grupujemy po kodzie."""
    number = str(store.get("id") or "").strip() if isinstance(store, dict) else ""
    return f"k:{number}" if number else ""


def _positions(receipt: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = receipt.get(key)
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def _name(position: dict[str, Any]) -> str:
    return str(position.get("name") or "").strip()


def _product_key(position: dict[str, Any]) -> str:
    gtin = str(position.get("gtin") or "").strip()
    return f"k:{gtin or _name(position).lower()}"


def item_numbers(receipt: dict[str, Any]) -> list[tuple[str, str]]:
    """(numer artykułu `itemno`, kod produktu) pozycji, które mają numer."""
    return [
        (number, _product_key(p))
        for p in _positions(receipt, "positions")
        if (number := str(p.get("itemno") or "").strip())
    ]


def _printed_lines(receipt: dict[str, Any]) -> list[str]:
    """Niepuste linie wydruku; brak albo błędny base64 = pusta lista."""
    value = receipt.get("receiptText")
    if not isinstance(value, str):
        return []
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return []
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1250", errors="replace")
    return [line.strip() for line in text.splitlines() if line.strip()]


def _is_position_line(line: str, name: str) -> bool:
    text = _norm(line)
    return text == name or (
        text.startswith(name + " ") and _AFTER_NAME.match(text[len(name) + 1 :]) is not None
    )


def _locate(lines: list[str], positions: list[dict[str, Any]]) -> list[int | None]:
    """Numer linii wydruku dla każdej pozycji; powtórzona nazwa bierze kolejne wystąpienia."""
    used: set[int] = set()
    found: list[int | None] = []
    for position in positions:
        name = _norm(_name(position))
        index = next(
            (i for i, ln in enumerate(lines) if name and i not in used and _is_position_line(ln, name)), None
        )
        if index is not None:
            used.add(index)
        found.append(index)
    return found


def _weight(lines: list[str], index: int, name: str) -> tuple[float, float] | None:
    """(kg, kwota przed rabatem) z linii pozycji albo z linii pod samą nazwą."""
    match = _WEIGHT.search(lines[index])
    if match is None and _norm(lines[index]) == _norm(name) and index + 1 < len(lines):
        match = _WEIGHT.match(lines[index + 1])
    return (_num(match[1]), _num(match[2])) if match else None


# nagłówek dokumentu lub kolumn, numer karty, kasjer: tekst bez kwoty, który działem nie jest
_NOT_DEPARTMENT = re.compile(r"(?i)paragon|\bpln\b|\bcena\b|kasjer|kart|\d{4}")


def _departments(receipt: dict[str, Any]) -> dict[str, str]:
    """Nazwa pozycji → nagłówek działu: linia tekstu bez kwoty nad pozycją (obowiązuje do następnej)."""
    lines = _printed_lines(receipt)
    positions = _positions(receipt, "positions")
    located = sorted(
        (i, _name(p)) for i, p in zip(_locate(lines, positions), positions, strict=True) if i is not None
    )
    names = {_norm(_name(p)) for p in positions}
    out: dict[str, str] = {}
    current = ""
    for index, name in located:
        above = lines[index - 1] if index else ""
        if (
            any(c.isalpha() for c in above)
            and not _AMOUNT.search(above)
            and _norm(above) not in names
            and not _NOT_DEPARTMENT.search(above)
        ):
            current = above
        if current:
            out[name] = current
    return out


def parse_kaufland(receipt: dict[str, Any]) -> ParsedReceipt:
    parsed = ParsedReceipt()
    lines = _printed_lines(receipt)
    for key, sign in (("positions", 1), ("refundPositions", -1)):
        positions = _positions(receipt, key)
        located = _locate(lines, positions) if sign > 0 else [None] * len(positions)
        for position, index in zip(positions, located, strict=True):
            name = _name(position)
            paid = money(position.get("total"))
            if sign < 0:
                paid = -abs(paid)
            if "kaucj" in name.lower():
                if paid >= 0:
                    parsed.deposit_charged = round(parsed.deposit_charged + paid, 2)
                else:
                    parsed.deposit_refunded = round(parsed.deposit_refunded - paid, 2)
                continue
            quantity = _num(position.get("quantity") or 1)
            unit_price = money(position.get("unitPrice"))
            is_weight = str(position.get("quantityUnit") or "").upper() == "KG"
            total = paid
            if is_weight:
                printed = _weight(lines, index, name) if index is not None else None
                if printed:
                    quantity, gross = printed
                    total = max(gross, paid)
                elif unit_price > 0:
                    quantity = round(abs(paid) / unit_price, 3)
            elif sign > 0:
                total = max(round(unit_price * quantity, 2), paid)
            discount = round(paid - total, 2)
            promos = position.get("promotions")
            descriptions = [str(p.get("desc") or "").strip() for p in promos or [] if isinstance(p, dict)]
            parsed.items.append(
                ReceiptItem(
                    art_id=_product_key(position),
                    name=name,
                    quantity=sign * abs(quantity),
                    unit_price=unit_price,
                    total=total,
                    discount=discount,
                    is_weight=is_weight,
                    promo="; ".join(d for d in descriptions if d) if discount < 0 else "",
                )
            )
    parsed.deposit = round(parsed.deposit_charged - parsed.deposit_refunded, 2)
    if receipt.get("timestamp"):
        parsed.purchased_at = str(receipt["timestamp"])[:19]
    raw_store = receipt.get("store")
    store: dict[str, Any] = raw_store if isinstance(raw_store, dict) else {}
    parsed.store = {
        "code": store_code(store),
        "name": str(store.get("name") or "").strip(),
        "address": str(store.get("street") or "").strip(),
        "postal": "",
        "locality": str(store.get("city") or "").strip(),
    }
    return parsed


def _pick(data: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: data[k] for k in keys if isinstance(data.get(k), str | int | float)}


def sanitize_kaufland(receipt: dict[str, Any]) -> dict[str, Any]:
    """Kopia do bazy tylko z dozwolonych pól (bez wydruku, numeru karty i kodu paragonu)."""
    out = _pick(receipt, _RECEIPT_KEYS)
    store = receipt.get("store")
    if isinstance(store, dict):
        out["store"] = _pick(store, _STORE_KEYS)
    for key in ("positions", "refundPositions"):
        rows = []
        for position in _positions(receipt, key):
            row = _pick(position, _POSITION_KEYS)
            promos = position.get("promotions")
            if isinstance(promos, list):
                row["promotions"] = [_pick(p, ("desc",)) for p in promos if isinstance(p, dict)]
            rows.append(row)
        out[key] = rows
    known = receipt.get("departments")
    out["departments"] = _departments(receipt) or (known if isinstance(known, dict) else {})
    return out
