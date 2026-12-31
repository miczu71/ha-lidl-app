from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from lidl.history import FOREIGN_PARSER_VERSION, History, ReceiptFilter
from lidl.receipt_html import ParsedReceipt, ReceiptItem


def _ticket(
    tid: str, day: str, total: float = 10.0, savings: float = 0.0, coupons: int = 0, articles: int = 1
) -> dict[str, Any]:
    return {
        "articlesCount": articles,
        "id": tid,
        "date": f"{day}T10:00:00+00:00",
        "totalAmount": total,
        "savings": savings,
        "couponsUsedCount": coupons,
        "storeCode": "PL0001",
    }


def _receipt(*items: tuple[str, str, float, float]) -> ParsedReceipt:
    return ParsedReceipt(items=[ReceiptItem(a, n, q, p, round(q * p, 2)) for a, n, q, p in items])


def test_upsert_is_idempotent_and_keeps_detail_flag(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    assert h.upsert_tickets("osoba-1", [_ticket("t1", "2026-01-01"), _ticket("t2", "2026-01-08")]) == 2
    h.save_detail("t1", "Sklep X", _receipt(("1", "Produkt A", 1, 5.0)))
    assert h.upsert_tickets("osoba-1", [_ticket("t1", "2026-01-01"), _ticket("t3", "2026-01-09")]) == 1
    assert h.ticket_count() == 3
    assert h.pending_details("osoba-1") == ["t3", "t2"]


def test_save_detail_replaces_items(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("t1", "2026-01-01")])
    h.save_detail("t1", "Sklep X", _receipt(("1", "Produkt A", 1, 5.0), ("2", "Produkt B", 2, 3.0)))
    h.save_detail("t1", "Sklep X", _receipt(("1", "Produkt A", 1, 5.0)))
    assert [r.art_id for r in h.ranking()] == ["1"]


def test_ranking_counts_tickets_and_cycle(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets(
        "a",
        [_ticket("t1", "2026-01-01"), _ticket("t2", "2026-01-11"), _ticket("t3", "2026-01-21")],
    )
    h.save_detail("t1", "S", _receipt(("1", "Mleko", 2, 2.0), ("2", "Chleb", 1, 4.0)))
    h.save_detail("t2", "S", _receipt(("1", "Mleko UHT", 1, 2.5)))
    h.save_detail("t3", "S", _receipt(("1", "Mleko UHT", 3, 2.6), ("1", "Mleko UHT", 1, 2.6)))
    milk, bread = h.ranking()
    assert (milk.art_id, milk.name, milk.purchases, milk.quantity) == ("1", "Mleko UHT", 3, 7.0)
    assert (milk.last_price, milk.last_date, milk.cycle_days) == (2.6, "2026-01-21", 10.0)
    assert (bread.purchases, bread.cycle_days) == (1, None)


def test_savings_kpi_from_item_discounts_split_and_last_12_months(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets(
        "a",
        [
            _ticket("old", "2024-01-01", coupons=1),
            _ticket("new1", "2026-03-01", coupons=2),
            _ticket("new2", "2026-09-01"),
            _ticket("nodetail", "2026-09-02"),
        ],
    )

    def one(discount: float, coupon: float) -> ParsedReceipt:
        return ParsedReceipt(items=[ReceiptItem("1", "A", 1, 10.0, 10.0, discount, coupon)])

    h.save_detail("old", "S", one(-4.0, -1.0))
    h.save_detail("new1", "S", one(-5.5, -5.5))
    h.save_detail("new2", "S", one(-0.5, 0.0))
    kpi = h.savings_kpi(today=date(2026, 10, 7))
    assert (kpi.total, kpi.coupons, kpi.promotions, kpi.last_12m) == (10.0, 6.5, 3.5, 6.0)
    assert (kpi.tickets, kpi.with_details, kpi.coupons_used, kpi.unparsed) == (4, 3, 3, 0)
    assert (kpi.first_date, kpi.last_date) == ("2024-01-01", "2026-09-02")


def test_receipt_without_items_is_unparsed_unless_it_had_no_articles(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("t1", "2026-01-01", articles=5), _ticket("t2", "2026-01-02", articles=0)])
    assert h.save_detail("t1", "S", ParsedReceipt()) is False
    assert h.save_detail("t2", "S", ParsedReceipt()) is True
    assert h.savings_kpi().unparsed == 1
    assert h.save_detail("t1", "S", _receipt(("1", "A", 1, 1.0))) is True
    assert h.savings_kpi().unparsed == 0


def test_native_items_merge_with_html_products_by_unique_name(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("old", "2026-01-01"), _ticket("new", "2026-05-01")])
    h.save_detail(
        "old", "S", _receipt(("n:57490", "Bagietka  duża", 1, 2.5), ("n:999", "Tylko stare", 1, 9.0))
    )
    h.save_detail("new", "S", _receipt(("0193875", "bagietka duża", 2, 2.9)))
    by_id = {r.art_id: r for r in h.ranking()}
    assert set(by_id) == {"0193875", "n:999"}
    assert (by_id["0193875"].purchases, by_id["0193875"].quantity) == (2, 3.0)
    series = h.spend_series(date(2026, 1, 1), date(2026, 5, 31), "month", art_id="0193875")
    assert [b.spend for b in series] == [2.5, 0.0, 0.0, 0.0, 5.8]


def test_ambiguous_html_name_is_not_merged(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("old", "2026-01-01"), _ticket("new", "2026-05-01")])
    h.save_detail("old", "S", _receipt(("n:1", "Lody", 1, 5.0)))
    h.save_detail("new", "S", _receipt(("111", "Lody", 1, 6.0), ("222", "Lody", 1, 7.0)))
    assert {r.art_id for r in h.ranking()} == {"n:1", "111", "222"}


def test_v1_database_is_migrated_and_details_are_refetched(tmp_path: Path) -> None:
    import sqlite3

    path = tmp_path / "h.db"
    db = sqlite3.connect(path)
    db.executescript(
        """
        CREATE TABLE tickets (id TEXT PRIMARY KEY, account TEXT NOT NULL, day TEXT NOT NULL,
            total REAL NOT NULL, savings REAL NOT NULL, coupons_used INTEGER NOT NULL, store TEXT,
            detail_fetched INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE items (ticket_id TEXT NOT NULL, line INTEGER NOT NULL, art_id TEXT NOT NULL,
            name TEXT NOT NULL, quantity REAL NOT NULL, unit_price REAL NOT NULL, total REAL NOT NULL,
            discount REAL NOT NULL, PRIMARY KEY (ticket_id, line));
        INSERT INTO tickets VALUES ('t1', 'a', '2026-01-01', 10, 0, 0, 'S', 1);
        INSERT INTO items VALUES ('t1', 0, '1', 'A', 1, 5, 5, 0);
        """
    )
    db.commit()
    db.close()
    h = History(path)
    assert h.pending_details("a") == ["t1"]
    assert h.ranking() == []
    h.save_detail("t1", "S", _receipt(("1", "A", 1, 5.0)))
    assert h.savings_kpi().unparsed == 0
    assert History(path).pending_details("a") == []  # druga migracja nic nie resetuje


def _seed_series(h: History) -> None:
    h.upsert_tickets(
        "a",
        [_ticket("t1", "2026-01-05"), _ticket("t2", "2026-01-20"), _ticket("t3", "2026-03-02")],
    )
    h.save_detail("t1", "S", _receipt(("1", "Mleko", 2, 2.0), ("2", "Chleb", 1, 4.0)))
    h.save_detail("t2", "S", _receipt(("1", "Mleko", 1, 2.0)))
    h.save_detail("t3", "S", _receipt(("1", "Mleko", 3, 2.0)))


