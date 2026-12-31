"""Powiadomienia na `notify.family` (API Core przez Supervisora, `homeassistant_api`): poranne — którą kartę
wziąć na zakupy, jakie kupony są na niej aktywne, jakie promocje na nasze produkty startują dziś i jakie
zdrapki czekają; wieczorne — zdrapki wygasające
dziś; miesięczne (E19) — podsumowanie poprzedniego miesiąca."""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Collection, Sequence
from datetime import date, timedelta

import aiohttp

from .chain_savings import URGENT_DAYS, SavedSaving, ShakeResult, is_current, local_date
from .coupons import AccountReport, ActiveCoupon
from .history import MonthSummary, WatchedCoupon
from .promotions import Promotion
from .rewards import Rewards
from .shelf_prices import ShelfOffer
from .text import (
    CHAIN_LABELS,
    chain_label,
    chain_of_code,
    count_text,
    fmt_in_month,
    fmt_pct,
    fmt_pln,
    fmt_until,
    month_bounds,
    plural,
)

log = logging.getLogger(__name__)

NOTIFY_URL = "http://supervisor/core/api/services/notify/{}"  # usługa: family albo opcja alert_notify (E23)
# panel add-onu w HA: Supervisor nadaje kontenerowi HOSTNAME = slug z „-” zamiast „_” (np. f0987e0f-lidl)
PANEL = "/app/" + os.environ.get("HOSTNAME", "f0987e0f-lidl").replace("-", "_")
TAG = "lidl-kupony"  # nowe powiadomienie zastępuje poprzednie
TAG_SCRATCH = "lidl-zdrapki"  # wieczorne przypomnienie nie zastępuje porannego
TAG_WATCHED = "lidl-obserwowane"  # obserwowane produkty (E15) obok porannego, nie zamiast niego
TAG_MONTH = "lidl-podsumowanie"  # podsumowanie miesiąca (E19)
TAG_SHAKEOMAT = "biedronka-shakeomat"  # wynik porannego Shakeomatu Biedronki (E28.5.4)
TAG_ALERT = "lidl-alert"  # problem techniczny (E23.3), do usługi z opcji alert_notify


def _name(c: ActiveCoupon | WatchedCoupon) -> str:
    return c.title.split("|")[0].strip(" *")


def _discount(text: str) -> str:
    text = re.sub(r"\s+", " ", text.replace("*", "").replace("‎", "")).strip()
    text = re.sub(r"\s*/\s*1\s*", "/", text)
    text = re.sub(r"(\d+)\s*\+\s*(\d+)\s*gratis", r"\1+\2", text)
    text = text.replace(" przy zakupie ", " przy ").replace(" rabatu", "")
    return text.replace("-", "−", 1) if text.startswith("-") else text


def _promo_name(p: Promotion) -> str:
    """Promocja Kauflanda (kod `k:`) dostaje dopisek sieci, bo bywa obok Lidlowych."""
    return f"{p.title} (Kaufland)" if chain_of_code(p.art_id) == "kaufland" else p.title


def _offer(name: str, discount: str, end: date, today: date) -> str:
    return f"{name} {discount} (do {fmt_until(end, today)})"


def _label(c: ActiveCoupon) -> str:
    threshold = re.search(r"min\.\s*([\d\s,]+zł)", c.title)
    if c.general and threshold:
        return f"{_discount(c.discount)} na zakupy od {threshold.group(1).strip()}"
    return f"{_name(c)} {_discount(c.discount)}"


def _in_days(days: int) -> str:
    return "dziś" if days <= 0 else "jutro" if days == 1 else f"za {days} dni"


def bdr_line(rows: list[SavedSaving], today: date) -> str | None:
    """Linia Biedronki (E28.5.3): vouchery do 3 dni i licznik ofert; None bez pilnego vouchera."""
    urgent: list[tuple[date, str]] = []
    for r in rows:
        end = local_date(r.valid_to) if r.kind == "voucher" else None
        if end is not None and 0 <= (end - today).days <= URGENT_DAYS:
            urgent.append((end, r.name))
    if not urgent:
        return None
    parts = [f"{name} ({_in_days((end - today).days)})" for end, name in sorted(urgent)]
    offers = sum(1 for r in rows if r.kind == "offer" and is_current(r.valid_to, today))
    if offers:
        parts.append(count_text(offers, "oferta", "oferty", "ofert") + " Tylko dla Ciebie")
    return "Biedronka: " + " · ".join(parts)


def compose_shakeomat(results: list[ShakeResult], labels: dict[str, str]) -> tuple[str, str] | None:
    """Wynik porannego Shakeomatu: po linii na konto; None, gdy nic nie próbowano."""
    tried = [r for r in results if r.done or r.failed]
    if not tried:
        return None
    lines = []
    for r in tried:
        label = labels.get(r.slug, r.slug)
        won = f", wylosowano: {', '.join(d['name'] for d in r.drawn)}" if r.drawn else ""
        lines.append(
            f"{label}: odsłonięto {r.done}{won}" + (f", błąd: {'; '.join(r.failed)}" if r.failed else "")
        )
    failed = any(r.failed for r in tried)
    title = "Biedronka: Shakeomat — nie wszystko się udało" if failed else "Biedronka: Shakeomat odsłonięty"
    return title, "\n".join(lines)


