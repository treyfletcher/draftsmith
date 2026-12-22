"""Shared builders for the smoke-check tests (R87, AC31).

``hosting/smoke.py`` judges answers it gets through a *transport*:
``(method, path, body, headers) -> Response``. Here the transports are
in-process. An **origin** is the hosted app — through ``TestClient``, or
through the real Lambda entry module as Function URL events — and an
:class:`Edge` stands in front of it the way CloudFront does in the parts
the smoke check observes:

* it refuses (403) a POST whose ``x-amz-content-sha256`` is not the SHA-256
  of the exact body it carries, as CloudFront's SigV4 signing for a Lambda
  origin would (A14) — so a walkthrough that passes has sent the right
  digest on every POST;
* it adds ``X-Cache``: ``Miss from cloudfront`` everywhere, except that a
  repeated ``/static/*`` path is a ``Hit`` — the behaviour R78 configures.

Each knob turns one of those into a deployment that is wrong in a way a
check must see.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import ModuleType
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from .hosted_helpers import decoded_body, function_url_event

Origin = Callable[[str, str, "bytes | None", Mapping[str, str]], Any]


def app_origin(smoke: ModuleType, app: FastAPI) -> Origin:
    http = TestClient(app)

    def send(method: str, path: str, body: bytes | None, headers: Mapping[str, str]) -> Any:
        answer = http.request(method, path, content=body, headers=dict(headers))
        found: dict[str, list[str]] = {}
        for name, value in answer.headers.multi_items():
            found.setdefault(name.lower(), []).append(value)
        return smoke.Response(answer.status_code, found, answer.content)

    return send


def lambda_origin(smoke: ModuleType, entry: ModuleType, client: Any, environ: Any) -> Origin:
    """The hosted app as the function runs it: the entry module's handler,
    driven by canned Function URL events (payload format 2.0)."""
    handler = entry.create_handler(environ, client)

    def send(method: str, path: str, body: bytes | None, headers: Mapping[str, str]) -> Any:
        event = function_url_event(
            method, path, body=body, base64_body=body is not None, headers=dict(headers)
        )
        result = handler(event, None)
        found: dict[str, list[str]] = {}
        for name, value in (result.get("headers") or {}).items():
            found.setdefault(str(name).lower(), []).append(str(value))
        for name, values in (result.get("multiValueHeaders") or {}).items():
            found.setdefault(str(name).lower(), []).extend(str(v) for v in values)
        return smoke.Response(int(result["statusCode"]), found, decoded_body(result))

    return send


@dataclass
class Edge:
    """CloudFront, as far as the smoke check can see it."""

    smoke: ModuleType
    origin: Origin
    #: verify the signed-payload digest on POSTs (A14)
    check_digest: bool = True
    #: a non-static response reported as an edge hit
    api_hit: bool = False
    #: static responses never reported as hits (the L2 control must see it)
    static_never_hits: bool = False
    #: drop X-Cache from every response
    no_x_cache: bool = False
    #: rewrite every response's headers: name -> values (None removes)
    header_override: dict[str, list[str] | None] = field(default_factory=dict)
    #: every request, as (method, path, body, headers)
    requests: list[tuple[str, str, bytes | None, dict[str, str]]] = field(default_factory=list)
    _seen: set[str] = field(default_factory=set)

    def __call__(
        self, method: str, path: str, body: bytes | None, headers: Mapping[str, str]
    ) -> Any:
        self.requests.append((method, path, body, dict(headers)))
        if self.check_digest and method == "POST":
            digest = hashlib.sha256(body if body is not None else b"").hexdigest()
            if dict(headers).get("x-amz-content-sha256") != digest:
                return self.smoke.Response(403, {"x-cache": ["Error from cloudfront"]}, b"")
        answer = self.origin(method, path, body, headers)
        found = {name: list(values) for name, values in answer.headers.items()}
        static = path.startswith("/static/")
        if static:
            hit = path in self._seen and not self.static_never_hits
            self._seen.add(path)
        else:
            hit = self.api_hit
        if not self.no_x_cache:
            found["x-cache"] = ["Hit from cloudfront" if hit else "Miss from cloudfront"]
        for name, values in self.header_override.items():
            if values is None:
                found.pop(name, None)
            else:
                found[name] = list(values)
        return self.smoke.Response(answer.status, found, answer.body)


def refusing_origin(smoke: ModuleType, status: int = 403) -> Callable[..., Any]:
    """The Function URL as AWS_IAM authorization answers an unsigned request."""

    def send(method: str, path: str, body: bytes | None, headers: Mapping[str, str]) -> Any:
        return smoke.Response(status, {}, b'{"Message":"Forbidden"}')

    return send


DISTRIBUTION_ARN = "arn:aws:cloudfront::123456789012:distribution/EDFDVBD6EXAMPLE"
EXECUTION_ROLE_ARN = "arn:aws:iam::123456789012:role/draftsmith-demo-exec"
LOG_GROUP = "/aws/lambda/draftsmith-demo"


def policy_statement(action: str, **changes: Any) -> dict[str, Any]:
    """One statement of the resource policy as Lambda's get-policy returns it."""
    statement: dict[str, Any] = {
        "Sid": action.split(":")[1],
        "Effect": "Allow",
        "Principal": {"Service": "cloudfront.amazonaws.com"},
        "Action": action,
        "Resource": "arn:aws:lambda:us-east-1:123456789012:function:draftsmith-demo",
        "Condition": {"ArnLike": {"AWS:SourceArn": DISTRIBUTION_ARN}},
    }
    if action == "lambda:InvokeFunctionUrl":
        statement["Condition"]["StringEquals"] = {"lambda:FunctionUrlAuthType": "AWS_IAM"}
    statement.update(changes)
    return statement


