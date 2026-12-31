"""Widok „Paragony” (E8): lista paragonów po miesiącach z filtrami, szczegół paragonu i zakupy produktu."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date
from typing import Any

from lidl.dates import parse_date
from lidl.history import Purchase, RankedProduct, ReceiptFilter, ReceiptLine, TicketDetail, TicketSummary
from lidl.text import CHAIN_LABELS, CHAIN_WHERE, chain_label, count_text, fmt_date, fmt_day_month, fmt_money

from .chart import fmt_month_year, fmt_pln, fmt_qty
from .prices import fmt_price
from .products import purchases_meta

TICKETS_LIMIT = 30  # paragonów na start i na każde „Pokaż więcej”
SEARCH_LIMIT = 20  # produktów w wynikach Szukaj
_WEEKDAYS = ["pon", "wt", "śr", "czw", "pt", "sob", "nd"]
_STATUS = {"pending": "Bez pozycji", "unparsed": "Nierozpoznany"}


def parse_filter(
    params: Mapping[str, str],
    accounts: set[str],
    countries: set[str] | None = None,
    chains: set[str] | None = None,
) -> tuple[ReceiptFilter, bool]:
    """Filtry z adresu; nieznane konto i błędne daty pomijamy. Drugi element: „Od” później niż „Do”."""
    start, end = parse_date(params.get("od")), parse_date(params.get("do"))
    account = params.get("konto") or None
    country = params.get("kraj") or None
    f = ReceiptFilter(
        account=account if account in accounts else None,
        store=params.get("sklep") or None,
        start=start,
        end=end,
        country=country if country == "PL" or country in (countries or ()) else None,
        chain=chain_of(params.get("siec"), chains),
    )
    return f, bool(start and end and start > end)


def chain_of(value: str | None, chains: set[str] | None) -> str | None:
    """Sieć z `?siec=`: tylko znana w bazie i tylko przy ≥2 sieciach (inaczej filtr nic nie wnosi)."""
    return value if chains and len(chains) > 1 and value in chains else None


def chain_where(chain: str | None, chains: set[str]) -> str:
    """„w Biedronce” / „w Lidlu”; bez filtra i przy kilku sieciach: „w Lidlu, Biedronce i Kauflandzie”."""
    only = chain or (next(iter(chains)) if len(chains) == 1 else "")
    if only in CHAIN_WHERE:
        return CHAIN_WHERE[only]
    names = [where.removeprefix("w ") for c, where in CHAIN_WHERE.items() if c in chains]
    return f"w {', '.join(names[:-1])} i {names[-1]}" if len(names) > 1 else "w sklepach"


def chain_pills(
    chains: set[str], current: str | None, href: Callable[[str], str] = lambda _: ""
) -> list[dict[str, Any]] | None:
    """Pigułki „Wszystkie / Lidl / Biedronka / Kaufland” (stała kolejność); None przy jednej sieci."""
    if len(chains) < 2:
        return None
    items = [("", "Wszystkie"), *((c, CHAIN_LABELS[c]) for c in CHAIN_LABELS if c in chains)]
    return [
        {"value": value, "label": label, "href": href(value), "on": (current or "") == value}
        for value, label in items
    ]


Money = Callable[[float], str]


def _pln(value: float) -> str:
    return fmt_pln(value, 2)


def minus(value: float, money: Money = _pln) -> str:
    """Rabat jako „−2,00 zł” (zawsze z minusem typograficznym); `money` formatuje kwotę (waluta paragonu)."""
    return "−" + money(abs(value))


def _flag(t: TicketSummary) -> str | None:
    """Kod kraju tylko dla paragonu zagranicznego."""
    return t.country if t.country != "PL" else None


def _orig(t: TicketSummary) -> str | None:
    """Oryginał kwoty w walucie paragonu (tylko zagranica)."""
    if t.country == "PL" or t.total_orig is None:
        return None
    return fmt_money(t.total_orig, t.currency)


def _when(t: TicketSummary, year: bool = False) -> str:
    d = date.fromisoformat(t.day)
    text = f"{_WEEKDAYS[d.weekday()]} {fmt_date(d) if year else fmt_day_month(d)}"
    return f"{text}, {t.time}" if t.time else text


def _where(t: TicketSummary, labels: Mapping[str, str]) -> list[str]:
    return [t.store or "Sklep nieznany", labels.get(t.account, t.account)]


def month_groups(
    tickets: list[TicketSummary],
    months: Mapping[str, tuple[int, float]],
    labels: Mapping[str, str],
    href: Callable[[str], str],
    show_chain: bool = False,
) -> list[dict[str, Any]]:
    """Paragony pogrupowane po miesiącach; liczba i suma z całego miesiąca (nie tylko z pokazanych)."""
    groups: list[dict[str, Any]] = []
    for t in tickets:
        key = t.day[:7]
        if not groups or groups[-1]["key"] != key:
            count, total = months.get(key, (0, 0.0))
            groups.append(
                {
                    "key": key,
                    "title": fmt_month_year(date.fromisoformat(f"{key}-01")),
                    "meta": f"{count_text(count, 'paragon', 'paragony', 'paragonów')} · {fmt_pln(total, 2)}",
                    "rows": [],
                }
            )
        meta = _where(t, labels)
        if t.status == "ok":
            meta.append(count_text(t.items, "pozycja", "pozycje", "pozycji"))
        groups[-1]["rows"].append(
            {
                "when": _when(t),
                "meta": meta,
                "notes": [f"taniej o {fmt_pln(t.savings, 2)}"] if t.savings > 0 else [],
                "status": _STATUS.get(t.status),
                "total": fmt_pln(t.total, 2),
                "flag": _flag(t),
                "chain": t.chain if show_chain else None,
                "chain_label": chain_label(t.chain),
                "orig": _orig(t),
                "href": href(t.id),
            }
        )
    return groups


def _qty(line: ReceiptLine, money: Money = _pln) -> str | None:
    """„2 × 3,49 zł”, „0,532 kg × 12,99 zł/kg”; przy jednej sztuce nic (cena = wartość)."""
    if line.is_weight:
        return f"{fmt_qty(line.quantity)} kg × {money(line.unit_price)}/kg"
    if line.quantity == 1:
        return None
    return f"{fmt_qty(line.quantity)} × {money(line.unit_price)}"


def discounts(line: ReceiptLine, money: Money = _pln) -> list[dict[str, str]]:
    """Rabaty pozycji: kupon Lidl Plus i reszta (promocja, z opisem z paragonu, gdy jest)."""
    out = []
    if line.coupon < 0:
        out.append({"label": "Kupon Lidl Plus", "amount": minus(line.coupon, money)})
    promo = round(line.discount - line.coupon, 2)
    if promo < 0:
        names = [p for p in line.promo.split("; ") if p and "lidl plus" not in p.casefold()]
        out.append({"label": ", ".join(names) or "Promocja", "amount": minus(promo, money)})
    return out


def detail_view(
    d: TicketDetail,
    labels: Mapping[str, str],
    product: str | None,
    product_href: Callable[[str], str],
    raw: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Szczegół paragonu: pozycje z rabatami (szukany produkt wyróżniony) i rozliczenie do zapłaty."""
    t = d.ticket
    foreign = t.country != "PL"
    # pozycje zagraniczne są w walucie paragonu i nie mają strony produktu (kody `IT:…` poza historią PL)
    money: Money = (lambda v: fmt_money(v, t.currency)) if foreign else _pln
    lines: list[dict[str, Any]] = []
    departments: Mapping[str, str] = (raw or {}).get("departments") or {}  # tylko Kaufland
    previous = None
    for line in d.lines:
        dept = departments.get(line.name)
        hit = product is not None and line.product == product
        lines.append(
            {
                "dept": dept if dept != previous else None,
                "name": line.name,
                "href": None if foreign else product_href(line.product),
                "qty": _qty(line, money),
                "total": money(line.total),
                "discounts": discounts(line, money),
                "hit": hit,
                "anchor": hit and not any(x["hit"] for x in lines),
            }
        )
        previous = dept
    coupon = sum(x.coupon for x in d.lines)
    promo = sum(x.discount for x in d.lines) - coupon
    summary = [{"label": "Suma pozycji", "value": money(sum(x.total for x in d.lines))}]
    if coupon < 0:
        summary.append({"label": "Kupony Lidl Plus", "value": minus(coupon, money)})
    if promo < -0.004:
        summary.append({"label": "Promocje", "value": minus(promo, money)})
    if d.deposit_charged:
        summary.append({"label": "Kaucje pobrane", "value": "+" + money(d.deposit_charged)})
    if d.deposit_refunded:
        summary.append({"label": "Kaucje i opakowania zwrócone", "value": minus(d.deposit_refunded, money)})
    store, account = _where(t, labels)
    return {
        "when": _when(t, year=True),
        "store": store,
        "account": account,
        "payment": d.payment,
        "chain": t.chain,
        "points": (raw or {}).get("bonusPoints") or None,
        "total": fmt_pln(t.total, 2),
        "bill_total": money(t.total_orig) if foreign and t.total_orig is not None else fmt_pln(t.total, 2),
        "flag": _flag(t),
        "orig": _orig(t),
        "savings": fmt_pln(t.savings, 2) if t.savings > 0 else None,
        "status": t.status,
        "positions": count_text(len(d.lines), "pozycja", "pozycje", "pozycji"),
        "lines": lines,
        "hits": any(x["hit"] for x in lines),
        "summary": summary,
        "coupons": d.coupons,
    }


