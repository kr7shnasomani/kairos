"""Smoke check of a packaged function, run beside it by tools/lambda_package.sh: `check.py api|connector`.

Sends the events Lambda would send to the emulator in Amazon's image. No network and no real keys, so
it proves the package starts and refuses strangers, not that it reaches the stores.
"""

import base64
import json
import os
import sys
import time
import urllib.request

INVOKE = "http://127.0.0.1:8080/2015-03-31/functions/function/invocations"


def web(method: str, path: str, headers: dict | None = None, query: str = "") -> dict:
    """A function-URL event."""
    http = {"method": method, "path": path, "protocol": "HTTP/1.1", "sourceIp": "203.0.113.9", "userAgent": "check"}
    return {
        "version": "2.0", "routeKey": "$default", "rawPath": path, "rawQueryString": query,
        "headers": {"host": "x.lambda-url.ap-south-1.on.aws", **(headers or {})},
        "requestContext": {
            "accountId": "anonymous", "apiId": "x", "domainName": "x.lambda-url.ap-south-1.on.aws",
            "domainPrefix": "x", "http": http, "requestId": "check", "routeKey": "$default",
            "stage": "$default", "time": "12/Dec/2026:00:00:00 +0000", "timeEpoch": 1797000000000,
        },
        "isBase64Encoded": False,
    }


def send(name: str, event: dict, status: int, contains: str) -> None:
    started = time.time()
    with urllib.request.urlopen(INVOKE, json.dumps(event).encode(), timeout=60) as reply:
        # A streamed reply is its status and headers as JSON, eight zero bytes, then the body.
        head, _, body = reply.read().partition(b"\0" * 8)
    body = body or json.loads(head).get("body", "").encode()  # not streamed: the body sits inside the JSON
    print(f"{name}: {time.time() - started:.2f} s, {head[:60].decode(errors='replace')} {body[:120].decode(errors='replace')}")
    assert json.loads(head)["statusCode"] == status and contains in body.decode(), (name, head, body)


def check_api() -> None:
    send("first request, cold", web("GET", "/health/"), 200, '"status":"ok"')
    send("no token", web("GET", "/assets/"), 401, "")
    send("broken token", web("GET", "/assets/", {"authorization": "Bearer x.y.z"}), 401, "Invalid or expired token")
    # 503, not 401: with no network nobody can fetch the pool's keys to say whether the token is real, so nobody gets in.
    header, claims = (base64.urlsafe_b64encode(json.dumps(part).encode()).decode().rstrip("=") for part in (
        {"alg": "RS256", "kid": "forged"}, {"custom:role": "admin"}))
    send("forged token", web("GET", "/assets/", {"authorization": f"Bearer {header}.{claims}.c2ln"}), 503, "Sign-in check unavailable")
    send("scheduled wake-up", {"source": "kairos.schedule"}, 200, '"neo4j"')

    # The packaged policy, asked the way the API asks it.
    for role, action, allowed in (("admin", "read_audit", True), ("field_worker", "read_audit", False), ("nobody", "write_api", False)):
        question = json.dumps({"input": {"user": {"role": role}, "role": role, "action": action}}).encode()
        request = urllib.request.Request(
            "http://127.0.0.1:8181/v1/data/kairos/authz/allow", question, {"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=5) as reply:
            assert json.load(reply).get("result", False) is allowed, (role, action)
    print("policy: admin allowed, field worker and unknown role refused")


def check_connector() -> None:
    secret = {"x-connector-secret": os.environ["CONNECTOR_SHARED_SECRET"]}
    send("connector, cold", web("GET", "/health"), 200, '"status":"ok"')
    send("no secret", web("GET", "/ot/connectors"), 401, "unauthorized")
    send("with the secret", web("GET", "/ot/query", secret, "asset_id=EQ-101&tag=VIB-1"), 200, '"mock":true')
    send("sample assets packaged, API unreachable", web("POST", "/eam/sync", secret), 200, '"synced":0')


{"api": check_api, "connector": check_connector}[sys.argv[1]]()
