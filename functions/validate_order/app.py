"""Read the order file from S3 and check its shape.

An invalid order is a normal business result, so it is returned with
valid=False instead of being raised as an error.
"""

import hashlib
import json
import re

import boto3

from log import log

MAX_FILE_BYTES = 100_000
MAX_LINES = 50
MAX_QUANTITY = 1000
ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")

ALLOWED = {
    "paymentMethod": {"CREDIT_CARD", "DEBIT_CARD", "BANK_TRANSFER"},
    "deliveryType": {"STANDARD", "EXPRESS"},
}
# Optional fields used only to demonstrate failures.
SIMULATIONS = {
    "simulatePayment": {"SUCCESS", "TEMP_FAIL", "TEMP_FAIL_ALWAYS", "PERMANENT_FAIL"},
    "simulateConfirm": {"SUCCESS", "FAIL"},
    "simulateNotification": {"SUCCESS", "FAIL"},
}


def is_id(value):
    return isinstance(value, str) and ID_PATTERN.fullmatch(value) is not None


def is_choice(value, allowed):
    return isinstance(value, str) and value in allowed


def fallback_id(bucket, key, etag):
    """The same file always gets the same ID, even if its event arrives twice."""
    digest = hashlib.sha256(f"{bucket}/{key}/{etag}".encode()).hexdigest()
    return f"INVALID-{digest[:16]}"


def merge_items(items):
    """Add up repeated products: a transaction may touch each product only once."""
    merged = {}
    for item in items:
        merged[item["productId"]] = merged.get(item["productId"], 0) + item["quantity"]
    return [{"productId": pid, "quantity": quantity} for pid, quantity in merged.items()]


def find_problems(order):
    problems = []
    if not is_id(order.get("orderId")):
        problems.append("orderId is missing or malformed")
    if not is_id(order.get("customerId")):
        problems.append("customerId is missing or malformed")
    for field, allowed in ALLOWED.items():
        if not is_choice(order.get(field), allowed):
            problems.append(f"{field} must be one of {', '.join(sorted(allowed))}")
    for field, allowed in SIMULATIONS.items():
        if field in order and not is_choice(order[field], allowed):
            problems.append(f"{field} must be one of {', '.join(sorted(allowed))}")

    items = order.get("items")
    if not isinstance(items, list) or not items:
        return problems + ["items must be a non-empty list"]
    if len(items) > MAX_LINES:
        return problems + [f"items may contain at most {MAX_LINES} lines"]
    for number, item in enumerate(items, start=1):
        if not isinstance(item, dict) or not is_id(item.get("productId")):
            problems.append(f"line {number}: productId is missing or malformed")
            continue
        quantity = item.get("quantity")
        # type() and not isinstance(): True is also an int in Python.
        if type(quantity) is not int or not 1 <= quantity <= MAX_QUANTITY:
            problems.append(f"line {number}: quantity must be a whole number from 1 to {MAX_QUANTITY}")
    return problems


def handler(event, _context):
    bucket, key, etag = event["bucket"], event["key"], event["etag"]
    response = boto3.client("s3").get_object(Bucket=bucket, Key=key)

    order, problems = {}, []
    if response["ContentLength"] > MAX_FILE_BYTES:
        problems = ["file is too large"]
    else:
        try:
            # utf-8-sig also accepts files saved with a BOM by Windows tools.
            order = json.loads(response["Body"].read().decode("utf-8-sig"))
        except (ValueError, RecursionError):
            problems = ["file is not valid JSON"]
        else:
            if isinstance(order, dict):
                problems = find_problems(order)
            else:
                order, problems = {}, ["file must contain a JSON object"]

    order_id = order.get("orderId")
    customer_id = order.get("customerId")
    result = {
        "validation": {"valid": not problems, "reason": "; ".join(problems)},
        "order": {
            "orderId": order_id if is_id(order_id) else fallback_id(bucket, key, etag),
            "customerId": customer_id if is_id(customer_id) else "UNKNOWN",
            "items": [] if problems else merge_items(order["items"]),
            "sourceKey": key,
        },
    }
    for field in SIMULATIONS:
        result["order"][field] = "SUCCESS" if problems else order.get(field, "SUCCESS")
    if not problems:
        for field in ALLOWED:
            result["order"][field] = order[field]
    log("order_validated", orderId=result["order"]["orderId"], problems=problems)
    return result
