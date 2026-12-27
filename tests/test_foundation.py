import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from boto3.dynamodb.conditions import Key

import db


def test_seed_fills_customers_and_products(seeded):
    assert db.customers_table().scan()["Count"] == 3
    assert db.products_table().scan()["Count"] == 6
    blocked = db.customers_table().get_item(Key={"customerId": "CUST-201"})["Item"]
    assert blocked["eligibilityStatus"] == db.BLOCKED


def test_seed_resets_stock_when_run_again(seeded):
    import load_seed

    table = db.products_table()
    table.update_item(
        Key={"productId": "P100"},
        UpdateExpression="SET availableQuantity = :q",
        ExpressionAttributeValues={":q": 1},
    )
    load_seed.load(table, "products.json")
    assert table.get_item(Key={"productId": "P100"})["Item"]["availableQuantity"] == 100


def test_report_index_returns_only_finished_orders(aws):
    orders = db.orders_table()
    orders.put_item(Item={"orderId": "ORD-1", "status": db.PENDING})
    orders.put_item(Item={
        "orderId": "ORD-2", "status": db.CONFIRMED, "totalCents": 23500,
        **db.processed_fields("2026-12-26T07:40:00.000Z"),
    })
    found = orders.query(
        IndexName=db.REPORT_INDEX,
        KeyConditionExpression=Key("processedDate").eq("2026-12-26")
        & Key("processedAt").between("2026-12-26T07:00:00.000Z", "2026-12-26T08:00:00.000Z"),
    )["Items"]
    assert [item["orderId"] for item in found] == ["ORD-2"]
    assert found[0]["totalCents"] == 23500


def test_timestamps_are_utc():
    istanbul = timezone(timedelta(hours=3))
    moment = datetime(2026, 12, 27, 1, 30, tzinfo=istanbul)
    assert db.to_iso(moment) == "2026-12-26T22:30:00.000Z"


def test_to_plain_makes_items_json_safe():
    item = {"totalCents": Decimal("23500"), "items": [{"quantity": Decimal("2")}]}
    assert json.dumps(db.to_plain(item)) == '{"totalCents": 23500, "items": [{"quantity": 2}]}'
