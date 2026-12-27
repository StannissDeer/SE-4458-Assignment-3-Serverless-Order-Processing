"""Claim the orderId. Only the first submission can create the record."""

from botocore.exceptions import ClientError

import db
from log import log


def handler(event, _context):
    order, execution_id = event["order"], event["executionId"]
    try:
        db.orders_table().put_item(
            Item={
                "orderId": order["orderId"],
                "customerId": order["customerId"],
                "items": order["items"],
                "status": db.PENDING,
                "createdAt": db.now_iso(),
                "executionId": execution_id,
                "sourceKey": order["sourceKey"],
            },
            ConditionExpression="attribute_not_exists(orderId)",
        )
        duplicate = False
    except ClientError as error:
        if not db.condition_failed(error):
            raise
        # If this very execution wrote the record, this is a Step Functions
        # retry after a lost response, not a second submission.
        duplicate = db.get_order(order["orderId"])["executionId"] != execution_id
    log("duplicate_order" if duplicate else "order_registered", orderId=order["orderId"])
    return {"duplicate": duplicate}