def compose(
    results: dict[str, AccountReport],
    rewards: dict[str, Rewards] | None = None,
    *,
    dry_run: bool,
    today: date | None = None,
    promos: list[Promotion] | None = None,
    bdr: str | None = None,
) -> tuple[str, str] | None:
    """Tytuł z rekomendacją karty i treść z kuponami per karta, nowymi promocjami i zdrapkami; None, gdy
    żadna karta nie ma aktywnych kuponów na nasze produkty, a nie ma też promocji ani zdrapek."""
    today = today or date.today()
    cards = [
        f"{label} do {fmt_until(c.expires.astimezone().date(), today)}"
        for label, r in (rewards or {}).items()
        for c in r.scratch_cards
    ]
    promo = " · ".join(_offer(_promo_name(p), _discount(p.discount), p.end, today) for p in promos or [])
    tail = ([f"Nowe promocje: {promo}"] if promo else []) + (
        [f"Zdrapki: {' · '.join(cards)}"] if cards else []
    )
    if bdr:
        tail.append(bdr)
    shown = {
        label: sorted((c for c in r.active if c.weight or c.general), key=lambda c: (-c.weight, _name(c)))
        for label, r in results.items()
        if r.weighted_count
    }
    only_kaufland = bool(promos) and all(chain_of_code(p.art_id) == "kaufland" for p in promos or [])
    head = "Zakupy" if only_kaufland and not shown and not cards else "Lidl"
    prefix = f"{head} (tryb próbny): " if dry_run else f"{head}: "
    if not shown:
        if cards:
            title = plural(len(cards), "zdrapka", "zdrapki", "zdrapek") + " do zdrapania"
        elif promos:
            title = count_text(len(promos), "promocja", "promocje", "promocji") + " na Wasze produkty"
        elif bdr:
            title = "voucher Biedronki wygasa"
        else:
            return None
        return prefix + title, "\n".join(tail)
    labels = {label: [_label(c) for c in cs] for label, cs in shown.items()}
    common = set.intersection(*map(set, labels.values())) if len(labels) > 1 else set()
    lines = [f"{label}: " + " · ".join(x for x in ls if x not in common) for label, ls in labels.items()]
    lines = [line for line in lines if not line.endswith(": ")]
    if common:
        lines.append("Obie: " + " · ".join(x for x in next(iter(labels.values())) if x in common))
    ending = dict.fromkeys(_name(c) for cs in shown.values() for c in cs if c.valid_to == today.isoformat())
    if ending:
        lines.append("Koniec dziś: " + ", ".join(ending))
    failed = [
        f"{a.title} ({label})"
        for label, r in results.items()
        for a in r.activations
        if a.new and a.status == "failed"
    ]
    if failed:
        lines.append("Nie udało się: " + ", ".join(failed))
    lines += tail
    best = max(results, key=lambda label: results[label].score)
    count = count_text(results[best].weighted_count, "kupon", "kupony", "kuponów") + " na Wasze produkty"
    tie = sum(r.score == results[best].score for r in results.values()) > 1
    title = f"obie karty podobnie ({count})" if tie else f"dziś karta {best} ({count})"
    return prefix + title, "\n".join(lines)


def compose_expiring(rewards: dict[str, Rewards], today: date | None = None) -> tuple[str, str] | None:
    """Wieczorne przypomnienie: zdrapki wygasające dziś (kto ma je zdrapać); None, gdy żadnej."""
    today = today or date.today()
    labels = [
        label
        for label, r in rewards.items()
        for c in r.scratch_cards
        if c.expires.astimezone().date() == today
    ]
    if not labels:
        return None
    title = "zdrapka wygasa" if len(labels) == 1 else "zdrapki wygasają"
    return f"Lidl: {title} dziś o 23:59", ", ".join(labels) + " — zdrap w aplikacji Lidl Plus"


