from __future__ import annotations

import json

from kaufland_data import printed, receipt

from lidl.receipt_kaufland import parse_kaufland, sanitize_kaufland


def test_pieces_weights_discounts_and_envelope() -> None:
    p = parse_kaufland(receipt())
    milk, cheese, tomato = p.items
    assert (milk.art_id, milk.quantity, milk.unit_price, milk.total, milk.discount) == (
        "k:5900000000017", 2.0, 3.49, 6.98, -1.0,
    )  # fmt: skip
    assert milk.promo == "Cena z kartą" and not milk.is_weight
    assert (cheese.art_id, cheese.quantity, cheese.total, cheese.discount) == (
        "k:ser testowy kg", 1.25, 10.0, -1.2,
    )  # fmt: skip
    assert cheese.is_weight and cheese.unit_price == 8.0
    # waga z linii pod nazwą; bez rabatu nie ma opisu promocji
    assert (tomato.quantity, tomato.total, tomato.discount, tomato.promo) == (0.5, 12.5, 0.0, "")
    assert p.deposit_charged == 0.5 and p.deposit_refunded == 0 and p.deposit == 0.5
    assert p.purchased_at == "2026-03-04T17:05:09"
    assert p.store == {
        "code": "k:XX0001",
        "name": "Kaufland Miasto A",
        "address": "ul. Przykładowa 1",
        "postal": "",
        "locality": "Miasto A",
    }


def test_weight_without_printout_is_derived_from_paid() -> None:
    cheese = parse_kaufland(receipt(receiptText=None)).items[1]
    assert (cheese.quantity, cheese.total, cheese.discount, cheese.promo) == (1.1, 8.8, 0.0, "")
    assert parse_kaufland(receipt(receiptText="###")).items[1].discount == 0.0


def test_refunds_are_negative_and_returned_deposit_is_counted() -> None:
    p = parse_kaufland(
        receipt(
            positions=[],
            refundPositions=[
                {"name": "Jogurt testowy", "quantity": -1.0, "unitPrice": 200, "total": 200},
                {"name": "Zwrot kaucji", "quantity": 2.0, "unitPrice": 50, "total": 100},
            ],
        )
    )
    (item,) = p.items
    assert (item.art_id, item.quantity, item.total, item.discount) == ("k:jogurt testowy", -1.0, -2.0, 0.0)
    assert p.deposit_refunded == 1.0 and p.deposit == -1.0


def test_sanitized_copy_keeps_only_allowed_fields_and_departments() -> None:
    raw = receipt()
    clean = sanitize_kaufland(raw)
    text = json.dumps(clean, ensure_ascii=False)
    for secret in ("receiptText", "fiscalReceiptText", "cardNumber", "receiptBarcode", "KARTA", "KOD-"):
        assert secret not in text
    assert clean["bonusPoints"] == 12
    assert clean["departments"] == {
        "Mleko testowe 1L": "Nabiał",
        "Ser testowy kg": "Nabiał",
        "Pomidor testowy": "Warzywa",
        "Kaucja za butelkę": "Warzywa",
    }
    assert clean["store"]["name"] == "Kaufland Miasto A"
    assert "receiptText" in raw  # wejście bez zmian
    assert sanitize_kaufland(clean)["departments"] == clean["departments"]


def test_star_after_name_does_not_hide_the_department() -> None:
    lines = ["Cena PLN", "Alkohole", "Wino testowe 0,75L *        12,34 A", "Cydr testowy *     5,00 A"]
    raw = receipt(
        receiptText=printed(lines),
        positions=[
            {"name": "Wino testowe 0,75L", "quantity": 1.0, "unitPrice": 1234, "total": 1234},
            {"name": "Cydr testowy", "quantity": 1.0, "unitPrice": 500, "total": 500},
        ],
    )
    assert sanitize_kaufland(raw)["departments"] == {
        "Wino testowe 0,75L": "Alkohole",
        "Cydr testowy": "Alkohole",
    }