def purchases_view(
    purchases: list[Purchase], labels: Mapping[str, str], ticket_href: Callable[[str], str]
) -> dict[str, Any]:
    """Zakupy produktu: podsumowanie i wiersze od najnowszych (zapłacono = wartość po rabatach pozycji)."""
    weight = any(p.line.is_weight for p in purchases)
    prices = [p.line.unit_price for p in purchases if p.line.unit_price > 0]
    low, high = (min(prices), max(prices)) if prices else (0.0, 0.0)
    qty = fmt_qty(sum(p.line.quantity for p in purchases))
    names = list(dict.fromkeys(p.line.name for p in purchases))
    rows = [
        {
            "when": _when(p.ticket, year=True),
            "meta": [*_where(p.ticket, labels), _qty(p.line) or fmt_price(p.line.unit_price, weight)],
            "notes": [f"{x['label']} {x['amount']}" for x in discounts(p.line)],
            "total": fmt_pln(p.line.paid, 2),
            "href": ticket_href(p.ticket.id),
        }
        for p in purchases
    ]
    return {
        "name": names[0],
        "other_names": names[1:],
        "count": count_text(len({p.ticket.id for p in purchases}), "paragonie", "paragonach", "paragonach"),
        "quantity": f"{qty} kg" if weight else f"{qty} szt.",
        "spent": fmt_pln(sum(p.line.paid for p in purchases), 2),
        "price": (
            fmt_price(low, weight)
            if low == high
            else f"{fmt_pln(low, 2).removesuffix(' zł')}–{fmt_price(high, weight)}"
        ),
        "last": fmt_date(date.fromisoformat(purchases[0].ticket.day)),
        "rows": rows,
    }


def product_rows(found: list[RankedProduct], href: Callable[[str], str]) -> list[dict[str, Any]]:
    """Wyniki Szukaj: produkt → jego zakupy."""
    return [
        {"name": p.name, "meta": purchases_meta(p.purchases, p.last_date), "href": href(p.art_id)}
        for p in found[:SEARCH_LIMIT]
    ]
