"""Zmyślony paragon Kauflanda w kształcie odpowiedzi API (kwoty w groszach, wydruk w base64)."""

from __future__ import annotations

import base64
from typing import Any

PRINT = [
    "SKLEP TESTOWY",
    "PARAGON FISKALNY",
    "Nabiał",
    "Mleko testowe 1L                 2 * 3,49      6,98 C",
    "Ser testowy kg 1,250 KG 10,00 C",
    "  Cena z kartą                                -1,20",
    "Warzywa",
    "Pomidor testowy",
    "                                 0,500 KG 12,50 C",
    "Kaucja za butelkę                              0,50",
    "SUMA PLN                                      40,00",
]


def printed(lines: list[str]) -> str:
    return base64.b64encode("\n".join(lines).encode()).decode()


def receipt(receipt_id: str = "R1", **over: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": receipt_id,
        "timestamp": "2026-03-04T17:05:09+01:00",
        "currency": "PLN",
        "sum": 4000,
        "saving": 208,
        "bonusPoints": 12,
        "cardNumber": "KARTA-TESTOWA",
        "receiptBarcode": "KOD-TESTOWY",
        "fiscalReceiptText": "FISKALNY-TESTOWY",
        "receiptText": printed(PRINT),
        "store": {
            "id": "XX0001",
            "name": "Kaufland Miasto A",
            "street": "ul. Przykładowa 1",
            "city": "Miasto A",
        },
        "positions": [
            {
                "name": "Mleko testowe 1L",
                "quantity": 2.0,
                "quantityUnit": "ST",
                "unitPrice": 349,
                "total": 598,
                "gtin": "5900000000017",
                "promotions": [{"desc": "Cena z kartą"}],
            },
            {
                "name": "Ser testowy kg",
                "quantity": 1.0,
                "quantityUnit": "KG",
                "unitPrice": 800,
                "total": 880,
                "promotions": [{"desc": "Cena z kartą"}],
            },
            {
                "name": "Pomidor testowy",
                "quantity": 1.0,
                "quantityUnit": "KG",
                "unitPrice": 2500,
                "total": 1250,
                "promotions": [{"desc": "Bez rabatu"}],
            },
            {"name": "Kaucja za butelkę", "quantity": 1.0, "unitPrice": 50, "total": 50},
        ],
        "refundPositions": [],
    }
    data.update(over)
    return data
