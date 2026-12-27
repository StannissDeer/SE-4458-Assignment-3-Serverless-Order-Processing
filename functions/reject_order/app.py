"""Mark an order as rejected and store why."""

import json

from botocore.exceptions import ClientError

import db
from log import log


def readable(detail):
    """Detail is a text, a list of texts, or the error object of a Catch."""
    if isinstance(detail, list):
        return "; ".join(text for text in detail if text)
    if isinstance(detail, dict):
        message = detail.get("Cause", "")
        try:
            message = json.loads(message)["errorMessage"]
        except (ValueError, KeyError, TypeError):
            pass  # not a Lambda error, e.g. a timeout: keep the text as it is
        return f"{detail['Error']}: {message}"
    return detail


def handler(event, _context):
    order_id, code = event["orderId"], event["code"]
    detail = readable(event["detail"])
    processed = db.processed_fields()
    try:
        db.orders_table().update_item(
            Key={"orderId": order_id},
            UpdateExpression=(
                "SET #status = :rejected, rejectionCode = :code, rejectionDetail = :detail, "
                "processedDate = :date, processedAt = :at"
            ),
            ConditionExpression="#status = :pending",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":rejected": db.REJECTED,
                ":pending": db.PENDING,
                ":code": code,
                ":detail": detail,
                ":date": processed["processedDate"],
                ":at": processed["processedAt"],
            },
        )
    except ClientError as error:
        if not db.condition_failed(error):
            raise
        order = db.get_order(order_id)
        if order is None or order["status"] != db.REJECTED:
            raise RuntimeError(f"{order_id} cannot be rejected") from error
    log("order_rejected", orderId=order_id, code=code, detail=detail)
    return {"status": db.REJECTED, "code": code}
