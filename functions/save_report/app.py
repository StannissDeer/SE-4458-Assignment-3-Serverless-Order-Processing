"""Store the summary in S3. A retry overwrites the same object."""

import json
import os

import boto3

import db
from log import log


def handler(event, _context):
    summary = event["summary"]
    report = {**summary, "generatedAt": db.now_iso()}
    end = summary["periodEnd"]  # 2026-12-26T20:00:00.000Z
    key = f"reports/{end[:10].replace('-', '/')}/summary-{end[:19].replace(':', '-')}Z.json"
    boto3.client("s3").put_object(
        Bucket=os.environ["REPORTS_BUCKET"],
        Key=key,
        Body=json.dumps(report, indent=2).encode("utf-8"),
        ContentType="application/json",
    )
    log("report_saved", key=key)
    return {"key": key, "report": report}
