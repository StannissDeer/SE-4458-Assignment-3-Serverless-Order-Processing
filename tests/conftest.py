"""Fake AWS for the tests. The tables are created from template.yaml itself,
so the tests always use the same keys and indexes as the real deployment."""

import importlib.util
import json
import sys
import time
import traceback
import uuid
from pathlib import Path

import boto3
import pytest
import yaml
from moto import mock_aws

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "seed"))

ORDERS_BUCKET = "incoming-orders"
REPORTS_BUCKET = "reports"

TABLES = {
    "CustomersTable": "CUSTOMERS_TABLE",
    "ProductsTable": "PRODUCTS_TABLE",
    "OrdersTable": "ORDERS_TABLE",
    "PaymentsTable": "PAYMENTS_TABLE",
}


class CfnLoader(yaml.SafeLoader):
    """Reads YAML that contains CloudFormation tags such as !Ref."""


def _ignore_tag(loader, _suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_mapping(node, deep=True)


CfnLoader.add_multi_constructor("!", _ignore_tag)


@pytest.fixture(scope="session")
def template():
    return yaml.load((ROOT / "template.yaml").read_text(encoding="utf-8"), Loader=CfnLoader)


@pytest.fixture
def aws(monkeypatch, template):
    """Empty tables in a fake AWS account."""
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-central-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.setenv("REPORTS_BUCKET", REPORTS_BUCKET)
    with mock_aws(config={"stepfunctions": {"execute_state_machine": True}}):
        client = boto3.client("dynamodb")
        for logical_id, env_name in TABLES.items():
            client.create_table(TableName=logical_id, **template["Resources"][logical_id]["Properties"])
            monkeypatch.setenv(env_name, logical_id)
        for bucket in (ORDERS_BUCKET, REPORTS_BUCKET):
            boto3.client("s3").create_bucket(
                Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": "eu-central-1"}
            )
        yield


@pytest.fixture
def seeded(aws):
    """The same tables, filled with the sample data."""
    import db
    import load_seed

    load_seed.load(db.customers_table(), "customers.json")
    load_seed.load(db.products_table(), "products.json")


def load_function(folder):
    """Import functions/<folder>/app.py. All of them are called app, so each
    one gets its own module name here."""
    spec = importlib.util.spec_from_file_location(f"fn_{folder}", ROOT / "functions" / folder / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Workflows:
    """Runs the real ASL files in moto's Step Functions interpreter. Only the
    Lambda call itself is replaced: it runs the real handler in this process."""

    def __init__(self, template):
        self.template = template
        self.client = boto3.client("stepfunctions")
        self.functions = {}
        self.arns = {
            name: self._create(name)
            for name in ("OrderProcessingStateMachine", "ReportingStateMachine")
        }

    def _create(self, logical_id):
        properties = self.template["Resources"][logical_id]["Properties"]
        text = (ROOT / properties["DefinitionUri"]).read_text(encoding="utf-8")
        for key, target in properties["DefinitionSubstitutions"].items():
            if key.endswith("FunctionArn"):
                resource = target.split(".")[0]
                folder = self.template["Resources"][resource]["Properties"]["CodeUri"].split("/")[1]
                self.functions[resource] = load_function(folder)
                target = f"arn:aws:lambda:eu-central-1:123456789012:function:{resource}"
            text = text.replace("${" + key + "}", target)
        # Same retries, shorter waits.
        definition = json.loads(
            text, object_hook=lambda d: {**d, "IntervalSeconds": 1, "BackoffRate": 1.0} if "IntervalSeconds" in d else d
        )
        return self.client.create_state_machine(
            name=logical_id,
            definition=json.dumps(definition),
            roleArn="arn:aws:iam::123456789012:role/test",
        )["stateMachineArn"]

    def invoke(self, env, parameters, region, state_credentials):
        from moto.stepfunctions.parser.asl.component.state.exec.state_task import lambda_eval_utils

        handler = self.functions[parameters["FunctionName"].split(":")[-1]].handler
        try:
            result = json.loads(json.dumps(handler(json.loads(parameters["Payload"]), None)))
        except Exception as error:
            traceback.print_exc()
            payload = {"errorMessage": str(error), "errorType": type(error).__name__}
            raise lambda_eval_utils.LambdaFunctionErrorException("Unhandled", json.dumps(payload)) from error
        env.stack.append({"Payload": result, "StatusCode": 200})

    def start(self, logical_id, event):
        return self.client.start_execution(
            stateMachineArn=self.arns[logical_id], name=str(uuid.uuid4()), input=json.dumps(event)
        )["executionArn"]

    def wait(self, arn):
        for _ in range(600):
            execution = self.client.describe_execution(executionArn=arn)
            if execution["status"] != "RUNNING":
                history = self.client.get_execution_history(executionArn=arn, maxResults=1000)["events"]
                execution["path"] = [
                    e["stateEnteredEventDetails"]["name"] for e in history if "stateEnteredEventDetails" in e
                ]
                return execution
            time.sleep(0.05)
        raise AssertionError("The execution did not finish")

    def upload(self, file_name, body=None):
        """Upload an order and start the workflow with the event S3 would send."""
        body = body if body is not None else (ROOT / "orders" / file_name).read_bytes()
        key = f"orders/{file_name}"
        etag = boto3.client("s3").put_object(Bucket=ORDERS_BUCKET, Key=key, Body=body)["ETag"].strip('"')
        event = {
            "source": "aws.s3",
            "detail-type": "Object Created",
            "detail": {"bucket": {"name": ORDERS_BUCKET}, "object": {"key": key, "etag": etag}},
        }
        return self.start("OrderProcessingStateMachine", event)

    def process(self, file_name, body=None):
        return self.wait(self.upload(file_name, body))

    def report(self, scheduled_time, window_hours=24):
        event = {"scheduledTime": scheduled_time, "windowHours": window_hours}
        return self.wait(self.start("ReportingStateMachine", event))


@pytest.fixture
def workflows(seeded, template, monkeypatch):
    from moto.stepfunctions.parser.asl.component.common.timeouts.timeout import TimeoutSeconds
    from moto.stepfunctions.parser.asl.component.state.exec.state_task import lambda_eval_utils

    # moto waits up to 99999999 s for states without a timeout. Windows refuses
    # waits longer than about 49 days, so use an hour instead.
    monkeypatch.setattr(TimeoutSeconds, "DEFAULT_TIMEOUT_SECONDS", 3600)
    runner = Workflows(template)
    monkeypatch.setattr(lambda_eval_utils, "execute_lambda_function_integration", runner.invoke)
    return runner