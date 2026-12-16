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


_PURCHASE = {
    "images": [0, 1],
    "merchant": "Baumarkt Beispiel GmbH",
    "date": "2026-10-03",
    "total": "36.60",
    "currency": "EUR",
    "vatLines": [{"rate": "19", "base": "30.76", "tax": "5.84"}],
    "paymentMethod": "card",
    "docNumber": "0042-0117",
    "items": [
        {"description": "Schrauben 4x40", "quantity": "2", "amount": "12.00"},
        {"description": "Holzleim", "quantity": None, "amount": "27.10"},
        {"description": "Rabatt", "quantity": None, "amount": "-2.50"},
    ],
    "categoryId": "materials",
    "looksLikeInvoice": False,
    "uncertainFields": [],
}


def purchase(**changes) -> dict:
    """One purchase over two photos (a receipt in two parts), as the model records it."""
    return {**copy.deepcopy(_PURCHASE), **changes}


def receipt_batch(*purchases: dict) -> dict:
    """A model's answer to a receipt batch; one default purchase when none is given."""
    return {"purchases": list(purchases) if purchases else [purchase()]}
