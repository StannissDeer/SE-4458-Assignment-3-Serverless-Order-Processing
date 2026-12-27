"""Mark a paid order as confirmed."""

from botocore.exceptions import ClientError

import db
from errors import ConfirmationError
from log import log


def handler(event, _context):
    order_id = event["orderId"]
    if event["simulateConfirm"] == "FAIL":
        raise ConfirmationError("Simulated failure after payment")

    processed = db.processed_fields()
    try:
        db.orders_table().update_item(
            Key={"orderId": order_id},
            UpdateExpression=(
                "SET #status = :confirmed, paymentId = :payment, "
                "processedDate = :date, processedAt = :at"
            ),
            ConditionExpression="#status = :pending AND inventoryReserved = :yes",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":confirmed": db.CONFIRMED,
                ":pending": db.PENDING,
                ":yes": True,
                ":payment": event["paymentId"],
                ":date": processed["processedDate"],
                ":at": processed["processedAt"],
            },
        )
    except ClientError as error:
        if not db.condition_failed(error):
            raise
        if db.get_order(order_id)["status"] != db.CONFIRMED:
            raise ConfirmationError(f"{order_id} is not in a confirmable state") from error
    log("order_confirmed", orderId=order_id)
    return {"status": db.CONFIRMED, "code": "OK"}
