"""Rules and retry cases that are easier to check on a single function."""

import boto3
import pytest
from botocore.exceptions import ClientError

import db
from conftest import ORDERS_BUCKET, load_function
from errors import InsufficientStockError, InventoryConflictError

LINE = {"productId": "P100", "quantity": 1}
GOOD = {
    "orderId": "A", "customerId": "CUST-101", "items": [LINE],
    "paymentMethod": "CREDIT_CARD", "deliveryType": "EXPRESS",
}


@pytest.mark.parametrize(
    "subtotal, delivery, total",
    [
        (50_000, "STANDARD", 50_000),  # exactly $500: no discount
        (50_001, "STANDARD", 45_001),
        (49_000, "EXPRESS", 50_500),  # delivery does not count towards $500
        (60_000, "EXPRESS", 55_500),
    ],
)
def test_pricing(subtotal, delivery, total):
    price = load_function("calculate_total").price
    assert price([{"unitPriceCents": subtotal, "quantity": 1}], delivery)["totalCents"] == total


@pytest.mark.parametrize(
    "change",
    [
        {"orderId": None}, {"orderId": "a b"}, {"orderId": 5}, {"customerId": ""}, {"items": []}, {"items": "P100"},
        {"items": [None]}, {"items": [LINE] * 51}, {"items": [{**LINE, "quantity": True}]},
        {"items": [{**LINE, "quantity": 1.5}]}, {"items": [{**LINE, "quantity": "2"}]},
        {"items": [{**LINE, "quantity": -1}]}, {"items": [{**LINE, "quantity": 1001}]},
        {"paymentMethod": "CASH"}, {"deliveryType": ["EXPRESS"]}, {"simulatePayment": "MAYBE"},
    ],
)
def test_validation_finds_problems(change):
    find_problems = load_function("validate_order").find_problems
    assert find_problems(GOOD) == []
    assert find_problems({**GOOD, **change})


@pytest.mark.parametrize("body", [b"[]", b"", b"\xff\xfe", b"null", b"[" * 60_000, b" " * 100_001])
def test_unreadable_files_are_invalid_not_errors(aws, body):
    boto3.client("s3").put_object(Bucket=ORDERS_BUCKET, Key="orders/x.json", Body=body)
    result = load_function("validate_order").handler({"bucket": ORDERS_BUCKET, "key": "orders/x.json", "etag": "e"}, None)
    assert result["validation"]["valid"] is False
    assert result["order"]["orderId"].startswith("INVALID-")


def test_register_retry_is_not_a_duplicate(aws):
    handler = load_function("register_order").handler
    order = {"orderId": "A", "customerId": "CUST-101", "items": [LINE], "sourceKey": "k"}
    assert handler({"order": order, "executionId": "run-1"}, None) == {"duplicate": False}
    assert handler({"order": order, "executionId": "run-1"}, None) == {"duplicate": False}
    assert handler({"order": order, "executionId": "run-2"}, None) == {"duplicate": True}


def pending_order(**fields):
    db.orders_table().put_item(Item={"orderId": "A", "status": db.PENDING, "items": [LINE], **fields})


def stock():
    return int(db.products_table().get_item(Key={"productId": "P100"})["Item"]["availableQuantity"])


def test_repeating_reserve_pay_and_compensate_has_one_effect(seeded):
    pending_order()
    reserve = load_function("reserve_inventory").handler
    pay = load_function("process_payment").handler
    compensate = load_function("compensate_order").handler
    payment = {"orderId": "A", "amountCents": 1, "paymentMethod": "X", "simulatePayment": "SUCCESS", "retryCount": 0}
    for _ in range(2):
        reserve({"orderId": "A"}, None)
        assert pay(payment, None)["status"] == "PAID"
    assert stock() == 99
    assert compensate({"orderId": "A"}, None) == {"refunded": True, "stockReleased": True}
    assert compensate({"orderId": "A"}, None) == {"refunded": False, "stockReleased": False}
    assert stock() == 100


def test_confirmed_order_is_never_compensated(seeded):
    pending_order(status=db.CONFIRMED, inventoryReserved=True)
    with pytest.raises(RuntimeError):
        load_function("compensate_order").handler({"orderId": "A"}, None)
    assert stock() == 100


@pytest.mark.parametrize(
    "code, expected",
    [("ConditionalCheckFailed", InsufficientStockError), ("TransactionConflict", InventoryConflictError)],
)
def test_canceled_transaction_reasons(seeded, monkeypatch, code, expected):
    pending_order()
    table = db.orders_table()

    def canceled(**_):
        raise ClientError(
            {"Error": {"Code": "TransactionCanceledException"}, "CancellationReasons": [{"Code": "None"}, {"Code": code}]},
            "TransactWriteItems",
        )

    monkeypatch.setattr(table.meta.client, "transact_write_items", canceled)
    monkeypatch.setattr(db, "orders_table", lambda: table)
    with pytest.raises(expected):
        load_function("reserve_inventory").handler({"orderId": "A"}, None)
