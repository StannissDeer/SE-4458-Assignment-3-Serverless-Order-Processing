"""Summarize the orders processed in the last windowHours hours.

Only the totals are returned: a list of orders could exceed the 256 KB that
Step Functions can pass between states.
"""

from datetime import datetime, timedelta

from boto3.dynamodb.conditions import Key

import db
from log import log


def find_orders(start, end):
    """Query the report index, one UTC day at a time, for start <= processedAt < end."""
    first, last = db.to_iso(start), db.to_iso(end - timedelta(milliseconds=1))
    day = datetime.fromisoformat(first[:10])
    while day.strftime("%Y-%m-%d") <= last[:10]:
        query = {
            "IndexName": db.REPORT_INDEX,
            "KeyConditionExpression": Key("processedDate").eq(day.strftime("%Y-%m-%d"))
            & Key("processedAt").between(first, last),
        }
        while True:
            page = db.orders_table().query(**query)
            yield from page["Items"]
            if "LastEvaluatedKey" not in page:
                break
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        day += timedelta(days=1)


def handler(event, _context):
    end = datetime.fromisoformat(event["scheduledTime"].replace("Z", "+00:00"))
    start = end - timedelta(hours=event["windowHours"])

    successful = rejected = revenue = 0
    for order in find_orders(start, end):
        if order["status"] == db.CONFIRMED:
            successful += 1
            revenue += int(order["totalCents"])
        else:
            rejected += 1

    summary = {
        "periodStart": db.to_iso(start),
        "periodEnd": db.to_iso(end),
        "totalProcessedOrders": successful + rejected,
        "successfulOrders": successful,
        "rejectedOrders": rejected,
        "totalRevenueCents": revenue,
        "totalRevenue": revenue / 100,
        "currency": "USD",
    }
    log("orders_summarized", **summary)
    return summary