def test_spend_series_monthly_fills_empty_buckets(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    _seed_series(h)
    series = h.spend_series(date(2026, 1, 1), date(2026, 3, 31), "month")
    assert [(b.start, b.spend, b.quantity, b.purchases) for b in series] == [
        ("2026-01-01", 10.0, 4.0, 2),
        ("2026-02-01", 0.0, 0.0, 0),
        ("2026-03-01", 6.0, 3.0, 1),
    ]


def test_spend_series_filters_by_product(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    _seed_series(h)
    series = h.spend_series(date(2026, 1, 1), date(2026, 1, 31), "month", art_id="2")
    assert [(b.spend, b.quantity, b.purchases) for b in series] == [(4.0, 1.0, 1)]


def test_spend_series_is_net_of_item_discounts(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("t1", "2026-01-05")])
    item = ReceiptItem("1", "Mleko", 2, 5.0, 10.0, discount=-2.5)
    h.save_detail("t1", "S", ParsedReceipt(items=[item]))
    (bucket,) = h.spend_series(date(2026, 1, 1), date(2026, 1, 31), "month")
    assert bucket.spend == 7.5


def test_spend_series_range_is_inclusive_and_ignores_outside(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    _seed_series(h)
    series = h.spend_series(date(2026, 1, 20), date(2026, 3, 2), "month")
    assert [b.spend for b in series] == [2.0, 0.0, 6.0]


def test_spend_series_week_starts_on_monday_quarter_and_year(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    _seed_series(h)
    weeks = h.spend_series(date(2026, 1, 5), date(2026, 1, 25), "week")
    assert [(b.start, b.spend) for b in weeks] == [
        ("2026-01-05", 8.0),
        ("2026-01-12", 0.0),
        ("2026-01-19", 2.0),
    ]
    quarters = h.spend_series(date(2025, 12, 1), date(2026, 3, 31), "quarter")
    assert [(b.start, b.spend) for b in quarters] == [("2025-10-01", 0.0), ("2026-01-01", 16.0)]
    years = h.spend_series(date(2025, 6, 1), date(2026, 12, 31), "year")
    assert [(b.start, b.spend) for b in years] == [("2025-01-01", 0.0), ("2026-01-01", 16.0)]


def test_spend_series_rejects_bad_step_and_reversed_range(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    with pytest.raises(ValueError, match="step"):
        h.spend_series(date(2026, 1, 1), date(2026, 2, 1), "day")
    with pytest.raises(ValueError, match="range"):
        h.spend_series(date(2026, 2, 1), date(2026, 1, 1), "month")


def _with_deposits(charged: float = 0.0, refunded: float = 0.0) -> ParsedReceipt:
    return ParsedReceipt(
        items=[ReceiptItem("1", "A", 1, 10.0, 10.0)], deposit_charged=charged, deposit_refunded=refunded
    )


def test_purchase_totals_paid_charged_refunded_and_coverage(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets(
        "a",
        [
            _ticket("t1", "2026-01-10", total=20.0),
            _ticket("t2", "2026-02-10", total=11.0),
            _ticket("t3", "2026-03-10", total=5.0),
            _ticket("t4", "2026-04-10", total=7.0, articles=3),
        ],
    )
    h.save_detail("t1", "S", _with_deposits(charged=2.5))
    h.save_detail("t2", "S", _with_deposits(refunded=1.5))
    h.save_detail("t4", "S", ParsedReceipt())  # nierozpoznany: kaucji nie znamy
    # t3 nie został jeszcze pobrany: zapłacono liczy się, kaucje nie
    totals = h.purchase_totals()
    assert (totals.paid, totals.charged, totals.refunded) == (43.0, 2.5, 1.5)
    assert (totals.tickets, totals.with_deposits) == (4, 2)
    ranged = h.purchase_totals(date(2026, 2, 1), date(2026, 3, 31))
    assert (ranged.paid, ranged.charged, ranged.refunded, ranged.with_deposits) == (16.0, 0.0, 1.5, 1)
    assert h.purchase_totals(date(2030, 1, 1), date(2030, 12, 31)).paid == 0.0


def test_save_detail_stores_envelope_coupons_and_sanitized_raw(tmp_path: Path) -> None:
    from lidl.receipt_html import ReceiptCoupon

    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("t1", "2026-05-05")])
    receipt = ParsedReceipt(
        items=[ReceiptItem("1", "A", 0.5, 10.0, 5.0, is_weight=True, promo="Rabat grupowy")],
        purchased_at="2026-05-05T19:39:20",
        store={"code": "PL0001", "name": "Miasto A, ul. Testowa 1", "address": "ul. Testowa 1",
               "postal": "00-001", "locality": "Miasto A"},
        payment="Karta płatnicza",
        coupons=[ReceiptCoupon("Produkt X", "-15%", "Produkt X", "-15% Rabat")],
    )  # fmt: skip
    h.save_detail("t1", "S", receipt, raw={"id": "t1", "date": "2026-05-05T19:39:20"})
    row = h.ticket_row("t1")
    assert row is not None
    assert (row["purchased_at"], row["store_code"], row["store_locality"], row["payment"]) == (
        "2026-05-05T19:39:20", "PL0001", "Miasto A", "Karta płatnicza",
    )  # fmt: skip
    assert h.coupons("t1") == [
        {"title": "Produkt X", "coupon_title": "-15%", "description": "Produkt X", "discount": "-15% Rabat"}
    ]
    assert h.raw_detail("t1") == {"id": "t1", "date": "2026-05-05T19:39:20"}
    assert h.raw_detail("nope") is None
    h.save_detail("t1", "S", receipt)  # ponowny zapis bez raw nie kasuje kopii
    assert h.raw_detail("t1") is not None


def test_old_parser_version_is_pending_again_and_reparse_uses_local_copy(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("t1", "2026-05-05"), _ticket("t2", "2026-05-06")])
    h.save_detail("t1", "S", _with_deposits(), raw={"id": "t1"})
    h.save_detail("t2", "S", _with_deposits())  # bez kopii
    assert h.pending_details("a") == []
    h._db.execute("UPDATE tickets SET detail_version = 2")
    assert sorted(h.pending_details("a")) == ["t1", "t2"]
    seen: list[dict[str, Any]] = []

    def parse(detail: dict[str, Any]) -> ParsedReceipt:
        seen.append(detail)
        return _with_deposits(charged=3.0)

    assert h.reparse(parse) == 1 and seen == [{"id": "t1"}]
    assert h.pending_details("a") == ["t2"]  # t2 nie ma kopii, więc trzeba go pobrać od Lidla
    assert h.purchase_totals().charged == 3.0


def test_v2_database_is_migrated_keeping_items_and_marking_refetch(tmp_path: Path) -> None:
    import sqlite3

    path = tmp_path / "h.db"
    db = sqlite3.connect(path)
    db.executescript(
        """
        CREATE TABLE tickets (id TEXT PRIMARY KEY, account TEXT NOT NULL, day TEXT NOT NULL,
            total REAL NOT NULL, savings REAL NOT NULL, coupons_used INTEGER NOT NULL, store TEXT,
            detail_fetched INTEGER NOT NULL DEFAULT 0, articles INTEGER NOT NULL DEFAULT -1,
            parsed INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE items (ticket_id TEXT NOT NULL, line INTEGER NOT NULL, art_id TEXT NOT NULL,
            name TEXT NOT NULL, quantity REAL NOT NULL, unit_price REAL NOT NULL, total REAL NOT NULL,
            discount REAL NOT NULL, coupon REAL NOT NULL DEFAULT 0, PRIMARY KEY (ticket_id, line));
        INSERT INTO tickets VALUES ('t1', 'a', '2026-01-01', 10, 0, 0, 'S', 1, 1, 1);
        INSERT INTO items VALUES ('t1', 0, '1', 'A', 1, 5, 5, 0, 0);
        PRAGMA user_version = 2;
        """
    )
    db.commit()
    db.close()
    h = History(path)
    assert [r.art_id for r in h.ranking()] == ["1"]  # pozycje zostały
    assert h.pending_details("a") == ["t1"]  # ale paragon czeka na ponowne pobranie
    assert h.purchase_totals().with_deposits == 0
    h.save_detail("t1", "S", _with_deposits(charged=1.0))
    assert History(path).pending_details("a") == []


def _seed_candidates(h: History) -> None:
    """Dzień odniesienia 2026-10-07: okno 365 dni zaczyna się 2025-10-07."""
    days = ["2025-10-06", "2025-10-07", "2026-01-01", "2026-05-01", "2026-09-01"]
    h.upsert_tickets("a", [_ticket(f"t{i}", d) for i, d in enumerate(days)])
    h.upsert_tickets("b", [_ticket("b1", "2026-09-02")])
    h.save_detail("t0", "S", _receipt(("n:1", "Mleko", 1, 3.0), ("5", "Ser", 1, 9.0)))
    h.save_detail("t1", "S", _receipt(("n:1", "Mleko", 1, 3.0), ("n:2", "Jaja stare", 1, 8.0)))
    h.save_detail("t2", "S", _receipt(("n:2", "Jaja stare", 1, 8.0), ("5", "Ser", 1, 9.0)))
    h.save_detail("t3", "S", ParsedReceipt(items=[ReceiptItem("7", "mleko", 2, 3.2, 6.4, -2.0, -1.5)]))
    h.save_detail("t4", "S", _receipt(("5", "Ser", 1, 9.0)))
    milk = ReceiptItem("7", "Mleko", 1, 3.2, 3.2, -1.0, -1.0)
    h.save_detail("b1", "S", ParsedReceipt(items=[milk, ReceiptItem("n:2", "Jaja", 1, 8.0, 8.0)]))


def test_coupon_candidates_threshold_window_bridge_and_household(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    _seed_candidates(h)
    cands = h.coupon_candidates(today=date(2026, 10, 7))
    by_id = {c.art_id: c for c in cands}
    # Ser: 2 zakupy w oknie (trzeci, t0, jest sprzed 366 dni) — za mało.
    assert set(by_id) == {"7", "n:2"}
    milk = by_id["7"]  # most n:1 → 7 po nazwie, oba konta razem: t1, t3, b1
    assert (milk.name, milk.purchases, milk.last_date) == ("Mleko", 3, "2026-09-02")
    assert (milk.coupon_uses, milk.coupon_saved, milk.promo_saved) == (2, 2.5, 0.5)
    assert (milk.matchable, milk.enabled) == (True, True)
    eggs = by_id["n:2"]
    assert (eggs.purchases, eggs.matchable, eggs.enabled) == (3, False, False)
    assert [c.art_id for c in cands] == ["n:2", "7"]  # po liczbie zakupów, potem nazwie


def _codes(h: History, today: date) -> set[str]:
    return {c.art_id for c in h.coupon_candidates(today) if c.enabled}


def test_opt_out_is_stored_and_excluded_from_auto_activation(tmp_path: Path) -> None:
    path = tmp_path / "h.db"
    h = History(path)
    _seed_candidates(h)
    today = date(2026, 10, 7)
    assert _codes(h, today) == {"7"}
    h.set_auto_activate("7", False)
    reopened = History(path)
    assert {c.art_id: c.enabled for c in reopened.coupon_candidates(today=today)}["7"] is False
    assert _codes(reopened, today) == set()
    reopened.set_auto_activate("7", True)
    assert _codes(reopened, today) == {"7"}


def test_ranking_can_be_limited_to_a_date_range(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("old", "2024-12-13"), _ticket("new", "2026-09-01")])
    h.save_detail("old", "S", _receipt(("1", "Stary produkt", 1, 2.0)))
    h.save_detail("new", "S", _receipt(("2", "Nowy produkt", 1, 3.0)))
    assert {r.art_id for r in h.ranking()} == {"1", "2"}
    assert [r.art_id for r in h.ranking(start=date(2025, 11, 1), end=date(2026, 10, 7))] == ["2"]
    assert [r.art_id for r in h.ranking(start=date(2024, 1, 1), end=date(2024, 12, 31))] == ["1"]


def _priced(*items: tuple[str, str, float, float, float]) -> ParsedReceipt:
    """Pozycje (kod, nazwa, ilość, cena półkowa, rabat) — rabat ujemny jak na paragonie."""
    return ParsedReceipt(items=[ReceiptItem(a, n, q, p, round(q * p, 2), d) for a, n, q, p, d in items])


def _seed_prices(h: History) -> None:
    days = ["2024-05-01", "2025-08-01", "2025-08-20", "2025-09-01", "2026-08-15", "2026-09-10"]
    h.upsert_tickets("a", [_ticket(f"t{i}", d) for i, d in enumerate(days)])
    h.save_detail("t0", "S", _priced(("4", "Stary", 1, 5.0, 0.0)))
    h.save_detail("t1", "S", _priced(("1", "Mleko", 1, 3.0, 0.0), ("2", "Chleb", 1, 5.0, 0.0)))
    h.save_detail("t2", "S", _priced(("1", "Mleko", 1, 9.9, 0.0)))  # anomalia: mediana ją pomija
    h.save_detail("t3", "S", _priced(("1", "Mleko", 1, 3.0, 0.0)))
    h.save_detail("t4", "S", _priced(("1", "Mleko", 1, 3.3, -0.6), ("3", "Nowy", 1, 5.0, 0.0)))
    h.save_detail(
        "t5",
        "S",
        _priced(("1", "Mleko", 1, 3.3, 0.0), ("2", "Chleb", 1, 4.0, 0.0), ("4", "Stary", 1, 5.0, 0.0)),
    )


def test_price_changes_compare_medians_year_over_year(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    _seed_prices(h)
    changes = h.price_changes(date(2026, 10, 8))
    assert [(c.art_id, c.old, c.new, c.pct, c.spend) for c in changes] == [
        ("1", 3.0, 3.3, 10.0, 6.0),
        ("2", 5.0, 4.0, -20.0, 4.0),
    ]


def test_basket_inflation_is_weighted_by_spend_with_coverage(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    _seed_prices(h)
    overview = h.price_overview(date(2026, 10, 8))
    assert overview.changes == h.price_changes(date(2026, 10, 8))
    assert (overview.basket.pct, overview.basket.products, overview.basket.coverage) == (-2.0, 2, 0.5)


def test_price_changes_bridge_names_and_weighed_per_kg(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("old", "2025-09-01"), _ticket("new", "2026-09-01")])
    h.save_detail(
        "old", "S", ParsedReceipt(items=[ReceiptItem("n:1", "Banany  luz", 0.5, 20.0, 10.0, is_weight=True)])
    )
    h.save_detail(
        "new", "S", ParsedReceipt(items=[ReceiptItem("0001", "banany luz", 1.5, 22.0, 33.0, is_weight=True)])
    )
    (bananas,) = h.price_changes(date(2026, 10, 8))
    assert (bananas.art_id, bananas.name, bananas.is_weight, bananas.pct) == (
        "0001",
        "banany luz",
        True,
        10.0,
    )


def test_basket_series_monthly_from_first_comparable_month(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets(
        "a", [_ticket("t1", "2025-08-01"), _ticket("t2", "2026-08-15"), _ticket("t3", "2026-09-10")]
    )
    h.save_detail("t1", "S", _priced(("1", "Mleko", 1, 3.0, 0.0)))
    h.save_detail("t2", "S", _priced(("1", "Mleko", 1, 3.3, 0.0)))
    h.save_detail("t3", "S", _priced(("1", "Mleko", 1, 3.3, 0.0)))
    series = h.price_overview(date(2026, 10, 8)).series
    assert [(month, b.pct) for month, b in series] == [
        ("2026-08-01", 10.0),
        ("2026-09-01", 10.0),
        ("2026-10-01", 10.0),
    ]


def test_price_history_shelf_and_paid_per_unit(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    _seed_prices(h)
    milk = h.product_prices("1", date(2026, 10, 8))
    assert milk is not None and milk.change is not None
    assert (milk.name, milk.weight, milk.change.pct) == ("Mleko", False, 10.0)
    assert h.product_prices("brak") is None
    assert [(p.day, p.shelf, p.paid) for p in milk.points][-2:] == [
        ("2026-08-15", 3.3, 2.7),
        ("2026-09-10", 3.3, 3.3),
    ]


def _shrink(tmp_path: Path, *buys: tuple[str, str, str, float], qty: float = 1) -> History:
    """Zakupy (dzień, kod, nazwa, cena półkowa), po jednym paragonie na zakup."""
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket(f"t{i}", b[0]) for i, b in enumerate(buys)])
    for i, (_, code, name, price) in enumerate(buys):
        h.save_detail(f"t{i}", "S", _priced((code, name, qty, price, 0.0)))
    return h


TODAY = date(2026, 10, 8)


def test_shrinkflation_same_code_smaller_pack_same_price(tmp_path: Path) -> None:
    h = _shrink(
        tmp_path,
        ("2026-06-01", "1", "Produkt A 500g", 6.0),
        ("2026-07-01", "1", "Produkt A 500g", 6.0),
        ("2026-09-01", "1", "Produkt A 450g", 6.3),
        ("2026-09-15", "1", "Produkt A 450g", 6.3),
    )
    (s,) = h.shrinkflation(TODAY)
    assert (s.art_id, s.name, s.unit, s.old_pack, s.new_pack) == ("1", "Produkt A 450g", "kg", 0.5, 0.45)
    assert (s.old_shelf, s.new_shelf, s.day) == (6.0, 6.3, "2026-09-01")
    assert (s.old_unit, s.new_unit, s.pct) == (12.0, 14.0, 16.7)


def test_shrinkflation_joins_codes_with_the_same_base_name(tmp_path: Path) -> None:
    h = _shrink(
        tmp_path,
        ("2026-06-01", "1", "Produkt A 500g", 6.0),
        ("2026-07-01", "1", "Produkt A 500g", 6.0),
        ("2026-09-01", "2", "Produkt A 450g", 6.0),
        ("2026-09-15", "2", "Produkt A 450g", 6.0),
    )
    (s,) = h.shrinkflation(TODAY)
    assert (s.art_id, s.day, s.pct) == ("2", "2026-09-01", 11.1)


def test_shrinkflation_needs_two_purchases_before_and_after(tmp_path: Path) -> None:
    before = _shrink(
        tmp_path / "b",
        ("2026-06-01", "1", "Produkt A 500g", 6.0),
        ("2026-09-01", "1", "Produkt A 450g", 6.3),
        ("2026-09-15", "1", "Produkt A 450g", 6.3),
    )
    after = _shrink(
        tmp_path / "a",
        ("2026-06-01", "1", "Produkt A 500g", 6.0),
        ("2026-07-01", "1", "Produkt A 500g", 6.0),
        ("2026-09-01", "1", "Produkt A 450g", 6.3),
    )
    assert before.shrinkflation(TODAY) == [] and after.shrinkflation(TODAY) == []


def test_shrinkflation_ignores_other_base_name(tmp_path: Path) -> None:
    h = _shrink(
        tmp_path,
        ("2026-06-01", "1", "Produkt A 500g", 6.0),
        ("2026-07-01", "1", "Produkt A 500g", 6.0),
        ("2026-09-01", "2", "Produkt B 450g", 6.0),
        ("2026-09-15", "2", "Produkt B 450g", 6.0),
    )
    assert h.shrinkflation(TODAY) == []


def test_shrinkflation_ignores_lower_unit_price(tmp_path: Path) -> None:
    h = _shrink(
        tmp_path,
        ("2026-06-01", "1", "Produkt A 500g", 6.0),
        ("2026-07-01", "1", "Produkt A 500g", 6.0),
        ("2026-09-01", "1", "Produkt A 450g", 5.0),
        ("2026-09-15", "1", "Produkt A 450g", 5.0),
    )
    assert h.shrinkflation(TODAY) == []


def test_shrinkflation_ignores_two_sizes_sold_side_by_side(tmp_path: Path) -> None:
    h = _shrink(
        tmp_path,
        ("2026-06-01", "1", "Produkt A 500g", 6.0),
        ("2026-06-15", "1", "Produkt A 500g", 6.0),
        ("2026-07-01", "1", "Produkt A 450g", 6.3),
        ("2026-07-15", "1", "Produkt A 450g", 6.3),
        ("2026-08-01", "1", "Produkt A 500g", 6.0),
        ("2026-08-15", "1", "Produkt A 500g", 6.0),
        ("2026-09-01", "1", "Produkt A 450g", 6.3),
        ("2026-09-15", "1", "Produkt A 450g", 6.3),
    )
    assert h.shrinkflation(TODAY) == []


def test_shrinkflation_ignores_bigger_pack(tmp_path: Path) -> None:
    h = _shrink(
        tmp_path,
        ("2026-06-01", "1", "Produkt A 450g", 6.0),
        ("2026-07-01", "1", "Produkt A 450g", 6.0),
        ("2026-09-01", "1", "Produkt A 500g", 6.3),
        ("2026-09-15", "1", "Produkt A 500g", 6.3),
    )
    assert h.shrinkflation(TODAY) == []


def test_shrinkflation_ignores_weighed_products(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("t0", "2026-06-01"), _ticket("t1", "2026-09-01")])
    for t, name in (("t0", "Produkt A 500g"), ("t1", "Produkt A 450g")):
        h.save_detail(t, "S", ParsedReceipt(items=[ReceiptItem("1", name, 1.0, 6.0, 6.0, is_weight=True)]))
    assert h.shrinkflation(TODAY) == []


def test_shrinkflation_ignores_transition_older_than_a_year(tmp_path: Path) -> None:
    h = _shrink(
        tmp_path,
        ("2025-01-01", "1", "Produkt A 500g", 6.0),
        ("2025-01-15", "1", "Produkt A 500g", 6.0),
        ("2025-02-01", "1", "Produkt A 450g", 6.3),
        ("2025-02-15", "1", "Produkt A 450g", 6.3),
    )
    assert h.shrinkflation(TODAY) == []


def test_product_prices_unit_points_only_with_pack_size(tmp_path: Path) -> None:
    h = _shrink(
        tmp_path,
        ("2026-06-01", "1", "Produkt A 500g", 6.0),
        ("2026-09-01", "1", "Produkt A 450g", 6.3),
        ("2026-09-02", "2", "Produkt C", 3.0),
    )
    p = h.product_prices("1", TODAY)
    assert p is not None and p.unit == "kg"
    assert p.unit_points is not None
    assert [(u.day, u.shelf, u.paid) for u in p.unit_points] == [
        ("2026-06-01", 12.0, 12.0),
        ("2026-09-01", 14.0, 14.0),
    ]
    c = h.product_prices("2", TODAY)
    assert c is not None and c.unit is None and c.unit_points is None


def test_prices_on_empty_database(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    today = date(2026, 10, 8)
    overview = h.price_overview(today)
    assert overview.changes == [] and overview.series == []
    assert (overview.basket.pct, overview.basket.products, overview.basket.coverage) == (None, 0, 0.0)


def test_price_overview_splits_spend_by_why_it_is_not_compared(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    _seed_prices(h)
    h.upsert_tickets("a", [_ticket("t6", "2026-03-01")])
    h.save_detail("t6", "S", _priced(("5", "Rzadki", 1, 7.0, 0.0)))
    h.upsert_tickets("a", [_ticket("t7", "2026-02-01")])
    h.save_detail(
        "t7", "S", _priced(("n:590001", "Ser zolty plastry", 1, 9.0, 0.0), ("n:590002", "Kefir", 1, 2.0, 0.0))
    )
    split = h.price_overview(date(2026, 10, 8)).split
    assert {g: (s.spend, s.products, s.legacy_spend, s.legacy_products) for g, s in split.items()} == {
        "compared": (10.0, 2, 0.0, 0),  # Mleko i Chleb: zakupy w obu oknach
        "no_recent": (18.0, 3, 11.0, 2),  # Rzadki (marzec) i dwa stare kody n: (luty)
        "no_old_window": (5.0, 1, 0.0, 0),  # Stary: kupowany od 2024, ale nie latem 2025
        "no_history": (5.0, 1, 0.0, 0),  # Nowy: pierwszy zakup w ostatnim roku
    }
    assert split["no_recent"].legacy_examples == ["Ser zolty plastry", "Kefir"]  # od największych wydatków
    assert split["no_history"].examples == ["Nowy"]


def test_price_window_is_six_months(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    days = {"a_old": "2025-05-10", "a_new": "2026-05-10", "b_old": "2025-03-01", "b_new": "2026-03-01"}
    h.upsert_tickets("a", [_ticket(t, d) for t, d in days.items()])
    for t in ("a_old", "a_new"):  # ok. 5 mies. przed dniem porównania (i rok wcześniej): w oknie
        h.save_detail(t, "S", _priced(("1", "W oknie", 1, 2.0 if t == "a_old" else 2.2, 0.0)))
    for t in ("b_old", "b_new"):  # ok. 7 mies. przed: poza oknem
        h.save_detail(t, "S", _priced(("2", "Poza oknem", 1, 2.0, 0.0)))
    assert [c.name for c in h.price_changes(date(2026, 10, 8))] == ["W oknie"]


def test_merge_candidates_list_unbridged_old_codes_and_new_codes_without_history(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets(
        "a", [_ticket("o1", "2025-11-02"), _ticket("o2", "2026-01-10"), _ticket("n1", "2026-05-01")]
    )
    h.save_detail(
        "o1", "S", _priced(("n:1", "Mleko UHT", 1, 3.0, 0.0), ("n:2", "Winog.jas.bezp.500g", 1, 9.0, 0.0))
    )
    h.save_detail(
        "o2",
        "S",
        _priced(("n:2", "Winog.jas.bezp.500", 1, 11.0, 0.0), ("n:2", "Winog.jas.bezp.500g", 1, 10.0, 0.0)),
    )
    h.save_detail(
        "n1",
        "S",
        _priced(("111", "Mleko UHT", 1, 3.2, 0.0), ("222", "Winogrono j.bezp.500", 1, 10.5, 0.0)),
    )
    c = h.merge_candidates()
    assert c["old"] == [
        {
            "code": "n:2",
            "names": ["Winog.jas.bezp.500g", "Winog.jas.bezp.500"],
            "weight": False,
            "price": 10.0,
            "purchases": 2,
            "first": "2025-11-02",
            "last": "2026-01-10",
        }
    ]
    assert [(x["code"], x["bridged"]) for x in c["new"]] == [("111", True), ("222", False)]  # wszystkie nowe


def test_merges_bridge_old_code_before_name_and_replace_all(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("o1", "2025-11-02"), _ticket("n1", "2026-05-01")])
    h.save_detail("o1", "S", _priced(("n:2", "Winog.jas.bezp.500g", 1, 9.0, 0.0)))
    h.save_detail("n1", "S", _priced(("222", "Winogrono j.bezp.500", 1, 10.5, 0.0)))
    assert h.set_merges([("n:2", "222"), ("333", "222")]) == 1  # tylko stare kody `n:`
    assert [x["code"] for x in h.merge_candidates()["old"]] == []
    assert h.set_merges([]) == 0
    assert [x["code"] for x in h.merge_candidates()["old"]] == ["n:2"]


def _receipts(tmp_path: Path) -> History:
    """Dwa konta, dwa sklepy, stary paragon NATIVE (kod `n:` połączony przez `merges`), paragon bez
    szczegółów."""
    h = History(tmp_path / "h.db")
    h.upsert_tickets(
        "osoba-1", [_ticket("o1", "2025-11-02", total=12.0), _ticket("n1", "2026-05-01", total=9.5)]
    )
    h.upsert_tickets(
        "osoba-2", [_ticket("n2", "2026-05-20", total=4.0), _ticket("p1", "2026-06-01", total=7.0)]
    )
    h.save_detail("o1", None, _receipt(("n:5", "Fil.z ind.XXL", 1, 12.0)))
    h.save_detail(
        "n1",
        None,
        ParsedReceipt(
            items=[
                ReceiptItem(
                    "555",
                    "Filet z indyka XXL",
                    1,
                    11.0,
                    11.0,
                    discount=-2.0,
                    coupon=-2.0,
                    promo="Lidl Plus kupon",
                ),
                ReceiptItem("111", "Mleko UHT", 1, 0.5, 0.5),
            ],
            purchased_at="2026-05-01T19:39:20",
            store={"code": "PL0002", "name": "Miasto A Ulica B", "address": "", "postal": "", "locality": ""},
            payment="Karta płatnicza",
            deposit_charged=0.5,
            deposit_refunded=0.5,
        ),
    )
    h.save_detail(
        "n2",
        None,
        ParsedReceipt(
            items=[ReceiptItem("111", "Mleko UHT", 2, 2.0, 4.0)],
            store={"code": "PL0002", "name": "Miasto A Ulica B", "address": "", "postal": "", "locality": ""},
        ),
    )
    h.set_merges([("n:5", "555")])
    return h


def test_tickets_newest_first_with_store_status_and_savings(tmp_path: Path) -> None:
    from lidl.history import ReceiptFilter

    h = _receipts(tmp_path)
    found, total = h.tickets(ReceiptFilter(), limit=3)
    assert total == 4
    assert [(t.id, t.status) for t in found] == [("p1", "pending"), ("n2", "ok"), ("n1", "ok")]
    n1 = found[2]
    assert (n1.time, n1.store, n1.total, n1.savings, n1.items) == ("19:39", "Miasto A Ulica B", 9.5, 2.0, 2)
    assert found[0].store == "PL0001"  # bez szczegółów: kod sklepu z listy API


def test_tickets_filters_and_month_totals(tmp_path: Path) -> None:
    from lidl.history import ReceiptFilter

    h = _receipts(tmp_path)
    assert [t.id for t in h.tickets(ReceiptFilter(account="osoba-2"), 10)[0]] == ["p1", "n2"]
    assert [t.id for t in h.tickets(ReceiptFilter(store="PL0002"), 10)[0]] == ["n2", "n1"]
    may = ReceiptFilter(start=date(2026, 5, 1), end=date(2026, 5, 31))
    assert [t.id for t in h.tickets(may, 1)[0]] == ["n2"] and h.tickets(may, 1)[1] == 2
    months = {"2025-11": (1, 12.0), "2026-05": (2, 13.5), "2026-06": (1, 7.0)}
    assert h.ticket_months(ReceiptFilter()) == months


def test_unparsed_ticket_is_marked(tmp_path: Path) -> None:
    from lidl.history import ReceiptFilter

    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("t1", "2026-01-01", articles=3)])
    h.save_detail("t1", None, ParsedReceipt())
    assert h.tickets(ReceiptFilter(), 10)[0][0].status == "unparsed"


def test_stores_most_frequent_first_with_latest_name(tmp_path: Path) -> None:
    h = _receipts(tmp_path)
    assert [(s.code, s.name, s.tickets) for s in h.stores()] == [
        ("PL0002", "Miasto A Ulica B", 2),
        ("PL0001", "PL0001", 2),
    ]


def test_stores_totals_accounts_and_last_visit(tmp_path: Path) -> None:
    from lidl.history import ReceiptFilter

    b, a = _receipts(tmp_path).stores()
    assert (b.paid, b.savings, b.average, b.last_day) == (13.5, 2.0, 6.75, "2026-05-20")
    assert b.accounts == {"osoba-1": 1, "osoba-2": 1}
    assert (a.paid, a.savings, a.last_day, a.address) == (19.0, 0.0, "2026-06-01", "")
    only_2 = _receipts(tmp_path).stores(ReceiptFilter(account="osoba-2"))
    assert [(s.code, s.tickets, s.paid) for s in only_2] == [("PL0002", 1, 4.0), ("PL0001", 1, 7.0)]


def test_store_address_from_newest_receipt(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets(
        "a", [_ticket("t1", "2026-01-01"), _ticket("t2", "2026-02-01"), _ticket("t3", "2026-03-01")]
    )
    for tid, street in (("t1", "Ulica A 1"), ("t2", "Ulica A 2")):
        store = {
            "code": "PL0001",
            "name": "Sklep X",
            "address": street,
            "postal": "00-001",
            "locality": "Miasto A",
        }
        h.save_detail(tid, None, ParsedReceipt(items=[ReceiptItem("1", "Mleko", 1, 2.0, 2.0)], store=store))
    (s,) = h.stores()  # t3 bez szczegółów nie kasuje adresu
    assert (s.name, s.address, s.tickets) == ("Sklep X", "Ulica A 2, 00-001 Miasto A", 3)


def test_rhythm_counts_weekday_hour_and_untimed(tmp_path: Path) -> None:
    from lidl.history import ReceiptFilter

    h = _receipts(tmp_path)
    r = h.rhythm()
    assert (r.visits, r.spend, r.tickets, r.timed) == ({(4, 19): 1}, {(4, 19): 9.5}, 4, 1)  # n1: piątek 19:39
    r2 = h.rhythm(ReceiptFilter(account="osoba-2"))
    assert (r2.visits, r2.tickets, r2.timed) == ({}, 2, 0)


def test_ticket_detail_lines_resolve_products(tmp_path: Path) -> None:
    h = _receipts(tmp_path)
    d = h.ticket("n1")
    assert d is not None
    assert (d.payment, d.deposit_charged, d.deposit_refunded) == ("Karta płatnicza", 0.5, 0.5)
    assert [(x.product, x.name, x.discount, x.coupon, x.promo) for x in d.lines] == [
        ("555", "Filet z indyka XXL", -2.0, -2.0, "Lidl Plus kupon"),
        ("111", "Mleko UHT", 0.0, 0.0, ""),
    ]
    old = h.ticket("o1")
    assert old is not None and old.lines[0].product == "555"  # stary kod po `merges`
    assert h.ticket("brak") is None


def test_product_purchases_include_bridged_old_receipts(tmp_path: Path) -> None:
    h = _receipts(tmp_path)
    found = h.product_purchases("555")
    assert [(p.ticket.id, p.line.name, p.line.unit_price) for p in found] == [
        ("n1", "Filet z indyka XXL", 11.0),
        ("o1", "Fil.z ind.XXL", 12.0),
    ]
    assert [p.ticket.account for p in h.product_purchases("111")] == ["osoba-2", "osoba-1"]


def test_ranking_query_matches_any_name_of_the_product(tmp_path: Path) -> None:
    h = _receipts(tmp_path)
    assert [(r.art_id, r.name, r.purchases) for r in h.ranking(query="ind")] == [
        ("555", "Filet z indyka XXL", 2)
    ]
    assert [r.art_id for r in h.ranking(query="fil.z")] == ["555"]  # tylko stara nazwa pasuje
    assert h.ranking(query="chleb") == []


def test_product_purchases_split_old_code_by_bridged_name(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets(
        "a", [_ticket("o1", "2025-01-01"), _ticket("o2", "2025-02-01"), _ticket("n1", "2026-05-01")]
    )
    h.save_detail("o1", None, _receipt(("n:7", "Ser A", 1, 5.0)))
    h.save_detail("o2", None, _receipt(("n:7", "Ser B", 1, 6.0)))
    h.save_detail("n1", None, _receipt(("777", "Ser B", 1, 6.5)))  # „Ser B” łączy się po nazwie z 777
    assert [p.ticket.id for p in h.product_purchases("777")] == ["n1", "o2"]
    assert [(p.ticket.id, p.line.name) for p in h.product_purchases("n:7")] == [("o1", "Ser A")]
    assert h.product_purchases("n:999") == []


def _month(tmp_path: Path) -> History:
    """Wrzesień 2026 na dwóch kontach i dwóch sklepach, sierpień 2026 i wrzesień 2025 do porównań."""
    h = History(tmp_path / "h.db")
    h.upsert_tickets(
        "osoba-1", [_ticket("a1", "2025-09-10", total=40.0), _ticket("a2", "2026-08-05", total=20.0)]
    )
    h.upsert_tickets(
        "osoba-1", [_ticket("s1", "2026-09-07", total=30.0), _ticket("s2", "2026-09-14", total=12.0)]
    )
    h.upsert_tickets(
        "osoba-2", [_ticket("s3", "2026-09-21", total=8.0), _ticket("o1", "2026-10-01", total=99.0)]
    )
    h.save_detail("a1", None, _receipt(("1", "Mleko", 2, 2.0)))
    store_b = {"code": "PL0002", "name": "Sklep B", "address": "", "postal": "", "locality": ""}
    h.save_detail(
        "s1",
        None,
        ParsedReceipt(
            items=[
                ReceiptItem("1", "Mleko", 4, 2.5, 10.0),
                ReceiptItem("2", "Ser", 1, 15.0, 15.0, discount=-5.0, coupon=-5.0),
                ReceiptItem("3", "Banany", 1.2, 5.0, 6.0, is_weight=True),
            ],
            purchased_at="2026-09-07T18:10:00",
            store=store_b,
        ),
    )
    h.save_detail(
        "s2",
        None,
        ParsedReceipt(
            items=[ReceiptItem("4", "Chleb", 3, 4.0, 12.0, discount=-1.0)],
            purchased_at="2026-09-14T18:40:00",
            store=store_b,
        ),
    )
    h.save_detail("s3", None, _receipt(("n:9", "Mleko", 1, 2.5)))
    return h


def test_month_summary_numbers_comparisons_and_history(tmp_path: Path) -> None:
    s = _month(tmp_path).month_summary("2026-09")
    assert s is not None
    assert (s.totals.paid, s.totals.tickets, s.savings, s.coupons) == (50.0, 3, 6.0, 5.0)
    assert (s.prev_paid, s.year_ago_paid) == (20.0, 40.0)
    assert s.accounts == {"osoba-1": (2, 42.0), "osoba-2": (1, 8.0)}
    assert (s.all_time_paid, s.first_no, s.rank, s.months) == (110.0, 3, 1, 3)  # październik się nie liczy
    assert (s.biggest.id, s.weekday, s.hour) == ("s1", 0, 18)  # same poniedziałki
    assert s.store is not None and (s.store.name, s.store.tickets) == ("Sklep B", 2)


def test_month_summary_products(tmp_path: Path) -> None:
    s = _month(tmp_path).month_summary("2026-09")
    assert s is not None
    assert [(p.name, p.value) for p in s.top_spend] == [
        ("Mleko", 12.5),
        ("Chleb", 11.0),
        ("Ser", 10.0),
        ("Banany", 6.0),
    ]
    assert [(p.name, p.value) for p in s.top_quantity] == [("Mleko", 5.0), ("Chleb", 3.0), ("Ser", 1.0)]
    assert [p.name for p in s.new_products] == ["Chleb", "Ser", "Banany"]  # mleko kupione już w 2025
    assert s.best_saving is not None and (s.best_saving.name, s.best_saving.value) == ("Ser", 5.0)


def test_month_summary_empty_month_and_january(tmp_path: Path) -> None:
    h = _month(tmp_path)
    assert h.month_summary("2026-07") is None
    h.upsert_tickets(
        "osoba-1", [_ticket("j1", "2027-01-03", total=5.0), _ticket("d1", "2026-12-30", total=7.0)]
    )
    s = h.month_summary("2027-01")
    assert s is not None and (s.prev_paid, s.year_ago_paid, s.hour) == (7.0, None, None)
    assert s.store is not None and s.store.name == "PL0001"  # bez szczegółów: kod sklepu z listy API


def test_cached_results_follow_new_items_and_merges(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("o1", "2025-11-02"), _ticket("n1", "2026-05-01")])
    h.save_detail("o1", "S", _receipt(("n:2", "Winog.jas.bezp.500g", 1, 9.0)))
    assert [r.art_id for r in h.ranking()] == ["n:2"]
    h.save_detail("n1", "S", _receipt(("222", "Winogrono j.bezp.500", 1, 10.5)))
    assert sorted(r.art_id for r in h.ranking()) == ["222", "n:2"]
    h.set_merges([("n:2", "222")])
    assert [(r.art_id, r.purchases) for r in h.ranking()] == [("222", 2)]


def _seed_categories(h: History) -> None:
    h.upsert_tickets("a", [_ticket("old", "2026-01-01", total=9.0), _ticket("new", "2026-05-01", total=12.0)])
    h.save_detail("old", "S", _receipt(("n:1", "Mydlo", 1, 4.0), ("n:2", "Chleb", 1, 5.0)))
    h.save_detail("new", "S", _receipt(("0001", "mydlo", 1, 4.5), ("0003", "Pieluszki", 1, 7.5)))


def test_categories_follow_bridge_and_manual_wins(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    _seed_categories(h)
    assert list(h.uncategorized()) == ["0001", "0003", "n:2"]  # stary kod „Mydlo” idzie mostem do 0001
    assert h.uncategorized(date(2026, 2, 1)) == {"0003": "Pieluszki"}  # 0001 kupione już w styczniu
    assert h.set_categories([("0001", "drugstore"), ("0003", "kids")], "claude") == 2
    assert h.category_of("0001") == ("drugstore", "claude")
    assert h.category_of("n:2") == ("food", None)  # brak wiersza = spożywcze „do sprawdzenia”
    h.set_categories([("0003", "nonfood")], "manual")
    assert h.set_categories([("0003", "food"), ("n:2", "food")], "ai") == 1  # ręcznej AI nie nadpisuje
    assert h.category_of("0003") == ("nonfood", "manual")
    with pytest.raises(ValueError):
        h.set_categories([("0001", "toys")], "claude")


def test_category_candidates_list_resolved_products(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    _seed_categories(h)
    h.set_categories([("0003", "kids")], "claude")
    by_code = {c["code"]: c for c in h.category_candidates()}
    assert set(by_code) == {"0001", "0003", "n:2"}
    assert by_code["0001"]["purchases"] == 2 and by_code["0001"]["spend"] == 8.5
    assert sorted(by_code["0001"]["names"]) == ["Mydlo", "mydlo"]
    assert (by_code["0003"]["category"], by_code["0003"]["source"]) == ("kids", "claude")
    assert (by_code["n:2"]["category"], by_code["n:2"]["source"]) == ("food", None)


def test_receipts_export_splits_paid_amount_by_category(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets(
        "a",
        [
            _ticket("t1", "2026-05-01", total=20.5),
            _ticket("t2", "2026-05-02", total=7.0),
            _ticket("t3", "2026-05-03", total=3.0),
        ],
    )
    t1 = ParsedReceipt(
        items=[
            ReceiptItem("0001", "Mydlo", 1, 4.0, 4.0, discount=-1.0),
            ReceiptItem("0002", "Chleb", 1, 6.0, 6.0),
            ReceiptItem("0003", "Pieluszki", 1, 10.0, 10.0),
        ],
        deposit_charged=0.5,
    )
    h.save_detail("t1", "S", t1)
    h.save_detail("t2", "S", _receipt(("0001", "Mydlo", 1, 7.0)))
    h.set_categories([("0001", "drugstore"), ("0003", "kids")], "claude")
    out = {r["id"]: r for r in h.receipts_export()}
    # różnica do zapłaconej (kaucja 0,50 i reszta, razem 1,50) trafia do spożywczych; suma części = zapłacono
    assert out["t1"]["parts"] == {"drugstore": 3.0, "food": 7.5, "kids": 10.0}
    new = {"country": "PL", "currency": "PLN", "paid_orig": None, "fx_rate": 1.0, "chain": "lidl"}
    assert out["t1"] | {"parts": None} == new | {
        "id": "t1", "account": "a", "day": "2026-05-01", "purchased_at": None, "paid": 20.5,
        "payment": None, "url_path": "/paragony/t1", "parts": None,
    }  # fmt: skip
    assert out["t2"]["parts"] == {"drugstore": 7.0}
    assert out["t3"]["parts"] == {"food": 3.0}  # bez pozycji


def test_merge_moves_category_to_new_code_and_receipt_keeps_own_code(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("old", "2026-01-01", total=5.0)])
    h.save_detail("old", "S", _receipt(("n:2", "Krem", 1, 5.0)))
    h.set_categories([("n:2", "drugstore")], "manual")
    h.set_merges([("n:2", "0007")])
    assert h.category_of("0007") == ("drugstore", "manual")
    h.set_merges([])  # cofnięcie połączenia: kod paragonu nadal ma swoją kategorię
    assert h.receipt_parts("old") == {"drugstore": 5.0}


def _seed_mixed(h: History) -> None:
    h.upsert_tickets("a", [_ticket("t1", "2026-01-05"), _ticket("t2", "2026-02-10")])
    h.save_detail(
        "t1",
        "S",
        ParsedReceipt(
            items=[
                ReceiptItem("1", "Produkt A", 2, 3.0, 6.0),
                ReceiptItem("2", "Produkt W", 0.5, 10.0, 5.0, is_weight=True),
            ],
            deposit_charged=1.5,
            deposit_refunded=0.5,
        ),
    )
    h.save_detail(
        "t2",
        "S",
        ParsedReceipt(
            items=[ReceiptItem("2", "Produkt W", 1.25, 10.0, 12.5, is_weight=True)],
            deposit_charged=2.0,
        ),
    )


def test_spend_series_separates_pieces_from_kilograms(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    _seed_mixed(h)
    series = h.spend_series(date(2026, 1, 1), date(2026, 2, 28), "month")
    assert [(b.quantity, b.weight, b.spend) for b in series] == [(2.0, 0.5, 11.0), (0.0, 1.25, 12.5)]
    weighed = h.spend_series(date(2026, 1, 1), date(2026, 2, 28), "month", art_id="2")
    assert [(b.quantity, b.weight, b.purchases) for b in weighed] == [(0.0, 0.5, 1), (0.0, 1.25, 1)]


def test_spend_series_deposits_per_bucket_for_whole_household_only(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    _seed_mixed(h)
    series = h.spend_series(date(2026, 1, 1), date(2026, 3, 31), "month")
    assert [(b.charged, b.refunded) for b in series] == [(1.5, 0.5), (2.0, 0.0), (0.0, 0.0)]
    filtered = h.spend_series(date(2026, 1, 1), date(2026, 3, 31), "month", art_id="2")
    assert all((b.charged, b.refunded) == (0.0, 0.0) for b in filtered)


def test_spend_series_splits_weight_and_piece_purchases(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("t1", "2026-01-05"), _ticket("t2", "2026-01-12")])
    h.save_detail(
        "t1", "S", ParsedReceipt(items=[ReceiptItem("1", "Produkt M", 1.5, 6.0, 9.0, is_weight=True)])
    )
    h.save_detail(
        "t2",
        "S",
        ParsedReceipt(
            items=[
                ReceiptItem("1", "Produkt M", 2.0, 2.0, 4.0),
                ReceiptItem("1", "Produkt M", 0.5, 6.0, 3.0, is_weight=True),
            ]
        ),
    )
    (b,) = h.spend_series(date(2026, 1, 1), date(2026, 1, 31), "month", "1")
    assert (b.spend, b.weight_spend, b.purchases, b.weight_purchases, b.piece_purchases) == (
        16.0,
        12.0,
        2,
        2,
        1,
    )


def _foreign(tid: str, day: str, total: float, currency: object = "CZK") -> dict[str, Any]:
    return {**_ticket(tid, day, total=total, savings=10.0), "currency": currency}


def test_migrate_v5_adds_columns_and_keeps_a_backup(tmp_path: Path) -> None:
    import sqlite3

    path = tmp_path / "h.db"
    h = History(path)
    h.upsert_tickets("a", [_ticket("t1", "2026-01-01", total=12.5)])
    del h
    db = sqlite3.connect(path)
    for col in ("country", "currency", "total_orig", "fx_rate"):
        db.execute(f"ALTER TABLE tickets DROP COLUMN {col}")
    db.execute("DROP TABLE fx_rates")
    db.execute("DROP TABLE foreign_items")
    db.execute("PRAGMA user_version = 5")
    db.commit()
    db.close()

    h = History(path)
    assert (tmp_path / "h.db.pre-countries").exists()
    row = h._db.execute("SELECT total, country, currency, total_orig, fx_rate FROM tickets").fetchone()
    assert row == (12.5, "PL", "PLN", None, 1.0)
    assert h._db.execute("PRAGMA user_version").fetchone()[0] == 18
    old = sqlite3.connect(tmp_path / "h.db.pre-countries")
    assert old.execute("SELECT total FROM tickets").fetchall() == [(12.5,)]
    old.close()


def test_migrate_v6_adds_country_pairs_and_keeps_a_backup(tmp_path: Path) -> None:
    import sqlite3

    path = tmp_path / "h.db"
    h = History(path)
    h.upsert_tickets("a", [_ticket("t1", "2026-01-01", total=12.5)])
    del h
    db = sqlite3.connect(path)
    db.execute("DROP TABLE country_pairs")
    db.execute("PRAGMA user_version = 6")
    db.commit()
    db.close()

    h = History(path)
    assert h._db.execute("PRAGMA user_version").fetchone()[0] == 18
    assert h._db.execute("SELECT COUNT(*) FROM country_pairs").fetchone()[0] == 0
    old = sqlite3.connect(tmp_path / "h.db.pre-countries-pairs")
    assert old.execute("SELECT total FROM tickets").fetchall() == [(12.5,)]
    old.close()


def test_fresh_database_has_no_backup(tmp_path: Path) -> None:
    History(tmp_path / "h.db")
    assert not (tmp_path / "h.db.pre-countries").exists()
    assert not (tmp_path / "h.db.pre-countries-pairs").exists()


def test_foreign_upsert_converts_to_pln_and_skips_missing_rate(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    rates = {("CZK", "2026-05-04"): 0.2}
    fx = lambda code, day: rates.get((code, day))  # noqa: E731
    batch = [_foreign("c1", "2026-05-04", 100.0), _foreign("c2", "2026-05-05", 50.0)]
    assert h.upsert_tickets("a", batch, "CZ", fx) == 1
    row = h._db.execute(
        "SELECT total, savings, total_orig, currency, fx_rate, country FROM tickets"
    ).fetchall()
    assert row == [(20.0, 2.0, 100.0, "CZK", 0.2, "CZ")]
    assert h.pending_details("a") == []  # szczegóły zagranicy poza K1


def test_foreign_upsert_duplicate_between_offsets_is_one_row(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    fx = lambda code, day: 0.2  # noqa: E731
    assert h.upsert_tickets("a", [_foreign("c1", "2026-05-04", 100.0)], "CZ", fx) == 1
    assert h.upsert_tickets("a", [_foreign("c1", "2026-05-04", 100.0)], "CZ", fx) == 0
    assert h.ticket_count() == 1


def test_foreign_upsert_requires_fx(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    with pytest.raises(ValueError):
        h.upsert_tickets("a", [_foreign("c1", "2026-05-04", 1.0)], "CZ")


def _mixed(tmp_path: Path) -> History:
    """Dwa polskie paragony (z pozycjami) i dwa czeskie (bez pozycji, 1 CZK = 0,2 zł)."""
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("p1", "2026-05-04", total=10.0), _ticket("p2", "2026-05-05", total=20.0)])
    h.save_detail("p1", None, _receipt(("1", "Mleko", 1, 10.0)))
    h.save_detail("p2", None, _receipt(("1", "Mleko", 2, 10.0)))
    cz = {"storeCode": "CZ0001", "date": "2026-05-06T22:15:00+00:00"}
    h.upsert_tickets(
        "a",
        [{**_foreign("c1", "2026-05-06", 875.0), **cz}, {**_foreign("c2", "2026-05-07", 100.0), **cz}],
        "CZ",
        lambda code, day: 0.2,
    )
    return h


def test_foreign_tickets_are_listed_with_country_and_original(tmp_path: Path) -> None:
    from lidl.history import ReceiptFilter

    h = _mixed(tmp_path)
    found, total = h.tickets(ReceiptFilter(), 10)
    assert total == 4
    c1 = next(t for t in found if t.id == "c1")
    assert (c1.country, c1.currency, c1.total_orig, c1.total) == ("CZ", "CZK", 875.0, 175.0)
    p1 = next(t for t in found if t.id == "p1")
    assert (p1.country, p1.currency, p1.total_orig) == ("PL", "PLN", None)
    only, n = h.tickets(ReceiptFilter(country="CZ"), 10)
    assert n == 2 and {t.id for t in only} == {"c1", "c2"}
    assert h.countries() == {"CZ"}
    assert h.ticket_months(ReceiptFilter()) == {"2026-05": (4, 225.0)}
    assert h.ticket("c1").ticket.country == "CZ"  # type: ignore[union-attr]


def test_rhythm_stores_and_savings_ignore_foreign(tmp_path: Path) -> None:
    h = _mixed(tmp_path)
    assert h.rhythm().tickets == 2
    assert [s.code for s in h.stores()] == ["PL0001"]
    assert h.stores_without_geo() == {"PL0001"}
    assert h.savings_kpi(date(2026, 6, 1)).tickets == 2
    assert h.savings_breakdown().spend_total == 30.0


def test_month_summary_reports_abroad_total_and_countries(tmp_path: Path) -> None:
    s = _mixed(tmp_path).month_summary("2026-05")
    assert s is not None
    assert (s.abroad_total, s.abroad_countries, s.totals.tickets, s.totals.paid) == (195.0, ("CZ",), 4, 225.0)
    pl = History(tmp_path / "pl.db")
    pl.upsert_tickets("a", [_ticket("p1", "2026-05-04")])
    s2 = pl.month_summary("2026-05")
    assert s2 is not None and (s2.abroad_total, s2.abroad_countries) == (0.0, ())


def test_main_store_ignores_foreign_stores(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("p1", "2026-05-04")])
    cz = {"storeCode": "CZ0001", "date": "2026-05-06T22:15:00+00:00"}
    h.upsert_tickets(
        "a", [{**_foreign(f"c{i}", "2026-05-06", 100.0), **cz} for i in range(3)], "CZ", lambda c, d: 0.2
    )
    with h._db:  # `store_code` zapisuje dopiero szczegół paragonu
        h._db.execute("UPDATE tickets SET store_code = 'PL0001' WHERE country = 'PL'")
        h._db.execute("UPDATE tickets SET store_code = 'CZ0001' WHERE country = 'CZ'")
    assert h.main_store(date(2026, 6, 1)) == "PL0001"


# --- K2: szczegóły zagranicznych paragonów ---


def _foreign_ticket(h: History, tid: str = "cz-1", total_orig: float = 100.0) -> None:
    h.upsert_tickets(
        "a",
        [{"id": tid, "date": "2026-05-04T10:00:00+00:00", "totalAmount": total_orig, "currency": "CZK"}],
        country="CZ",
        fx=lambda cur, day: 0.2,
    )


def _foreign_receipt(*totals: float) -> ParsedReceipt:
    return ParsedReceipt(
        items=[ReceiptItem(f"{n}", f"Pozycja {n}", 1, t, t) for n, t in enumerate(totals, start=1)]
    )


def test_foreign_detail_goes_to_foreign_items_with_country_prefix(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("pl-1", "2026-05-01")])
    _foreign_ticket(h)
    assert h.pending_foreign_details("a", ("CZ",)) == [("cz-1", "CZ")]
    assert h.pending_details("a") == ["pl-1"]  # lista PL bez zmian
    receipt = _foreign_receipt(60.0, 40.0)
    receipt.items.append(ReceiptItem("", "Banány", 0.4, 40.0, 16.0, is_weight=True))
    receipt.items[0].discount = -16.0
    assert h.save_detail("cz-1", None, receipt, country="CZ") is True
    rows = h._db.execute("SELECT art_id, total FROM foreign_items WHERE ticket_id = 'cz-1' ORDER BY line")
    assert rows.fetchall() == [("CZ:1", 60.0), ("CZ:2", 40.0), ("CZ:", 16.0)]
    assert h._db.execute("SELECT COUNT(*) FROM items WHERE ticket_id = 'cz-1'").fetchone()[0] == 0
    assert h.ticket_row("cz-1")["detail_version"] == FOREIGN_PARSER_VERSION
    assert h.pending_foreign_details("a", ("CZ",)) == []


def test_foreign_sum_mismatch_is_unparsed_and_stores_no_items(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    _foreign_ticket(h)
    assert h.save_detail("cz-1", None, _foreign_receipt(60.0, 39.0), country="CZ") is False
    assert h.ticket_row("cz-1")["parsed"] == 0
    assert h._db.execute("SELECT COUNT(*) FROM foreign_items").fetchone()[0] == 0
    assert (
        h.save_detail("cz-1", None, _foreign_receipt(60.0, 40.005), country="CZ") is True
    )  # tolerancja 0,01


def test_foreign_sum_mismatch_stores_no_items_even_when_ticket_listed_zero_articles(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    _foreign_ticket(h)
    h._db.execute("UPDATE tickets SET articles = 0 WHERE id = 'cz-1'")
    assert h.save_detail("cz-1", None, _foreign_receipt(60.0, 39.0), country="CZ") is False
    assert h.ticket_row("cz-1")["parsed"] == 0
    assert h._db.execute("SELECT COUNT(*) FROM foreign_items").fetchone()[0] == 0


def test_foreign_reparse_replaces_old_items(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    _foreign_ticket(h)
    h.save_detail("cz-1", None, _foreign_receipt(60.0, 40.0), country="CZ")
    h.save_detail("cz-1", None, _foreign_receipt(100.0), country="CZ")
    assert h._db.execute("SELECT COUNT(*) FROM foreign_items").fetchone()[0] == 1
    h.save_detail("cz-1", None, _foreign_receipt(1.0), country="CZ")  # niezgodne: stare pozycje znikają
    assert h._db.execute("SELECT COUNT(*) FROM foreign_items").fetchone()[0] == 0


def test_foreign_ticket_shows_its_items_in_detail_and_list(tmp_path: Path) -> None:
    from lidl.history import ReceiptFilter

    h = History(tmp_path / "h.db")
    _foreign_ticket(h)  # 100 CZK, 1 CZK = 0,2 zł
    receipt = _foreign_receipt(60.0, 40.0)
    receipt.items[0].discount = -10.0
    receipt.items.append(ReceiptItem("", "Banány", 1, 10.0, 10.0))
    assert h.save_detail("cz-1", None, receipt, country="CZ") is True
    d = h.ticket("cz-1")
    assert d is not None
    assert [(x.product, x.name, x.total, x.discount) for x in d.lines] == [
        ("CZ:1", "Pozycja 1", 60.0, -10.0),
        ("CZ:2", "Pozycja 2", 40.0, 0.0),
        ("CZ:", "Banány", 10.0, 0.0),
    ]
    listed = h.tickets(ReceiptFilter(), 10)[0][0]
    assert (listed.items, listed.savings, listed.status) == (3, 2.0, "ok")  # 10 CZK × 0,2 = 2 zł


def test_foreign_items_are_invisible_to_polish_views(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("pl-1", "2026-05-01")])
    h.save_detail("pl-1", "S", _receipt(("1", "Produkt A", 1, 5.0)))
    before = (h.ranking(), h.price_overview(date(2026, 10, 8)))
    _foreign_ticket(h)
    h.save_detail("cz-1", None, _foreign_receipt(100.0), country="CZ")
    assert (h.ranking(), h.price_overview(date(2026, 10, 8))) == before
    assert [r.art_id for r in h.ranking()] == ["1"]
    assert h.reparse(lambda d: ParsedReceipt()) == 0  # reparse PL nie rusza zagranicznych


def test_v2_database_migrates_to_current_schema_keeping_data(tmp_path: Path) -> None:
    import sqlite3

    from lidl.history import SCHEMA_VERSION

    path = tmp_path / "h.db"
    db = sqlite3.connect(path)
    db.executescript(
        """
        CREATE TABLE tickets (id TEXT PRIMARY KEY, account TEXT NOT NULL, day TEXT NOT NULL,
            total REAL NOT NULL, savings REAL NOT NULL, coupons_used INTEGER NOT NULL, store TEXT,
            detail_fetched INTEGER NOT NULL DEFAULT 0, articles INTEGER NOT NULL DEFAULT -1,
            parsed INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE items (ticket_id TEXT NOT NULL, line INTEGER NOT NULL, art_id TEXT NOT NULL,
            name TEXT NOT NULL, quantity REAL NOT NULL, unit_price REAL NOT NULL, total REAL NOT NULL,
            discount REAL NOT NULL, coupon REAL NOT NULL DEFAULT 0, PRIMARY KEY (ticket_id, line));
        INSERT INTO tickets VALUES ('t1', 'a', '2026-01-01', 10, 0, 0, 'S', 1, 1, 1);
        INSERT INTO items VALUES ('t1', 0, '1', 'A', 1, 5, 5, 0, 0);
        PRAGMA user_version = 2;
        """
    )
    db.commit()
    db.close()

    h = History(path)
    assert h._db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 18
    assert (tmp_path / "h.db.pre-countries").exists()
    cols = {r[1] for r in h._db.execute("PRAGMA table_info(tickets)")}
    assert {"country", "currency", "total_orig", "fx_rate"} <= cols
    tables = {r[0] for r in h._db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"fx_rates", "foreign_items"} <= tables
    assert h._db.execute("SELECT total, country, currency FROM tickets").fetchone() == (10, "PL", "PLN")
    assert [r.art_id for r in h.ranking()] == ["1"]


def test_pending_foreign_details_filters_by_countries(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    fx = lambda cur, day: 0.2  # noqa: E731
    h.upsert_tickets("a", [_foreign("cz-1", "2026-05-04", 100.0)], "CZ", fx)
    h.upsert_tickets("a", [_foreign("it-1", "2026-05-05", 50.0, "EUR")], "IT", fx)
    h.upsert_tickets("a", [_ticket("pl-1", "2026-05-06")])
    assert h.pending_foreign_details("a", ("CZ",)) == [("cz-1", "CZ")]
    assert h.pending_foreign_details("a", ("CZ", "IT", "PL")) == [("it-1", "IT"), ("cz-1", "CZ")]
    assert h.pending_foreign_details("a", ("PL",)) == []
    assert h.pending_foreign_details("a", ()) == []


def test_pair_lines_only_approved_pairs(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("pl", "2026-01-01")])
    h.save_detail("pl", "S", _receipt(("1", "Mleko 1 l", 1, 4.0)))
    for tid, day in (("c1", "2026-02-01"),):  # kolumna `fx_rate` jest NOT NULL: bilet bez kursu nie powstaje
        h.upsert_tickets(
            "a", [{**_ticket(tid, day, total=90.0), "currency": "CZK"}], country="CZ", fx=lambda cur, d: 0.2
        )
        h.save_detail(
            tid,
            None,
            ParsedReceipt(
                items=[
                    ReceiptItem("1", "Mléko 1 l", 2, 10.0, 20.0),
                    ReceiptItem("2", "Sýr 200 g", 1, 30.0, 30.0),
                    ReceiptItem("3", "Máslo 250 g", 1, 40.0, 40.0),
                ]
            ),
            country="CZ",
        )
    h.pair_propose("CZ", "mléko", [])
    h.pair_decide("CZ", "mléko", "approved", "1")
    h.pair_propose("CZ", "sýr", [])  # proposed: pomijany
    h.pair_propose("CZ", "máslo", [])
    h.pair_decide("CZ", "máslo", "rejected")
    lines = h.pair_lines()
    assert [
        (x.country, x.foreign_name, x.pl_art_id, x.day, x.quantity, x.unit_price, x.fx_rate) for x in lines
    ] == [("CZ", "mléko", "1", date(2026, 2, 1), 2, 10.0, 0.2)]
    assert h.foreign_line_counts() == {"CZ": 3}
    prices = h.pl_price_history({"1"})
    assert [(p.art_id, p.day, p.price, p.qty, p.is_weight) for p in prices] == [
        ("1", date(2026, 1, 1), 4.0, 1, False)
    ]
    assert h.pl_price_history({"zzz"}) == []


def test_migrate_v7_adds_chain_and_keeps_a_backup(tmp_path: Path) -> None:
    import sqlite3

    path = tmp_path / "h.db"
    h = History(path)
    h.upsert_tickets("a", [_ticket("t1", "2026-01-01", total=12.5)])
    del h
    db = sqlite3.connect(path)
    db.execute("ALTER TABLE tickets DROP COLUMN chain")
    db.execute("PRAGMA user_version = 7")
    db.commit()
    db.close()

    h = History(path)
    assert h._db.execute("PRAGMA user_version").fetchone()[0] == 18
    assert h._db.execute("SELECT total, chain FROM tickets").fetchall() == [(12.5, "lidl")]
    old = sqlite3.connect(path.with_name("h.db.pre-biedronka"))
    assert old.execute("SELECT total FROM tickets").fetchall() == [(12.5,)]
    assert "chain" not in {r[1] for r in old.execute("PRAGMA table_info(tickets)")}
    old.close()


def test_fresh_database_has_chain_column_and_no_biedronka_backup(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    assert "chain" in {r[1] for r in h._db.execute("PRAGMA table_info(tickets)")}
    assert not (tmp_path / "h.db.pre-biedronka").exists()


def test_upsert_tickets_stores_chain_and_conflict_keeps_it(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("b:1", "2026-01-01")], chain="biedronka")
    h.upsert_tickets("a", [_ticket("b:1", "2026-01-01", articles=3)])
    h.upsert_tickets("a", [_ticket("t1", "2026-01-02")])
    rows = dict(h._db.execute("SELECT id, chain FROM tickets").fetchall())
    assert rows == {"b:1": "biedronka", "t1": "lidl"}


def _two_chains(tmp_path: Path) -> History:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("t1", "2026-09-05", total=10.0), _ticket("t2", "2025-09-05", total=5.0)])
    h.upsert_tickets("a", [_ticket("b1", "2026-09-06", total=20.0)], chain="biedronka")
    h.save_detail("t1", "Sklep X", _receipt(("1", "Mleko", 1, 2.0)))
    h.save_detail("b1", "Sklep Y", _receipt(("1", "Mleko", 1, 3.0), ("2", "Ser", 1, 9.0)))
    return h


def test_receipt_filter_chain_limits_tickets_months_and_stores(tmp_path: Path) -> None:
    h = _two_chains(tmp_path)
    assert {t.id for t in h.tickets(ReceiptFilter(), 10)[0]} == {"t1", "t2", "b1"}
    found, total = h.tickets(ReceiptFilter(chain="biedronka"), 10)
    assert [(t.id, t.chain) for t in found] == [("b1", "biedronka")] and total == 1
    assert h.tickets(ReceiptFilter(chain="lidl"), 10)[0][0].chain == "lidl"
    assert h.ticket_months(ReceiptFilter(chain="lidl")) == {"2026-09": (1, 10.0), "2025-09": (1, 5.0)}
    assert h.ticket_months(ReceiptFilter(chain="biedronka")) == {"2026-09": (1, 20.0)}
    assert [s.paid for s in h.stores(ReceiptFilter(chain="biedronka"))] == [20.0]
    assert sum(s.paid for s in h.stores(ReceiptFilter(chain="lidl"))) == 15.0


def test_price_rows_per_chain_and_cache_keys_do_not_mix(tmp_path: Path) -> None:
    h = _two_chains(tmp_path)
    assert len(h._price_rows()) == 3
    assert len(h._price_rows("lidl")) == 1
    assert [r[3] for r in h._price_rows("biedronka")] == [3.0, 9.0]
    assert len(h._price_rows()) == 3  # po wywołaniach z filtrem
    today = date(2026, 10, 1)
    assert h.price_overview(today, "biedronka") is not h.price_overview(today, "lidl")
    assert h.price_overview(today, "lidl") is h.price_overview(today, "lidl")
    assert h.shrinkflation(today, "biedronka") == [] and h.shrinkflation(today) == []


def test_month_summary_chain_and_month_chain_totals(tmp_path: Path) -> None:
    h = _two_chains(tmp_path)
    both, lidl, bied = (
        h.month_summary("2026-09"),
        h.month_summary("2026-09", "lidl"),
        h.month_summary("2026-09", "biedronka"),
    )
    assert both and lidl and bied
    assert (both.totals.tickets, lidl.totals.tickets, bied.totals.tickets) == (2, 1, 1)
    assert lidl.rank == 1 and lidl.months == 2 and bied.months == 1
    assert h.month_summary("2025-09", "biedronka") is None
    assert h.month_chain_totals("2026-09") == {"lidl": (1, 10.0), "biedronka": (1, 20.0)}
    assert h.month_chain_totals("2027-01") == {}


def test_has_chains_and_receipts_export_chain(tmp_path: Path) -> None:
    h = _two_chains(tmp_path)
    assert h.has_chains() == {"lidl", "biedronka"}
    assert {r["id"]: r["chain"] for r in h.receipts_export()} == {
        "t1": "lidl", "t2": "lidl", "b1": "biedronka",
    }  # fmt: skip


def test_has_chains_sees_new_chain_before_details(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [{"id": "t1", "date": "2026-10-01T10:00:00+00:00"}], chain="lidl")
    assert h.has_chains() == {"lidl"}
    h.upsert_tickets("b", [{"id": "b:1", "date": "2026-10-02T10:00:00+00:00"}], chain="biedronka")
    assert h.has_chains() == {"lidl", "biedronka"}  # bez szczegółów (revision się nie zmienia)


def test_migrate_v8_to_v9_adds_chain_pairs_with_backup(tmp_path: Path) -> None:
    import sqlite3

    path = tmp_path / "h.db"
    h = History(path)
    h.upsert_tickets("a", [_ticket("t1", "2026-01-01", total=12.5)])
    del h
    db = sqlite3.connect(path)
    db.execute("DROP TABLE chain_pairs")
    db.execute("PRAGMA user_version = 8")
    db.commit()
    db.close()

    h = History(path)
    assert h._db.execute("PRAGMA user_version").fetchone()[0] == 18
    assert h._db.execute("SELECT COUNT(*) FROM chain_pairs").fetchone()[0] == 0
    old = sqlite3.connect(path.with_name("h.db.pre-chain-pairs"))
    assert old.execute("SELECT total FROM tickets").fetchall() == [(12.5,)]
    assert not old.execute("SELECT 1 FROM sqlite_master WHERE name = 'chain_pairs'").fetchone()
    old.close()


def test_chain_catalog_is_per_chain(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("t1", "2026-10-01")])
    h.save_detail("t1", "S", _receipt(("1", "Mleko 1l", 1, 4.0)))
    h.upsert_tickets("a", [_ticket("b1", "2026-10-02")], chain="biedronka")
    h.save_detail("b1", "B", _receipt(("b:9", "Mleko 1l B", 1, 3.0)))
    assert [c.art_id for c in h.chain_catalog("lidl")] == ["1"]
    assert [c.art_id for c in h.chain_catalog("biedronka")] == ["b:9"]
    assert {c.art_id for c in h.pl_catalog()} == {"1", "b:9"}  # pl_catalog bez zmian


def test_migration_v12_makes_biedronka_item_discounts_negative_and_keeps_a_backup(tmp_path: Path) -> None:
    path = tmp_path / "h.db"
    h = History(path)
    h.upsert_tickets(
        "a",
        [{"id": "b1", "date": "2026-01-02T10:00:00+00:00", "totalAmount": 5.0, "storeCode": "7001"}],
        chain="biedronka",
    )
    h.upsert_tickets(
        "a", [{"id": "l1", "date": "2026-01-02T10:00:00+00:00", "totalAmount": 5.0, "storeCode": "PL0001"}]
    )
    with h._db:
        h._db.executemany(
            "INSERT INTO items (ticket_id, line, art_id, name, quantity, unit_price, total, discount)"
            " VALUES (?, 1, 'x', 'X', 1, 3, 3, ?)",
            [("b1", 1.0), ("l1", -2.0)],
        )
        h._db.execute("PRAGMA user_version = 11")
    h2 = History(path)
    assert dict(h2._db.execute("SELECT ticket_id, discount FROM items")) == {"b1": -1.0, "l1": -2.0}
    assert (tmp_path / "h.db.pre-bdr-discount").exists()
    assert History(path)._db.execute("SELECT discount FROM items WHERE ticket_id = 'b1'").fetchone() == (
        -1.0,
    )


def test_migrate_v12_to_v13_adds_shelf_prices_and_settings_with_backup(tmp_path: Path) -> None:
    import sqlite3

    path = tmp_path / "h.db"
    h = History(path)
    h.upsert_tickets("a", [_ticket("t1", "2026-01-01", total=12.5)])
    del h
    db = sqlite3.connect(path)
    db.execute("DROP TABLE shelf_prices")
    db.execute("DROP TABLE settings")
    db.execute("PRAGMA user_version = 12")
    db.commit()
    db.close()

    h = History(path)
    assert h._db.execute("PRAGMA user_version").fetchone()[0] == 18
    assert h._db.execute("SELECT COUNT(*) FROM shelf_prices").fetchone()[0] == 0
    assert h._db.execute("SELECT COUNT(*) FROM settings").fetchone()[0] == 0
    old = sqlite3.connect(path.with_name("h.db.pre-shelf"))
    assert old.execute("SELECT total FROM tickets").fetchall() == [(12.5,)]
    old.close()


def test_settings_round_trip(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    assert h.get_setting("biedronka_store") is None
    h.set_setting("biedronka_store", "0001")
    h.set_setting("biedronka_store", "1234")
    assert h.get_setting("biedronka_store") == "1234"


def test_shelf_replace_upserts_and_lists_per_store(tmp_path: Path) -> None:
    from dataclasses import replace

    from lidl.history import ShelfPrice

    h = History(tmp_path / "h.db")
    row = ShelfPrice("0001", "5900000000001", 7.49, 12.99, 9.99, "od 16.11 do 22.11", None, False, True, "t1")
    h.shelf_replace("0001", [row])
    h.shelf_replace("0001", [replace(row, price=6.99, fetched_at="t2")])
    h.shelf_replace("1111", [replace(row, store="1111")])
    rows = h.shelf_list("0001")
    assert len(rows) == 1
    assert rows[0].price == 6.99 and rows[0].fetched_at == "t2" and rows[0].is_promotion is True
    assert rows[0].card_only is False and rows[0].omnibus == 9.99
    assert {r.store for r in h.shelf_list()} == {"0001", "1111"}


def test_migrate_v13_to_v14_adds_stock_column_with_backup(tmp_path: Path) -> None:
    import sqlite3

    from lidl.history import ShelfPrice

    path = tmp_path / "h.db"
    h = History(path)
    h.upsert_tickets("a", [_ticket("t1", "2026-01-01", total=12.5)])
    row = ShelfPrice("0001", "5900000000001", 7.49, None, None, None, None, False, False, "t1")
    h.shelf_replace("0001", [row])
    del h
    db = sqlite3.connect(path)
    db.execute("ALTER TABLE shelf_prices DROP COLUMN stock")
    db.execute("PRAGMA user_version = 13")
    db.commit()
    db.close()

    h = History(path)
    assert h._db.execute("PRAGMA user_version").fetchone()[0] == 18
    assert "stock" in {r[1] for r in h._db.execute("PRAGMA table_info(shelf_prices)")}
    rows = h.shelf_list("0001")
    assert [(r.ean, r.price, r.stock) for r in rows] == [("5900000000001", 7.49, None)]
    old = sqlite3.connect(path.with_name("h.db.pre-stock"))
    assert old.execute("SELECT total FROM tickets").fetchall() == [(12.5,)]
    old.close()


def test_shelf_replace_round_trips_stock(tmp_path: Path) -> None:
    from dataclasses import replace

    from lidl.history import ShelfPrice

    h = History(tmp_path / "h.db")
    row = ShelfPrice("0001", "5900000000001", None, None, None, None, None, False, False, "t1", "no")
    h.shelf_replace("0001", [row])
    assert h.shelf_list("0001")[0].stock == "no"
    h.shelf_replace("0001", [replace(row, stock="low", fetched_at="t2")])
    assert h.shelf_list("0001")[0].stock == "low"


def test_product_names_newest_name_per_code_and_missing_skipped(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.upsert_tickets("a", [_ticket("t1", "2026-01-01"), _ticket("t2", "2026-02-01")])
    h.save_detail("t1", "Sklep X", _receipt(("1", "Stara nazwa", 1, 5.0), ("2", "Druga", 1, 3.0)))
    h.save_detail("t2", "Sklep X", _receipt(("1", "Nowa nazwa", 1, 5.0)))
    assert h.product_names(["1", "3"]) == {"1": "Nowa nazwa"}  # najnowsza nazwa; brak kodu pominięty
    assert h.product_names([]) == {}
    assert h.product_names(["1"]) == {"1": h.product_name("1")}


def test_coupons_active_skips_expired_and_archived(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    from lidl.coupons import Coupon

    def _c(pid: str, title: str, end: int) -> Coupon:
        return Coupon(
            coupon_id=f"c{pid}",
            promotion_id=pid,
            section="",
            title=title,
            discount="-2 zł",
            valid_from=datetime(2026, 1, 1, tzinfo=UTC),
            valid_to=datetime(end, 1, 1, tzinfo=UTC),
            article_ids=(),
            activated=False,
        )

    h = History(tmp_path / "h.db")
    h.save_coupons("a", [_c("1", "Masło", 2099), _c("2", "Mleko", 2020), _c("3", "Chleb", 2099)], "t1")
    h.save_coupons("a", [_c("1", "Masło", 2099), _c("2", "Mleko", 2020)], "t2")  # „Chleb” zarchiwizowany
    got = h.coupons_active(date(2026, 11, 21))
    assert [t for t, _v in got] == ["Masło"]
    assert got[0][1] == "2099-01-01"


def test_migrate_v14_to_v15_adds_chain_to_store_geo_with_backup(tmp_path: Path) -> None:
    import sqlite3

    path = tmp_path / "h.db"
    h = History(path)
    h.upsert_tickets("a", [_ticket("t1", "2026-01-01")])
    h.upsert_tickets("b", [_ticket("b1", "2026-01-02")], chain="biedronka")
    h._db.execute("UPDATE tickets SET store_code = '7001' WHERE id = 'b1'")
    h._db.commit()
    del h
    db = sqlite3.connect(path)
    db.execute("DROP TABLE store_geo")
    db.execute("CREATE TABLE store_geo (code TEXT PRIMARY KEY, lat REAL, lon REAL)")
    db.executemany(
        "INSERT INTO store_geo VALUES (?, ?, ?)",
        [("PL0001", 51.1, 17.0), ("7001", 52.2, 18.0), ("9999", None, None)],
    )
    db.execute("PRAGMA user_version = 14")
    db.commit()
    db.close()

    h = History(path)
    assert h._db.execute("PRAGMA user_version").fetchone()[0] == 18
    assert h._db.execute("SELECT chain, code, lat, lon FROM store_geo ORDER BY code").fetchall() == [
        ("biedronka", "7001", 52.2, 18.0),
        ("lidl", "9999", None, None),  # kod bez paragonu Biedronki → Lidl
        ("lidl", "PL0001", 51.1, 17.0),
    ]
    old = sqlite3.connect(path.with_name("h.db.pre-geo-chain"))
    assert old.execute("SELECT code FROM store_geo ORDER BY code").fetchall() == [
        ("7001",),
        ("9999",),
        ("PL0001",),
    ]
    old.close()


def test_store_geo_same_code_in_two_chains_does_not_collide(tmp_path: Path) -> None:
    h = History(tmp_path / "h.db")
    h.save_store_geo([("1234", 51.0, 17.0)])
    h.save_store_geo([("1234", 52.0, 18.0)], chain="biedronka")
    assert h._store_geo("lidl") == {"1234": (51.0, 17.0)}
    assert h._store_geo("biedronka") == {"1234": (52.0, 18.0)}


def test_v18_queues_only_kaufland_receipts_for_refetch(tmp_path: Path) -> None:
    path = tmp_path / "h.db"
    h = History(path)
    h.upsert_tickets("a", [_ticket("l1", "2026-01-01")])
    h.upsert_tickets("k", [_ticket("k:1", "2026-01-02")], chain="kaufland")
    h._db.execute("UPDATE tickets SET detail_fetched = 1, detail_version = 3")
    h._db.execute("PRAGMA user_version = 17")
    h._db.commit()
    del h

    h = History(path)
    assert h.pending_details("k") == ["k:1"]
    assert h.pending_details("a") == []
    assert (tmp_path / "h.db.pre-kaufland-dept").is_file()
