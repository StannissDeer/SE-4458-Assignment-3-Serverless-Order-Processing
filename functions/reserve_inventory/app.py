"""Deduct the stock of every line, all or nothing, before payment.

The stock changes and the inventoryReserved flag are written in one
transaction, so a retried call cannot deduct twice.
"""

from botocore.exceptions import ClientError

import db
from errors import InsufficientStockError, InventoryConflictError
from log import log


def build_transaction(order):
    mark_order = {
        "Update": {
            "TableName": db.orders_table().name,
            "Key": {"orderId": order["orderId"]},
            "UpdateExpression": "SET inventoryReserved = :yes",
            "ConditionExpression": "#status = :pending AND attribute_not_exists(inventoryReserved)",
            "ExpressionAttributeNames": {"#status": "status"},
            "ExpressionAttributeValues": {":yes": True, ":pending": db.PENDING},
        }
    }
    deduct_lines = [
        {
            "Update": {
                "TableName": db.products_table().name,
                "Key": {"productId": line["productId"]},
                "UpdateExpression": "SET availableQuantity = availableQuantity - :quantity",
                "ConditionExpression": "availableQuantity >= :quantity",
                "ExpressionAttributeValues": {":quantity": line["quantity"]},
            }
        }
        for line in order["items"]
    ]
    return [mark_order, *deduct_lines]


def handler(event, _context):
    order_id = event["orderId"]
    order = db.get_order(order_id)
    if order.get("inventoryReserved"):
        return {"reserved": True}  # an earlier attempt already succeeded

    client = db.orders_table().meta.client
    try:
        client.transact_write_items(TransactItems=build_transaction(order))
    except ClientError as error:
        if error.response["Error"]["Code"] != "TransactionCanceledException":
            raise
        # One reason per item, in the order they were sent.
        codes = [reason.get("Code") for reason in error.response["CancellationReasons"]]
        log("reservation_canceled", orderId=order_id, reasons=codes)
        if codes[0] == "ConditionalCheckFailed":
            if db.get_order(order_id).get("inventoryReserved"):
                return {"reserved": True}
            raise RuntimeError(f"{order_id} is no longer pending") from error
        sold_out = [
            line["productId"]
            for line, code in zip(order["items"], codes[1:])
            if code == "ConditionalCheckFailed"
        ]
        if sold_out:
            raise InsufficientStockError(f"Not enough stock for {', '.join(sold_out)}") from error
        # Stock may be fine: another order was writing the same product.
        raise InventoryConflictError(f"Concurrent update: {codes}") from error

    log("inventory_reserved", orderId=order_id)
    return {"reserved": True}