def compose_watched(
    coupons: list[tuple[str, WatchedCoupon]],
    promos: list[Promotion],
    today: date,
    shelf: Sequence[tuple[str, ShelfOffer]] = (),
    back: Sequence[str] = (),
    other: Collection[str] = (),
) -> tuple[str, str] | None:
    """Obserwowane produkty (E15): kupony (para etykieta konta, kupon), trwające promocje, ceny półkowe
    Biedronki (E29.3, para nazwa produktu, oferta) i produkty, które wróciły na półkę (E30.3, nazwy),
    linia na rzecz; ten sam kupon na obu kontach to jedna linia. `other` — etykiety kont spoza Lidla. None,
    gdy nic."""
    who: dict[tuple[str, str, date], list[str]] = {}
    for label, c in coupons:
        who.setdefault((_name(c), _discount(c.discount), c.valid_to), []).append(label)

    def holders(labels: list[str]) -> str:
        both = len(labels) == 2 and not set(labels) & set(other)
        return "obie karty" if both else ", ".join(labels)

    rows = [(name, "kupon", disc, end, holders(labels)) for (name, disc, end), labels in who.items()]
    rows += [
        (_promo_name(p), "promocja", _discount(p.discount), p.end, f"od {fmt_until(p.start, today)}")
        for p in promos
    ]
    if not rows and not shelf and not back:
        return None
    if not rows and not shelf and len(back) == 1:
        title = f"{back[0]} — wróciło na półkę w Biedronce"
    elif not rows and not back and len(shelf) == 1:
        name, offer = shelf[0]
        title = f"{name} — Biedronka {fmt_pln(offer.price, 2)}"
    elif not back and len(rows) + len(shelf) == 1:
        name, kind, disc, _, _ = rows[0]
        title = f"{name} — {kind} {disc}"
    else:
        n = len({row[0] for row in rows} | {name for name, _ in shelf} | set(back))
        title = count_text(n, "obserwowany produkt", "obserwowane produkty", "obserwowanych produktów")
        title += " — zmiany" if back else " z rabatem"
    body = [f"{_offer(name, disc, end, today)} · {kind} {note}" for name, kind, disc, end, note in rows]
    body += [_shelf_line(name, offer, today) for name, offer in shelf]
    body += [f"{name} wróciło na półkę · Biedronka" for name in back]
    mixed = any(label in other for label, _ in coupons) or any(
        chain_of_code(p.art_id) == "kaufland" for p in promos
    )
    return ("Zakupy: " if mixed else "Lidl: ") + title, "\n".join(body)


def _shelf_line(name: str, offer: ShelfOffer, today: date) -> str:
    until = f", do {fmt_until(offer.end, today)}" if offer.end else ""
    card = " · tylko z kartą" if offer.card_only else ""
    gone = " · brak na półce" if offer.stock == "no" else ""
    return f"{name} {fmt_pln(offer.price, 2)} (było {fmt_pln(offer.was, 2)}{until}) · Biedronka{card}{gone}"


def compose_month(s: MonthSummary, by_chain: dict[str, tuple[int, float]] | None = None) -> tuple[str, str]:
    """Podsumowanie miesiąca (E19): kwota z porównaniem, top produkt, oszczędności i miejsce w historii."""
    start, _ = month_bounds(s.month)
    tickets = count_text(s.totals.tickets, "wizycie", "wizytach", "wizytach")
    spent = f"{fmt_in_month(start).capitalize()} wydaliśmy {fmt_pln(s.totals.paid, 2)} w {tickets}"
    if s.prev_paid:
        pct = fmt_pct((s.totals.paid - s.prev_paid) / s.prev_paid * 100)
        spent += f" ({pct} niż {fmt_in_month(start - timedelta(days=1))})"
    lines = [spent]
    if s.abroad_total > 0:
        lines.append(f"W tym za granicą: {fmt_pln(s.abroad_total, 2)} ({', '.join(s.abroad_countries)})")
    if by_chain and len(by_chain) >= 2:
        order = sorted(
            by_chain,
            key=lambda c: (c not in CHAIN_LABELS, list(CHAIN_LABELS).index(c) if c in CHAIN_LABELS else 0, c),
        )
        lines.append(" · ".join(f"{chain_label(c)} {fmt_pln(by_chain[c][1], 2)}" for c in order))
    if s.top_spend:
        lines.append(f"Najwięcej na: {s.top_spend[0].name} ({fmt_pln(s.top_spend[0].value, 2)})")
    rank = "najdroższy miesiąc w historii" if s.rank == 1 else f"{s.rank}. najdroższy z {s.months} miesięcy"
    lines.append(f"Zaoszczędziliśmy {fmt_pln(s.savings, 2)} · {rank}")
    lines.append("Więcej w panelu, zakładka Miesiące")
    return "Zakupy: podsumowanie miesiąca", "\n".join(lines)


async def send(
    session: aiohttp.ClientSession,
    message: tuple[str, str],
    *,
    tag: str = TAG,
    service: str = "family",
    path: str = "",
) -> bool:
    """True, gdy HA przyjął powiadomienie (w trybie dev — tylko log, też True)."""
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        log.info("Brak SUPERVISOR_TOKEN (tryb dev) — powiadomienie tylko w logu: %s", message[0])
        return True
    title, body = message
    link = PANEL + path  # `path` np. „/kaufland” (E34.4): głęboki link do zakładki
    payload = {"title": title, "message": body, "data": {"clickAction": link, "url": link, "tag": tag}}
    try:
        async with session.post(
            NOTIFY_URL.format(service), json=payload, headers={"Authorization": f"Bearer {token}"}
        ) as response:
            if response.status >= 400:
                log.warning("Powiadomienie nieudane: HTTP %s", response.status)
                return False
            return True
    except aiohttp.ClientError as err:
        log.warning("Powiadomienie nieudane: %s", err)
        return False
