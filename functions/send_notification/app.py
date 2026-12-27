"""Simulated customer notification: the message is logged and stored in the order.

It only reads the final result, so repeating it can never charge a customer.
"""

import db
from errors import NotificationError
from log import log

REASONS = {
    "INVALID_ORDER": "the order information is not valid",
    "UNKNOWN_CUSTOMER": "we could not find your account",
    "CUSTOMER_BLOCKED": "your account cannot place orders",
    "PRODUCT_UNAVAILABLE": "a product is not available in the requested quantity",
    "PAYMENT_DECLINED": "the payment was declined",
    "PAYMENT_UNAVAILABLE": "the payment service is not available",
    "TECHNICAL_ERROR": "of a technical problem on our side; any payment was refunded",
}


def build_message(order):
    if order["status"] == db.CONFIRMED:
        total = int(order["totalCents"])
        return f"Order {order['orderId']} is confirmed. Total: ${total // 100}.{total % 100:02d}"
    return f"Order {order['orderId']} was rejected because {REASONS[order['rejectionCode']]}."


def handler(event, _context):
    if event["simulateNotification"] == "FAIL":
        raise NotificationError("Simulated notification failure")

    order = db.get_order(event["orderId"])
    # An invalid file may not name a customer to notify.
    status = "SKIPPED" if order["customerId"] == "UNKNOWN" else "SENT"
    message = build_message(order)
    db.orders_table().update_item(
        Key={"orderId": order["orderId"]},
        UpdateExpression="SET notificationStatus = :status, notificationMessage = :message",
        ExpressionAttributeValues={":status": status, ":message": message},
    )
    log("notification", orderId=order["orderId"], customerId=order["customerId"], status=status, message=message)
    return {"status": status}