def evidence(**overrides: Any) -> dict[str, Any]:
    """The nine documents of a compliant deployment, as the workflow writes them."""
    import json

    documents: dict[str, Any] = {
        "outputs.json": {
            "distribution_arn": {"value": DISTRIBUTION_ARN, "type": "string"},
            "distribution_domain_name": {"value": "d111111abcdef8.cloudfront.net"},
            "function_url": {"value": "https://abc.lambda-url.us-east-1.on.aws/"},
            "log_group_name": {"value": LOG_GROUP},
        },
        "variables.json": {
            "reserved_concurrency": {"value": 5},
            "max_read_request_units": {"value": 50},
            "max_write_request_units": {"value": 25},
            "log_retention_days": {"value": 14},
            "execution_role_arn": {"value": EXECUTION_ROLE_ARN},
            "custom_domain": {"value": ""},
            "demo_enabled": {"value": True},
        },
        "function-url-config.json": {"AuthType": "AWS_IAM", "InvokeMode": "BUFFERED"},
        "function-policy.json": {
            "Policy": json.dumps(
                {
                    "Version": "2012-10-17",
                    "Id": "default",
                    "Statement": [
                        policy_statement("lambda:InvokeFunctionUrl"),
                        policy_statement("lambda:InvokeFunction"),
                    ],
                }
            )
        },
        "function-configuration.json": {
            "FunctionName": "draftsmith-demo",
            "Role": EXECUTION_ROLE_ARN,
            "Environment": {"Variables": {"DRAFTSMITH_SESSIONS_TABLE": "draftsmith-demo-sessions"}},
        },
        "function-concurrency.json": {"ReservedConcurrentExecutions": 5},
        "table.json": {
            "Table": {
                "TableName": "draftsmith-demo-sessions",
                "OnDemandThroughput": {"MaxReadRequestUnits": 50, "MaxWriteRequestUnits": 25},
            }
        },
        "table-ttl.json": {
            "TimeToLiveDescription": {"TimeToLiveStatus": "ENABLED", "AttributeName": "expires_at"}
        },
        "log-groups.json": {"logGroups": [{"logGroupName": LOG_GROUP, "retentionInDays": 14}]},
    }
    documents.update(overrides)
    return documents
