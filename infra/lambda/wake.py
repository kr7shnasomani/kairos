"""kairos-wake: keeps ten copies of kairos-api ready, called every 5 minutes (tools/lambda_deploy.sh).

A copy answers one request at a time and takes 4 to 6 s to start, and a browser sends six at once, so with
one copy ready the first page after a quiet spell waited. The calls must overlap, or one copy takes them all.
"""

from concurrent.futures import ThreadPoolExecutor

import boto3
from botocore.config import Config

COPIES = 10
client = boto3.client("lambda", config=Config(max_pool_connections=COPIES, read_timeout=60, retries={"total_max_attempts": 1}))


def wake(_) -> str:
    try:
        return client.invoke(FunctionName="kairos-api", Payload=b"{}").get("FunctionError", "ok")
    except client.exceptions.TooManyRequestsException:
        return "busy"  # every allowed copy is already at work, so none is cold


def handler(_event, _context) -> list[str]:
    with ThreadPoolExecutor(COPIES) as pool:
        results = list(pool.map(wake, range(COPIES)))
    print(results)
    return results
