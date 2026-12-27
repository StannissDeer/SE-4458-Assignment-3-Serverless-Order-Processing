"""Check one order line: does the product exist, is there stock, what is its price?

Called once per line by the Map state. This is an early check; the binding one
is the conditional update in reserve_inventory.
"""

import db


def handler(event, _context):
    product_id, quantity = event["productId"], event["quantity"]
    line = {"productId": product_id, "quantity": quantity}
    product = db.products_table().get_item(Key={"productId": product_id}).get("Item")
    if product is None:
        return {**line, "status": "UNAVAILABLE", "message": f"{product_id} does not exist"}

    product = db.to_plain(product)
    line.update(name=product["name"], unitPriceCents=product["unitPriceCents"])
    available = product["availableQuantity"]
    if available < quantity:
        message = f"{product_id}: {quantity} requested, {available} available"
        return {**line, "status": "UNAVAILABLE", "message": message}
    return {**line, "status": "OK", "message": ""}
