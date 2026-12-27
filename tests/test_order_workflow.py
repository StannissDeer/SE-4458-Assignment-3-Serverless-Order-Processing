"""The mandatory scenarios T1-T10 and the extra ones, through the real ASL file."""

import json

import pytest

import db


def stock(product_id):
    item = db.products_table().get_item(Key={"productId": product_id})["Item"]
    return int(item["availableQuantity"])


def payment(order_id):
    return db.payments_table().get_item(Key={"orderId": order_id}).get("Item")


def test_t1_valid_order(workflows):
    result = workflows.process("T01-valid.json")
    assert result["status"] == "SUCCEEDED"
    assert result["path"][-1] == "OrderConfirmed"
    order = db.get_order("ORD-1001")
    assert order["status"] == db.CONFIRMED
    assert order["totalCents"] == 2 * 5000 + 12000 + 1500
    assert order["notificationMessage"] == "Order ORD-1001 is confirmed. Total: $235.00"
    assert payment("ORD-1001")["status"] == "PAID"
    assert payment("ORD-1001")["amountCents"] == order["totalCents"]


@pytest.mark.parametrize("file_name", ["T02a-invalid-quantity.json", "T02b-missing-order-id.json", "T02c-broken.json"])
def test_t2_invalid_order(workflows, file_name):
    result = workflows.process(file_name)
    assert result["status"] == "SUCCEEDED"
    assert result["path"][-1] == "OrderRejected"
    [order] = db.orders_table().scan()["Items"]
    assert order["status"] == db.REJECTED
    assert order["rejectionCode"] == "INVALID_ORDER"
    assert order["processedAt"]
    assert stock("P100") == 100


def test_t2_same_broken_file_is_recorded_once(workflows):
    workflows.process("T02c-broken.json")
    second = workflows.process("T02c-broken.json")
    assert second["path"][-1] == "DuplicateIgnored"
    [order] = db.orders_table().scan()["Items"]
    assert order["orderId"].startswith("INVALID-")


def test_t3_insufficient_stock(workflows):
    result = workflows.process("T03-insufficient-stock.json")
    assert "ReserveInventory" not in result["path"]
    order = db.get_order("ORD-1003")
    assert (order["status"], order["rejectionCode"]) == (db.REJECTED, "PRODUCT_UNAVAILABLE")
    assert order["rejectionDetail"] == "P600: 1 requested, 0 available"
    assert stock("P100") == 100


def test_t4_blocked_customer(workflows):
    workflows.process("T04-blocked-customer.json")
    order = db.get_order("ORD-1004")
    assert (order["status"], order["rejectionCode"]) == (db.REJECTED, "CUSTOMER_BLOCKED")
    assert payment("ORD-1004") is None


def test_t5_multiple_products_and_merged_lines(workflows):
    result = workflows.process("T05-multiple-products.json")
    assert result["path"].count("CheckProduct") == 3
    order = db.get_order("ORD-1005")
    assert {line["productId"]: int(line["quantity"]) for line in order["items"]} == {"P100": 3, "P200": 1, "P400": 1}
    # 150 + 120 + 300 = 570, minus 10%
    assert order["totalCents"] == 51300
    assert (stock("P100"), stock("P200"), stock("P400")) == (97, 49, 19)


def test_t6_temporary_payment_failure_recovers(workflows, capsys):
    workflows.process("T06-temporary-payment-failure.json")
    attempts = [json.loads(line) for line in capsys.readouterr().out.splitlines() if "payment_attempt" in line]
    assert [attempt["retryCount"] for attempt in attempts] == [0, 1, 2]
    assert db.get_order("ORD-1006")["status"] == db.CONFIRMED
    assert stock("P100") == 99


def test_t7_permanent_payment_failure(workflows, capsys):
    result = workflows.process("T07-permanent-payment-failure.json")
    assert capsys.readouterr().out.count("payment_attempt") == 1
    assert result["path"][-1] == "OrderRejected"
    order = db.get_order("ORD-1007")
    assert (order["status"], order["rejectionCode"]) == (db.REJECTED, "PAYMENT_DECLINED")
    assert order["rejectionDetail"] == "PermanentPaymentError: Payment was declined"
    assert stock("P200") == 50
    assert payment("ORD-1007") is None


def test_t8_duplicate_order(workflows):
    workflows.process("T01-valid.json")
    before = db.get_order("ORD-1001"), payment("ORD-1001"), stock("P100")
    result = workflows.process("T08-duplicate.json")
    assert result["path"][-1] == "DuplicateIgnored"
    assert (db.get_order("ORD-1001"), payment("ORD-1001"), stock("P100")) == before


