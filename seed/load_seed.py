"""Load the sample customers and products into the deployed tables.

Usage: python seed/load_seed.py --stack order-processing

Running it again resets prices and stock to the values in the JSON files.
Orders and payments are not touched.
"""

import argparse
import json
from pathlib import Path

import boto3

SEED_DIR = Path(__file__).parent


def load(table, file_name):
    items = json.loads((SEED_DIR / file_name).read_text(encoding="utf-8"))
    with table.batch_writer() as batch:
        for item in items:
            batch.put_item(Item=item)
    return len(items)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stack", required=True, help="CloudFormation stack name")
    args = parser.parse_args()

    stack = boto3.client("cloudformation").describe_stacks(StackName=args.stack)["Stacks"][0]
    outputs = {o["OutputKey"]: o["OutputValue"] for o in stack["Outputs"]}

    dynamodb = boto3.resource("dynamodb")
    customers = load(dynamodb.Table(outputs["CustomersTableName"]), "customers.json")
    products = load(dynamodb.Table(outputs["ProductsTableName"]), "products.json")
    print(f"Loaded {customers} customers and {products} products.")


if __name__ == "__main__":
    main()
