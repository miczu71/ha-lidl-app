"""Oferta tygodnia Kauflanda (E34.4): czysty parser strony z JSON-em w HTML. Fikstury zmyślone."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import aiohttp
import pytest

from lidl import notify
from lidl.history import History
from lidl.kaufland_offers import parse_offers
from lidl.promotions import KAUFLAND_URL, Promotion, PromotionRunner
from lidl.search import search_all

KEYS = {
    "12345": ["k:1000000000001"],
    "12345678": ["k:2000000000002", "k:2000000000003"],
    "87654321": ["k:3000000000003"],
}

PAGE = (
    '<html><script>var x = {"categories":[{"name":"Nabiał","offers":['
    '{"offerId":"o1","klNr":"00012345","title":"Mleko testowe","subtitle":"1 L",'
    '"dateFrom":"2026-12-29T00:00:00","dateTo":"2027-01-04","discount":0,'
    '"loyaltyFormattedPrice":"2,99 zł"},'
    '{"offerId":"o2","klNr":"12345678","title":"Ser testowy","subtitle":"",'
    '"dateFrom":"2026-12-29","dateTo":"2027-01-04","discount":16},'
    '{"offerId":"o3","klNr":"99999999","title":"Obcy","subtitle":"",'
    '"dateFrom":"2026-12-29","dateTo":"2027-01-04","discount":30},'
    '{"offerId":"o4","klNr":"87654321","title":"Bez rabatu","subtitle":"",'
    '"dateFrom":"2026-12-29","dateTo":"2027-01-04","discount":0},'
    '{"offerId":"o5","klNr":"12345","title":"Zepsuty","subtitle":"",'
    '"dateFrom":"nie-data","dateTo":"2027-01-04","discount":5}'
    "]}]};</script></html>"
)


def test_parse_offers_matches_codes_with_zeros_stripped_and_keeps_discount_text() -> None:
    got = parse_offers(PAGE, KEYS)
    assert got == [
        Promotion(
            "k:1000000000001",
            "Mleko testowe 1 L",
            "z kartą 2,99 zł",
            date(2026, 12, 29),
            date(2027, 1, 4),
        ),
        Promotion(
            "k:2000000000002",
            "Ser testowy",
            "-16%",
            date(2026, 12, 29),
            date(2027, 1, 4),
        ),
        Promotion(
            "k:2000000000003",
            "Ser testowy",
            "-16%",
            date(2026, 12, 29),
            date(2027, 1, 4),
        ),
    ]


def test_same_offer_in_two_categories_is_listed_once() -> None:
    twice = PAGE.replace(
        '"categories":[',
        '"categories":[{"name":"x","offers":[{"offerId":"o2","klNr":"12345678",'
        '"title":"Ser testowy","subtitle":"","dateFrom":"2026-12-29","dateTo":"2027-01-04",'
        '"discount":16}]},',
        1,
    )
    assert len(parse_offers(twice, KEYS)) == 3


def test_page_without_offer_tables_is_an_error_not_an_empty_list() -> None:
    with pytest.raises(ValueError):
        parse_offers("<html>przerwa techniczna</html>", KEYS)


def test_offer_table_without_klnr_is_an_error() -> None:
    with pytest.raises(ValueError):
        parse_offers('{"offers":[{"title":"x"}]}', KEYS)


# --- seamy: historia, runner, wyszukiwarka, powiadomienia (fikstury zmyślone) ---

TODAY = date(2027, 1, 1)
PROMO = Promotion("k:2000000000002", "Ser testowy", "-16%", date(2026, 12, 29), date(2027, 1, 4))


def _kaufland_history(tmp_path: Path, store: str = "k:PL1234") -> History:
    h = History(tmp_path / "h.db")
    h.upsert_tickets(
        "a",
        [
            {
                "id": "t1",
                "date": "2026-12-20T10:00:00+00:00",
                "totalAmount": 9.0,
                "savings": 0,
                "couponsUsedCount": 0,
                "articlesCount": 2,
            }
        ],
    )
    with h._db:
        h._db.execute("UPDATE tickets SET chain = 'kaufland', store_code = ?, country = 'PL'", (store,))
    return h


def test_main_kaufland_store_reads_pl_code_and_numeric_code(tmp_path: Path) -> None:
    assert _kaufland_history(tmp_path, "k:PL1234").main_kaufland_store(TODAY) == "PL1234"
    other = tmp_path / "n"
    other.mkdir()
    assert _kaufland_history(other, "k:1234").main_kaufland_store(TODAY) == "PL1234"


def test_main_kaufland_store_rejects_other_shapes(tmp_path: Path) -> None:
    assert _kaufland_history(tmp_path, "k:XYZ").main_kaufland_store(TODAY) is None


class _Resp:
    def __init__(self, body: Any) -> None:
        self.body = body

    async def __aenter__(self) -> _Resp:
        if isinstance(self.body, Exception):
            raise self.body
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    def raise_for_status(self) -> None:
        return None

    async def text(self) -> str:
        return str(self.body)

    async def json(self, content_type: str | None = None) -> dict[str, Any]:
        return {"items": []}  # lidl.pl w tym teście bez produktów


class _Session:
    def __init__(self, body: Any) -> None:
        self.body = body
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def get(self, url: str, **kwargs: Any) -> _Resp:
        self.calls.append((url, kwargs))
        return _Resp(self.body)


async def test_runner_reads_offer_page_with_store_cookie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = _kaufland_history(tmp_path)
    monkeypatch.setattr(h, "kaufland_item_keys", lambda: KEYS)
    session = _Session(PAGE)
    runner = PromotionRunner(session, h)  # type: ignore[arg-type]
    await runner.refresh()
    url, kwargs = next(c for c in session.calls if c[0] == KAUFLAND_URL)
    assert url == KAUFLAND_URL and kwargs["cookies"] == {"x-aem-variant": "PL1234"}
    assert "Accept" not in kwargs["headers"]
    assert [p.art_id for p in runner.latest] == ["k:1000000000001", "k:2000000000002", "k:2000000000003"]


async def test_kaufland_page_error_is_a_warning_and_an_empty_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = _kaufland_history(tmp_path)
    monkeypatch.setattr(h, "kaufland_item_keys", lambda: KEYS)
    runner = PromotionRunner(_Session(aiohttp.ClientError("brak sieci")), h)  # type: ignore[arg-type]
    await runner.refresh()
    assert runner.latest == []


def test_search_marks_kaufland_promo_and_coupon_as_kaufland(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = _kaufland_history(tmp_path)
    coupon = ("Ser testowy kupon", "2027-01-04")
    monkeypatch.setattr(h, "coupons_active", lambda today, *, kaufland=False: [coupon] if kaufland else [])
    hits = search_all(h, "ser", today=TODAY, promos=[PROMO])
    assert [(x.kind, x.chain) for x in hits] == [("promo", "kaufland"), ("coupon", "kaufland")]


def test_kaufland_promo_gets_store_suffix_and_zakupy_prefix() -> None:
    title, body = notify.compose({}, None, dry_run=False, today=TODAY, promos=[PROMO])  # type: ignore[arg-type]
    assert title.startswith("Zakupy: ") and "Ser testowy (Kaufland)" in body
    title, _ = notify.compose({}, None, dry_run=True, today=TODAY, promos=[PROMO])  # type: ignore[arg-type]
    assert title.startswith("Zakupy (tryb próbny): ")
    lidl = Promotion("0000111", "Produkt A", "-10%", date(2026, 12, 29), date(2027, 1, 4))
    title, body = notify.compose({}, None, dry_run=False, today=TODAY, promos=[lidl])  # type: ignore[arg-type]
    assert title.startswith("Lidl: ") and "(Kaufland)" not in body


def test_watched_kaufland_promo_gets_zakupy_prefix() -> None:
    title, body = notify.compose_watched([], [PROMO], TODAY)
    assert title.startswith("Zakupy: ") and "(Kaufland)" in title


class _Ack:
    status = 200

    async def __aenter__(self) -> _Ack:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class _PostSession:
    def __init__(self) -> None:
        self.payload: dict[str, Any] = {}

    def post(self, url: str, json: dict[str, Any], headers: dict[str, str]) -> _Ack:
        self.payload = json
        return _Ack()


async def test_send_points_deep_link_at_given_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPERVISOR_TOKEN", "test-token")
    session = _PostSession()
    assert await notify.send(session, ("t", "b"), tag=notify.TAG_WATCHED, path="/kaufland")  # type: ignore[arg-type]
    assert session.payload["data"]["clickAction"] == notify.PANEL + "/kaufland"
    assert session.payload["data"]["url"] == notify.PANEL + "/kaufland"
    assert await notify.send(session, ("t", "b"))  # type: ignore[arg-type]
    assert session.payload["data"]["clickAction"] == notify.PANEL


def test_search_shows_one_row_for_offer_with_many_codes(tmp_path: Path) -> None:
    h = _kaufland_history(tmp_path)
    other = Promotion("k:9999999999999", PROMO.title, PROMO.discount, PROMO.start, PROMO.end)
    hits = search_all(h, "ser", today=TODAY, promos=[PROMO, other])
    assert [x.kind for x in hits] == ["promo"]


def test_active_keeps_watched_code_of_merged_offer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    h = _kaufland_history(tmp_path)
    codes = ["k:1000000000001", "k:2000000000002"]
    monkeypatch.setattr(h, "enabled_codes", lambda today: set(codes))
    monkeypatch.setattr(h, "watched_codes", lambda: {codes[0]})
    runner = PromotionRunner(None, h)  # type: ignore[arg-type]
    runner.latest = [Promotion(c, "Ser testowy", "-10%", TODAY, TODAY) for c in codes]
    assert [p.art_id for p in runner.active(TODAY)] == [codes[0]]
