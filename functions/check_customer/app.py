"""Check that the customer exists and is allowed to order."""

import db


def handler(event, _context):
    customer_id = event["customerId"]
    customer = db.customers_table().get_item(Key={"customerId": customer_id}).get("Item")
    if customer is None:
        return {"status": "REJECTED", "code": "UNKNOWN_CUSTOMER", "message": f"{customer_id} does not exist"}
    if customer["eligibilityStatus"] != db.ELIGIBLE:
        return {"status": "REJECTED", "code": "CUSTOMER_BLOCKED", "message": f"{customer_id} is blocked"}
    return {"status": "OK", "code": "OK", "message": ""}