def test_t9_inventory_is_updated(workflows):
    workflows.process("T09-inventory-update.json")
    assert stock("P300") == 17
    # 1500 - 10% + 15
    assert db.get_order("ORD-1009")["totalCents"] == 136500


def test_t10_price_change_keeps_old_order(workflows):
    workflows.process("T10-price-change.json")
    before = db.get_order("ORD-1010")
    db.products_table().update_item(
        Key={"productId": "P400"},
        UpdateExpression="SET unitPriceCents = :new",
        ExpressionAttributeValues={":new": 99900},
    )
    after = db.get_order("ORD-1010")
    assert after == before
    assert (after["totalCents"], after["items"][0]["unitPriceCents"]) == (54000, 30000)


def test_x1_payment_retries_exhausted(workflows, capsys):
    workflows.process("X1-payment-retries-exhausted.json")
    assert capsys.readouterr().out.count("payment_attempt") == 4
    order = db.get_order("ORD-2001")
    assert (order["status"], order["rejectionCode"]) == (db.REJECTED, "PAYMENT_UNAVAILABLE")
    assert stock("P100") == 100


def test_x2_notification_failure_does_not_repeat_payment(workflows, capsys):
    result = workflows.process("X2-notification-failure.json")
    assert result["path"][-1] == "OrderConfirmed"
    assert result["path"].count("ProcessPayment") == 1
    assert capsys.readouterr().out.count("payment_attempt") == 1
    order = db.get_order("ORD-2002")
    assert (order["status"], order["notificationStatus"]) == (db.CONFIRMED, "FAILED")


def test_x3_failure_after_payment_is_refunded(workflows):
    result = workflows.process("X3-failure-after-payment.json")
    assert result["status"] == "FAILED"
    order = db.get_order("ORD-2003")
    assert (order["status"], order["rejectionCode"]) == (db.REJECTED, "TECHNICAL_ERROR")
    assert payment("ORD-2003")["status"] == "REFUNDED"
    assert stock("P100") == 100


def test_x4_only_one_order_gets_the_last_unit(workflows):
    executions = [workflows.upload("X4a-last-unit.json"), workflows.upload("X4b-last-unit.json")]
    for execution in executions:
        workflows.wait(execution)
    statuses = sorted(db.get_order(order_id)["status"] for order_id in ("ORD-2004A", "ORD-2004B"))
    assert statuses == [db.CONFIRMED, db.REJECTED]
    assert stock("P500") == 0


def test_stock_sold_between_check_and_reservation(workflows):
    """Force the race: the last unit disappears right after the first check."""
    module = workflows.functions["CalculateTotalFunction"]
    original = module.handler

    def sell_then_calculate(event, context):
        db.products_table().update_item(
            Key={"productId": "P500"},
            UpdateExpression="SET availableQuantity = :zero",
            ExpressionAttributeValues={":zero": 0},
        )
        return original(event, context)

    module.handler = sell_then_calculate
    result = workflows.process("X4a-last-unit.json")
    assert "SoldOutMeanwhile" in result["path"]
    assert "ProcessPayment" not in result["path"]
    order = db.get_order("ORD-2004A")
    assert (order["status"], order["rejectionCode"]) == (db.REJECTED, "PRODUCT_UNAVAILABLE")
    assert stock("P500") == 0


def test_unknown_customer_and_product(workflows):
    base = {"paymentMethod": "CREDIT_CARD", "deliveryType": "STANDARD"}
    line = [{"productId": "P100", "quantity": 1}]
    cases = [
        ({**base, "orderId": "A", "customerId": "NOBODY", "items": line}, "UNKNOWN_CUSTOMER"),
        ({**base, "orderId": "B", "customerId": "CUST-101", "items": [{"productId": "P999", "quantity": 1}]}, "PRODUCT_UNAVAILABLE"),
    ]
    for order, code in cases:
        workflows.process(f"{order['orderId']}.json", json.dumps(order).encode())
        assert db.get_order(order["orderId"])["rejectionCode"] == code


def test_unexpected_error_in_a_check_fails_the_execution(workflows):
    def broken(event, context):
        raise KeyError("unexpected")

    workflows.functions["CheckProductFunction"].handler = broken
    result = workflows.process("T01-valid.json")
    assert result["status"] == "FAILED"
    order = db.get_order("ORD-1001")
    assert (order["status"], order["rejectionCode"]) == (db.REJECTED, "TECHNICAL_ERROR")
