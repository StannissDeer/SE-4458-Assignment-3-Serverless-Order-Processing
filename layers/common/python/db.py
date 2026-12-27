"""DynamoDB helpers shared by all Lambda functions.

Money is always stored as an integer number of cents.
Timestamps are always UTC, ISO 8601, with a fixed width so they sort as text.
"""

import os
from datetime import datetime, timezone
from decimal import Decimal

import boto3

REPORT_INDEX = "processedDate-processedAt-index"

# Order statuses
PENDING = "PENDING"
CONFIRMED = "CONFIRMED"
REJECTED = "REJECTED"

# Customer eligibility
ELIGIBLE = "ELIGIBLE"
BLOCKED = "BLOCKED"


def _table(env_name):
    # The name is read on every call so tests can point it at fake tables.
    return boto3.resource("dynamodb").Table(os.environ[env_name])


def customers_table():
    return _table("CUSTOMERS_TABLE")


def products_table():
    return _table("PRODUCTS_TABLE")


def orders_table():
    return _table("ORDERS_TABLE")


def payments_table():
    return _table("PAYMENTS_TABLE")


def get_order(order_id):
    """Read an order with a consistent read. Returns None if it is missing."""
    return orders_table().get_item(Key={"orderId": order_id}, ConsistentRead=True).get("Item")


def condition_failed(error):
    """True when a conditional write was refused, False for any other error."""
    return error.response["Error"]["Code"] == "ConditionalCheckFailedException"


def to_iso(moment):
    """Format an aware datetime, e.g. 2026-12-26T07:40:00.000Z."""
    utc = moment.astimezone(timezone.utc)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


def now_iso():
    return to_iso(datetime.now(timezone.utc))


def processed_fields(processed_at=None):
    """The two report index keys. Write them only with a final status."""
    processed_at = processed_at or now_iso()
    return {"processedDate": processed_at[:10], "processedAt": processed_at}


def to_plain(value):
    """Turn DynamoDB Decimals into numbers that Lambda can return as JSON."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {key: to_plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [to_plain(item) for item in value]
    return value
