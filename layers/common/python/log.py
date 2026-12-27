"""One JSON line per event, so CloudWatch Logs can be searched by orderId."""

import json


def log(event, **fields):
    print(json.dumps({"event": event, **fields}, default=str))
