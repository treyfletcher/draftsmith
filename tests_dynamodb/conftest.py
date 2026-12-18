"""Fixtures for the DynamoDB Local tree: a real client, a real table per test.

Three rules this file enforces, the browser tree's two and one of its own:

* a collection floor — the tree may not shrink below ``COLLECTION_FLOOR``;
* no skips, for any reason — a missing SDK or a missing server is an error;
* loopback only — it refuses to start unless ``DRAFTSMITH_DYNAMODB_ENDPOINT``
  names a loopback endpoint, and refuses again if nothing answers there within
  a bounded wait. Both refusals end the run with a usage error and exit code
  4 before a single test has run. Neither is a skip.

``boto3`` is imported inside the fixtures, never at module scope, so the
offline suite can collect this tree (to compare its contract cases with its
own) without an SDK installed.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from typing import Any

import pytest

from .endpoint import EndpointNotAnswering, EndpointRefused, loopback_endpoint, wait_for_endpoint
from .endpoint import wait_seconds as configured_wait_seconds

pytest.register_assert_rewrite("tests.dynamo_contract")

#: The fewest tests this tree may collect. Raise it when tests are added.
COLLECTION_FLOOR = 51

#: Valid nowhere. DynamoDB Local only needs some credentials to be present;
#: passing these explicitly means whatever is in the environment is never sent.
DUMMY_ACCESS_KEY_ID = "notarealkey"
DUMMY_SECRET_ACCESS_KEY = "notarealsecret"
REGION = "us-east-1"

ENDPOINT_KEY = pytest.StashKey[str]()
WAIT_KEY = pytest.StashKey[float]()
SERVER_KEY = pytest.StashKey[str]()


def pytest_configure(config: pytest.Config) -> None:
    """Refuse to start without a loopback endpoint (an error, not a skip)."""
    try:
        config.stash[ENDPOINT_KEY] = loopback_endpoint(os.environ)
        config.stash[WAIT_KEY] = configured_wait_seconds(os.environ)
    except EndpointRefused as refusal:
        raise pytest.UsageError(f"tests_dynamodb refuses to start: {refusal}") from None


def pytest_collection_finish(session: pytest.Session) -> None:
    """Enforce the floor, then wait for the endpoint — once, with a bound.

    The floor is checked here rather than while items are being modified, so
    it counts what is left after ``-m`` and ``--deselect`` have had their say:
    a narrowed run is refused, not quietly shortened. ``-k`` alone is exempt,
    as in the browser tree, so that one test can be run by hand.

    The CI service container has no health check, so the wait is the health
    check. It is not made when nothing is going to run (``--collect-only``,
    which the offline suite uses to compare the two trees' contract cases).
    """
    config = session.config
    mine = [item for item in session.items if "tests_dynamodb" in str(item.fspath)]
    if len(mine) < COLLECTION_FLOOR and not config.getoption("-k"):
        raise pytest.UsageError(
            f"tests_dynamodb selected {len(mine)} tests; the floor is {COLLECTION_FLOOR}"
        )
    if not mine or config.getoption("collectonly"):
        return
    try:
        config.stash[SERVER_KEY] = wait_for_endpoint(
            config.stash[ENDPOINT_KEY], config.stash[WAIT_KEY]
        )
    except EndpointNotAnswering as failure:
        raise pytest.UsageError(f"tests_dynamodb refuses to start: {failure}") from None


def pytest_report_header(config: pytest.Config) -> str:
    return f"DynamoDB endpoint: {config.stash[ENDPOINT_KEY]} (loopback)"


def pytest_terminal_summary(terminalreporter: Any, config: pytest.Config) -> None:
    """Say what answered, so a log shows which server the contract ran against."""
    if SERVER_KEY in config.stash:
        terminalreporter.write_line(
            f"tests_dynamodb ran against {config.stash[ENDPOINT_KEY]}, "
            f"which identifies itself as: {config.stash[SERVER_KEY]}"
        )


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Iterator[None]:
    outcome = yield
    report = outcome.get_result()  # type: ignore[attr-defined]
    if report.skipped and "tests_dynamodb" in str(item.fspath):
        report.outcome = "failed"
        report.longrepr = "tests_dynamodb allows no skips: " + str(report.longrepr)


@pytest.fixture(scope="session")
def endpoint(pytestconfig: pytest.Config) -> str:
    """The validated loopback endpoint URL."""
    return pytestconfig.stash[ENDPOINT_KEY]


@pytest.fixture(scope="session")
def dynamodb(endpoint: str) -> Any:
    """A ``boto3`` DynamoDB client bound to the loopback endpoint and to
    credentials that are valid nowhere."""
    import boto3
    from botocore.config import Config

    return boto3.client(
        "dynamodb",
        endpoint_url=endpoint,
        region_name=REGION,
        aws_access_key_id=DUMMY_ACCESS_KEY_ID,
        aws_secret_access_key=DUMMY_SECRET_ACCESS_KEY,
        config=Config(
            connect_timeout=2,
            read_timeout=10,
            retries={"total_max_attempts": 2, "mode": "standard"},
        ),
    )


class LocalTable:
    """The contract's ``table`` over DynamoDB Local.

    ``raw``, ``seed`` and ``count`` use operations the store itself never
    calls (``put_item``, ``scan``): they are the test's own view of the table.
    """

    def __init__(self, client: Any, name: str) -> None:
        self.client = client
        self.name = name

    def raw(self, session_id: str) -> dict[str, Any] | None:
        response = self.client.get_item(
            TableName=self.name, Key={"session_id": {"S": session_id}}, ConsistentRead=True
        )
        item: dict[str, Any] | None = response.get("Item")
        return item

    def seed(self, item: dict[str, Any]) -> None:
        self.client.put_item(TableName=self.name, Item=item)

    def count(self) -> int:
        response = self.client.scan(TableName=self.name, Select="COUNT", ConsistentRead=True)
        assert "LastEvaluatedKey" not in response, "a test table outgrew one scan page"
        return int(response["Count"])


@pytest.fixture()
def table(dynamodb: Any) -> Iterator[LocalTable]:
    """One empty table per test, keyed as R75 will key the real one, deleted
    afterwards whatever the test did."""
    name = f"draftsmith-contract-{uuid.uuid4().hex}"
    dynamodb.create_table(
        TableName=name,
        AttributeDefinitions=[{"AttributeName": "session_id", "AttributeType": "S"}],
        KeySchema=[{"AttributeName": "session_id", "KeyType": "HASH"}],
        BillingMode="PAY_PER_REQUEST",
    )
    try:
        dynamodb.get_waiter("table_exists").wait(
            TableName=name, WaiterConfig={"Delay": 1, "MaxAttempts": 30}
        )
        yield LocalTable(dynamodb, name)
    finally:
        dynamodb.delete_table(TableName=name)
