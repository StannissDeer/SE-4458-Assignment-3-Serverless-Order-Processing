"""Calculate the amounts and freeze them, with the unit prices, in the order.

Later price changes only touch the Products table, so they cannot reach it.
"""

import db

DISCOUNT_THRESHOLD_CENTS = 50_000
DISCOUNT_PERCENT = 10
EXPRESS_CHARGE_CENTS = 1_500


def price(lines, delivery_type):
    subtotal = sum(line["unitPriceCents"] * line["quantity"] for line in lines)
    discount = 0
    if subtotal > DISCOUNT_THRESHOLD_CENTS:
        discount = (subtotal * DISCOUNT_PERCENT + 50) // 100  # rounds half a cent up
    delivery = EXPRESS_CHARGE_CENTS if delivery_type == "EXPRESS" else 0
    return {
        "subtotalCents": subtotal,
        "discountCents": discount,
        "deliveryCents": delivery,
        "totalCents": subtotal - discount + delivery,
    }


def handler(event, _context):
    lines = [
        {field: product[field] for field in ("productId", "name", "quantity", "unitPriceCents")}
        for product in event["products"]
    ]
    amounts = price(lines, event["deliveryType"])
    db.orders_table().update_item(
        Key={"orderId": event["orderId"]},
        UpdateExpression=(
            "SET #items = :items, subtotalCents = :subtotal, discountCents = :discount, "
            "deliveryCents = :delivery, totalCents = :total"
        ),
        ConditionExpression="#status = :pending",
        ExpressionAttributeNames={"#items": "items", "#status": "status"},
        ExpressionAttributeValues={
            ":items": lines,
            ":subtotal": amounts["subtotalCents"],
            ":discount": amounts["discountCents"],
            ":delivery": amounts["deliveryCents"],
            ":total": amounts["totalCents"],
            ":pending": db.PENDING,
        },
    )
    return amounts
