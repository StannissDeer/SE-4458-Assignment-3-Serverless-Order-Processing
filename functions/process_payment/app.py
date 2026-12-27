"""Simulated payment provider.

The payment record is keyed by orderId, so an order can be charged only once.
retryCount comes from the Step Functions context object ($$.State.RetryCount).
"""

from botocore.exceptions import ClientError

import db
from errors import PermanentPaymentError, TemporaryPaymentError
from log import log

TEMPORARY_FAILURES = 2


def simulate_provider(mode, retry_count):
    if mode == "TEMP_FAIL_ALWAYS" or (mode == "TEMP_FAIL" and retry_count < TEMPORARY_FAILURES):
        raise TemporaryPaymentError(f"Provider unavailable (attempt {retry_count + 1})")
    if mode == "PERMANENT_FAIL":
        raise PermanentPaymentError("Payment was declined")


def find_payment(order_id):
    return db.payments_table().get_item(Key={"orderId": order_id}, ConsistentRead=True).get("Item")


def handler(event, _context):
    order_id = event["orderId"]
    payment = find_payment(order_id)
    if payment is None:
        log("payment_attempt", orderId=order_id, retryCount=event["retryCount"])
        simulate_provider(event["simulatePayment"], event["retryCount"])
        payment = {
            "orderId": order_id,
            "paymentId": f"PAY-{order_id}",
            "amountCents": event["amountCents"],
            "paymentMethod": event["paymentMethod"],
            "status": "PAID",
            "paidAt": db.now_iso(),
        }
        try:
            db.payments_table().put_item(
                Item=payment, ConditionExpression="attribute_not_exists(orderId)"
            )
        except ClientError as error:
            if not db.condition_failed(error):
                raise
            payment = find_payment(order_id)
    return {"paymentId": payment["paymentId"], "status": payment["status"]}
