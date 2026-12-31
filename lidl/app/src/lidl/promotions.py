"""Promocje w sklepach na nasze produkty (E4; rozpoznanie w docs/PLAN_E4_gazetki.md).

Publiczne źródła (bez logowania) z numerami artykułów z paragonów i kuponów:
- lidl.pl, kategoria „Żywność i napoje” (`q/api/search`): hity gazetki z ceną i oknem promocji. Pozycje
  z ceną Lidl Plus (`lidlPlus`) pomijamy — to kupony, aktywuje je E3.
- oferty sklepu (`offers.lidlplus.com`, najczęstszy sklep z paragonów): promocje wielosztukowe
  („-20% przy zakupie 2 szt.”, „2 + 1 gratis”).
- oferta tygodnia Kauflanda (E34.4, `kaufland_offers.py`), sklep z paragonów Kauflanda.
Błąd źródła nie przerywa porannego przebiegu — wtedy po prostu nie ma linii z promocjami. Lista żyje w pamięci
do następnego odświeżenia (rano i przy starcie add-onu). Promocje z gazetki (E4.3) są w bazie, `leaflet.py`.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import aiohttp

from .history import History
from .kaufland_offers import parse_offers as parse_kaufland_offers
from .settings import COUNTRY, LANGUAGE
from .text import chain_of_code

log = logging.getLogger(__name__)

WEB_URL = "https://www.lidl.pl/q/api/search"
WEB_PARAMS = {
    "assortment": COUNTRY,
    "locale": LANGUAGE.replace("-", "_"),
    "version": "v2.0.0",
    "category.id": "10068374",  # Żywność i napoje
    "fetchsize": "1000",
}
OFFERS_URL = "https://offers.lidlplus.com/app/api/v4/{country}/{store}/offers"
KAUFLAND_URL = "https://sklep.kaufland.pl/oferta/aktualny-tydzien.html"  # HTML; sklep w cookie (E34.4)
HEADERS = {"Accept": "application/json", "Accept-Language": LANGUAGE, "User-Agent": "Mozilla/5.0"}
# lidl.pl odpowiada 401 na `Accept: application/json`; CDN trzyma 200 przez 5 min bez względu na Accept,
# więc błąd bywał niewidoczny, gdy ktoś chwilę wcześniej otworzył ten adres inaczej
WEB_HEADERS = {k: v for k, v in HEADERS.items() if k != "Accept"}


@dataclass(frozen=True)
class Promotion:
    art_id: str
    title: str
    discount: str
    start: date
    end: date


def _code(value: Any) -> str:
    return str(value).zfill(7)  # paragony i kupony: kody 7-cyfrowe z zerami z przodu


def parse_web(payload: dict[str, Any]) -> list[Promotion]:
    out = []
    for item in payload.get("items") or []:
        g = (item.get("gridbox") or {}).get("data") or {}
        price = g.get("price") or {}
        percent = (price.get("discount") or {}).get("percentageDiscount")
        window = ((g.get("stockAvailability") or {}).get("badgeInfoV2") or [{}])[0]
        if g.get("lidlPlus") or not percent or not window.get("validUntil"):
            continue
        start = datetime.fromtimestamp(window["validFrom"]).date()  # czas lokalny add-onu (TZ = PL)
        end = datetime.fromtimestamp(window["validUntil"]).date()
        out += [Promotion(_code(a), g["fullTitle"], f"-{percent}%", start, end) for a in g["ians"]]
    return out


def parse_offers(payload: dict[str, Any]) -> list[Promotion]:
    out = []
    for o in payload.get("offers") or []:
        box = o.get("priceBox") or {}
        main = box.get("largePartString") or box.get("largePartNumeric") or ""
        discount = " ".join(str(x) for x in (main, box.get("discountMessage")) if x)
        # daty lokalne z mylną końcówką „+00:00” (jak na paragonach) — bierzemy sam dzień
        start = date.fromisoformat(o["startValidityDate"][:10])
        end = date.fromisoformat(o["endValidityDate"][:10])
        out += [Promotion(_code(a), o["title"], discount, start, end) for a in o.get("productIds") or []]
    return out


class PromotionRunner:
    def __init__(self, session: aiohttp.ClientSession, history: History) -> None:
        self._session, self._history = session, history
        self.latest: list[Promotion] = []

    async def refresh(self) -> None:
        """Pobiera źródła naraz; błąd jednego źródła nie blokuje drugiego."""
        gets = [self._get("lidl.pl", WEB_URL, parse_web, WEB_HEADERS, WEB_PARAMS)]
        store = self._history.main_store()
        if store:
            gets.append(
                self._get(
                    "oferty sklepu", OFFERS_URL.format(country=COUNTRY, store=store), parse_offers, HEADERS
                )
            )
        kaufland = self._history.main_kaufland_store()
        if kaufland:
            gets.append(self._kaufland(kaufland))
        self.latest = [p for found in await asyncio.gather(*gets) for p in found]
        log.info("Promocje: %d pozycji", len(self.latest))

    def active(self, today: date) -> list[Promotion]:
        """Promocje trwające dziś na produkty z listy „Kupowane regularnie” (włączone) — także zaczęte
        wcześniej, bo gazetka bywa przetworzona dopiero po porannym przebiegu (co już zgłoszone, odsiewa
        `DailyJob`). Każdy produkt raz, wygrywa pierwsze źródło (lidl.pl, oferty sklepu, gazetka); oferta na
        kilka kodów też raz — pod kodem obserwowanym, jeśli któryś z nich obserwujemy."""
        codes = self._history.enabled_codes(today)
        leaflet = [
            Promotion(a, t, d, date.fromisoformat(s), date.fromisoformat(e))
            for a, t, d, s, e in self._history.leaflet_matches_active(today)
        ]
        by_code: dict[str, Promotion] = {}
        for p in self.latest + leaflet:
            if p.start <= today <= p.end and p.art_id in codes:
                by_code.setdefault(p.art_id, p)
        watched = self._history.watched_codes()  # obserwowany na końcu, więc to on zostaje po scaleniu
        offers = sorted(by_code.values(), key=lambda p: p.art_id in watched)
        return list({(chain_of_code(p.art_id), p.title, p.discount): p for p in offers}.values())

    async def _kaufland(self, store: str) -> list[Promotion]:
        """Oferta tygodnia Kauflanda (E34.4): HTML, nie JSON; błąd sieci albo parsera to ostrzeżenie."""
        name = "oferta Kauflanda"
        try:
            async with self._session.get(
                KAUFLAND_URL, headers=WEB_HEADERS, cookies={"x-aem-variant": store}
            ) as response:
                response.raise_for_status()
                html = await response.text()
            found = parse_kaufland_offers(html, self._history.kaufland_item_keys())
            log.info("Promocje (%s): %d na produkty z paragonów", name, len(found))
            return found
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError) as err:
            log.warning("Promocje (%s): odczyt nieudany (%s)", name, err)
            return []

    async def _get(
        self,
        name: str,
        url: str,
        parse: Callable[[dict[str, Any]], list[Promotion]],
        headers: dict[str, str],
        params: dict[str, str] | None = None,
    ) -> list[Promotion]:
        try:
            async with self._session.get(url, params=params, headers=headers) as response:
                response.raise_for_status()
                return parse(await response.json(content_type=None))
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError) as err:
            log.warning("Promocje (%s): odczyt nieudany (%s)", name, err)
            return []
