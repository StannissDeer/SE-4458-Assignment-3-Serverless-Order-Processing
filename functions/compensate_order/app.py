"""Undo a payment and a stock reservation after a failure.

Each step checks what was really done and changes it once, so the function can
be repeated safely and also works when only some of the steps had happened.
"""

from botocore.exceptions import ClientError

import db
from log import log


def refund(order_id):
    try:
        db.payments_table().update_item(
            Key={"orderId": order_id},
            UpdateExpression="SET #status = :refunded, refundedAt = :now",
            ConditionExpression="#status = :paid",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":refunded": "REFUNDED", ":paid": "PAID", ":now": db.now_iso()},
        )
        return True
    except ClientError as error:
        if db.condition_failed(error):
            return False  # never paid, or already refunded
        raise


def release(order):
    """Give the stock back and clear the flag in one transaction."""
    clear_flag = {
        "Update": {
            "TableName": db.orders_table().name,
            "Key": {"orderId": order["orderId"]},
            "UpdateExpression": "SET inventoryReserved = :no",
            "ConditionExpression": "inventoryReserved = :yes AND #status = :pending",
            "ExpressionAttributeNames": {"#status": "status"},
            "ExpressionAttributeValues": {":no": False, ":yes": True, ":pending": db.PENDING},
        }
    }
    return_lines = [
        {
            "Update": {
                "TableName": db.products_table().name,
                "Key": {"productId": line["productId"]},
                "UpdateExpression": "SET availableQuantity = availableQuantity + :quantity",
                "ExpressionAttributeValues": {":quantity": line["quantity"]},
            }
        }
        for line in order["items"]
    ]
    # Any refusal is raised: Step Functions retries, and the retry reads the flag again.
    db.orders_table().meta.client.transact_write_items(TransactItems=[clear_flag, *return_lines])


def handler(event, _context):
    order = db.get_order(event["orderId"])
    if order["status"] == db.CONFIRMED:
        # Confirmation succeeded although its response was lost. Undoing a
        # confirmed order would be wrong, so leave it and stop for a person.
        raise RuntimeError(f"{order['orderId']} is already confirmed")

    refunded = refund(order["orderId"])
    released = bool(order.get("inventoryReserved"))
    if released:
        release(order)
    log("order_compensated", orderId=order["orderId"], refunded=refunded, stockReleased=released)
    return {"refunded": refunded, "stockReleased": released}
