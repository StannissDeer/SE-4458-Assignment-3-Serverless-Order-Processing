"""T11 through the real ASL file. The schedule itself can only be tested on AWS."""

import json
from datetime import datetime, timedelta, timezone

import boto3

import db


def saved_reports():
    s3 = boto3.client("s3")
    keys = [item["Key"] for item in s3.list_objects_v2(Bucket="reports").get("Contents", [])]
    return [json.loads(s3.get_object(Bucket="reports", Key=key)["Body"].read()) for key in keys]


def put_order(order_id, processed_at, status=db.CONFIRMED, total=1000):
    db.orders_table().put_item(
        Item={"orderId": order_id, "status": status, "totalCents": total, **db.processed_fields(processed_at)}
    )


def test_t11_report_of_real_orders(workflows):
    for name in ("T01-valid", "T04-blocked-customer", "T09-inventory-update"):
        workflows.process(f"{name}.json")
    soon = db.to_iso(datetime.now(timezone.utc) + timedelta(seconds=1))
    assert workflows.report(soon)["status"] == "SUCCEEDED"
    [report] = saved_reports()
    assert (report["totalProcessedOrders"], report["successfulOrders"], report["rejectedOrders"]) == (3, 2, 1)
    assert report["totalRevenueCents"] == 23500 + 136500
    assert report["totalRevenue"] == 1600.0
    assert report["generatedAt"]


def test_empty_period_gives_zeros(workflows):
    assert workflows.report("2026-12-26T20:00:00Z")["status"] == "SUCCEEDED"
    [report] = saved_reports()
    assert (report["totalProcessedOrders"], report["totalRevenueCents"]) == (0, 0)


def test_window_crosses_midnight_and_has_exact_edges(workflows):
    put_order("too-early", "2026-12-25T19:59:59.999Z")
    put_order("first", "2026-12-25T20:00:00.000Z")
    put_order("rejected", "2026-12-26T00:00:00.000Z", status=db.REJECTED)
    put_order("last", "2026-12-26T19:59:59.999Z")
    put_order("too-late", "2026-12-26T20:00:00.000Z")
    workflows.report("2026-12-26T20:00:00Z")
    [report] = saved_reports()
    assert (report["successfulOrders"], report["rejectedOrders"], report["totalRevenueCents"]) == (2, 1, 2000)
