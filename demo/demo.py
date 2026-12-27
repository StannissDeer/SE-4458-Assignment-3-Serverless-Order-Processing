"""Send demonstration orders to the deployed system and show the results.

  python demo/demo.py send 1 --take A         upload scenario 1
  python demo/demo.py send 2 3 4 5 --take A   upload several, a few seconds apart
  python demo/demo.py status --take A         orders and payments of this take, and stock
  python demo/demo.py report                  list the reports and print the newest one

An orderId works only once, so use a new --take letter for every recording.
"""

import argparse
import json
import time

import boto3

SCENARIOS = {
    1: ("valid order with three products", {"P100": 2, "P200": 1, "P400": 1}, {"deliveryType": "EXPRESS"}),
    2: ("temporary payment failure", {"P100": 1}, {"simulatePayment": "TEMP_FAIL"}),
    3: ("permanent payment failure", {"P200": 2}, {"simulatePayment": "PERMANENT_FAIL"}),
    4: ("insufficient stock", {"P100": 1, "P600": 1}, {}),
    5: ("failure after payment", {"P100": 1}, {"simulateConfirm": "FAIL"}),
    6: ("duplicate of order 1", {"P100": 2, "P200": 1, "P400": 1}, {"deliveryType": "EXPRESS"}),
}


def build_order(number, take):
    _, items, extra = SCENARIOS[number]
    return {
        "orderId": f"DEMO-{take}-{1 if number == 6 else number}",
        "customerId": "CUST-101",
        "items": [{"productId": pid, "quantity": quantity} for pid, quantity in items.items()],
        "paymentMethod": "CREDIT_CARD",
        "deliveryType": "STANDARD",
        **extra,
    }


def send(outputs, numbers, take):
    s3 = boto3.client("s3")
    for position, number in enumerate(numbers):
        if position:
            time.sleep(4)
        order = build_order(number, take)
        key = f"orders/DEMO-{take}-file{number}.json"
        s3.put_object(Bucket=outputs["IncomingOrdersBucketName"], Key=key, Body=json.dumps(order, indent=2))
        print(f"Uploaded {key}  ({order['orderId']}: {SCENARIOS[number][0]})")


def dollars(cents):
    return "-" if cents is None else f"${int(cents) / 100:.2f}"


def scan(table_name):
    table = boto3.resource("dynamodb").Table(table_name)
    page = table.scan(ConsistentRead=True)
    items = page["Items"]
    while "LastEvaluatedKey" in page:
        page = table.scan(ConsistentRead=True, ExclusiveStartKey=page["LastEvaluatedKey"])
        items += page["Items"]
    return items


def status(outputs, take):
    prefix = f"DEMO-{take}-"
    print("\nORDERS")
    for order in sorted(scan(outputs["OrdersTableName"]), key=lambda o: o["orderId"]):
        if order["orderId"].startswith(prefix):
            print(f"  {order['orderId']:<12}{order['status']:<11}{dollars(order.get('totalCents')):>9}  {order.get('rejectionCode', '')}")
    print("\nPAYMENTS")
    for payment in sorted(scan(outputs["PaymentsTableName"]), key=lambda p: p["orderId"]):
        if payment["orderId"].startswith(prefix):
            print(f"  {payment['orderId']:<12}{payment['status']:<11}{dollars(payment['amountCents']):>9}")
    print("\nSTOCK")
    for product in sorted(scan(outputs["ProductsTableName"]), key=lambda p: p["productId"]):
        print(f"  {product['productId']:<6}{product['name']:<26}{int(product['availableQuantity']):>4}")


def report(outputs):
    s3 = boto3.client("s3")
    bucket = outputs["ReportsBucketName"]
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="reports/")
    found = sorted((o for page in pages for o in page.get("Contents", [])), key=lambda o: o["LastModified"])
    if not found:
        print("No report yet.")
        return
    for item in found[-3:]:
        print(f"{item['LastModified'].astimezone():%Y-%m-%d %H:%M:%S}  {item['Key']}")
    print(s3.get_object(Bucket=bucket, Key=found[-1]["Key"])["Body"].read().decode())


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["send", "status", "report"])
    parser.add_argument("numbers", nargs="*", type=int, choices=[*SCENARIOS], metavar="number")
    parser.add_argument("--take", default="A")
    parser.add_argument("--stack", default="order-processing")
    args = parser.parse_args()

    stack = boto3.client("cloudformation").describe_stacks(StackName=args.stack)["Stacks"][0]
    outputs = {o["OutputKey"]: o["OutputValue"] for o in stack["Outputs"]}
    if args.command == "send":
        send(outputs, args.numbers, args.take)
    elif args.command == "status":
        status(outputs, args.take)
    else:
        report(outputs)


if __name__ == "__main__":
    main()
