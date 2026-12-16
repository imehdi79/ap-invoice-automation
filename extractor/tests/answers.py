"""Canned model answers shared by the Claude and OpenAI tests."""

import copy

_RECEIPT = {
    "invoiceNumber": "4711",
    "invoiceDate": "2026-12-12",
    "dueDate": None,
    "supplierName": "Markt am Eck GmbH",
    "supplierVatId": None,
    "supplierIban": None,
    "poNumber": None,
    "currency": "EUR",
    "lines": [
        {
            "sku": None,
            "description": "Kaffee",
            "quantity": "2",
            "unitPrice": "1.99",
            "vatRate": "7",
            "netAmount": "3.98",
        },
        {
            "sku": None,
            "description": "Milch",
            "quantity": "1",
            "unitPrice": "2.49",
            "vatRate": "7",
            "netAmount": "2.49",
        },
        {
            "sku": None,
            "description": "Kabel",
            "quantity": "1",
            "unitPrice": "11.90",
            "vatRate": "19",
            "netAmount": "11.90",
        },
        {
            "sku": None,
            "description": "Tüten",
            "quantity": "3",
            "unitPrice": "0.99",
            "vatRate": "19",
            "netAmount": "2.97",
        },
    ],
    "netTotal": None,
    "vatTotal": "2.79",
    "grossTotal": "21.34",
    "pricesIncludeVat": True,
    "uncertainFields": [],
}


def receipt(**changes) -> dict:
    """A German till receipt with gross prices and no printed net total, as the model records it."""
    return {**copy.deepcopy(_RECEIPT), **changes}


def printed(truth: dict, **changes) -> dict:
    """A contract invoice turned into a model answer for a document with net prices."""
    return {**copy.deepcopy(truth), "pricesIncludeVat": False, "uncertainFields": [], **changes}
