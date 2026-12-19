"""R61 (AC22): the store contract over the double, and the double's strictness.

Two things live here.

``TestStoreContractOverTheDouble`` is the shared contract
(``tests/dynamo_contract.py``) run against ``InMemoryDynamoClient``. The same
class body is run against DynamoDB Local from ``tests_dynamodb/``; it is the
agreement of the two runs, not this one alone, that says the double is
faithful.

Everything else pins the other half of R61: the double "implements exactly the
R58 expression set and raises on any expression it does not model". Each
refusal below is a request DynamoDB itself would accept — a projection, a
scan-shaped filter, an unconditional marker, a different arithmetic — so a
double that quietly modelled it would let the store drift outside R58 with
the offline suite still green.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from typing import Any

import pytest

pytest.register_assert_rewrite("tests.dynamo_contract")

from draftsmith.core.models import Session  # noqa: E402
from draftsmith.web import dynamo  # noqa: E402
from draftsmith.web.dynamo import DynamoSessionStore  # noqa: E402
from draftsmith.web.store import StoreUnavailableError  # noqa: E402

from .dynamo_contract import SESSION_ID, DynamoStoreContract  # noqa: E402
from .dynamo_double import (  # noqa: E402
    MARK_CONDITION,
    MARK_UPDATE,
    REPLACE_CONDITION,
    TABLE_NAME,
    WRITE_UPDATE,
    ConditionIgnoringDynamoClient,
    DoubleClientError,
    InMemoryDynamoClient,
    UnmodelledCallError,
    canonical_number,
    normalise,
)


class DoubleTable:
    """The contract's ``table`` over the double: raw access is the dict itself."""

    def __init__(self) -> None:
        self.client = InMemoryDynamoClient()
        self.name = self.client.table_name

    def raw(self, session_id: str) -> dict[str, Any] | None:
        return copy.deepcopy(self.client.items.get(session_id))

    def seed(self, item: dict[str, Any]) -> None:
        self.client.items[item["session_id"]["S"]] = copy.deepcopy(item)

    def count(self) -> int:
        return len(self.client.items)


class TestStoreContractOverTheDouble(DynamoStoreContract):
    @pytest.fixture()
    def table(self) -> Iterator[DoubleTable]:
        table = DoubleTable()
        yield table
        # No contract case may need anything outside R58 — if one did, the
        # double would have refused it and the store would have called that
        # an outage.
        assert table.client.unmodelled == [], table.client.unmodelled


# --- The double refuses what it does not model -------------------------------------

KEY = {"session_id": {"S": SESSION_ID}}
WRITE_NAMES = {"#payload": "payload", "#expires_at": "expires_at", "#version": "version"}
WRITE_VALUES = {":payload": {"S": "{}"}, ":expires_at": {"N": "10"}, ":one": {"N": "1"}}
MARK_NAMES = {"#deliverables_generated": "deliverables_generated", "#session_id": "session_id"}
MARK_VALUES = {":true": {"BOOL": True}}


def put_request(**overrides: Any) -> dict[str, Any]:
    request: dict[str, Any] = {
        "TableName": TABLE_NAME,
        "Key": copy.deepcopy(KEY),
        "UpdateExpression": WRITE_UPDATE,
        "ExpressionAttributeNames": dict(WRITE_NAMES),
        "ExpressionAttributeValues": copy.deepcopy(WRITE_VALUES),
    }
    request.update(overrides)
    return request


def mark_request(**overrides: Any) -> dict[str, Any]:
    request: dict[str, Any] = {
        "TableName": TABLE_NAME,
        "Key": copy.deepcopy(KEY),
        "UpdateExpression": MARK_UPDATE,
        "ConditionExpression": MARK_CONDITION,
        "ExpressionAttributeNames": dict(MARK_NAMES),
        "ExpressionAttributeValues": copy.deepcopy(MARK_VALUES),
    }
    request.update(overrides)
    return request


#: Requests real DynamoDB accepts and R58 does not contain.
UNMODELLED_UPDATES: dict[str, dict[str, Any]] = {
    "a third update expression": put_request(
        UpdateExpression="SET #payload = :payload",
        ExpressionAttributeNames={"#payload": "payload"},
        ExpressionAttributeValues={":payload": {"S": "{}"}},
    ),
    "REMOVE": put_request(
        UpdateExpression="REMOVE #payload",
        ExpressionAttributeNames={"#payload": "payload"},
        ExpressionAttributeValues={},
    ),
    "SET with arithmetic instead of ADD": put_request(
        UpdateExpression=(
            "SET #payload = :payload, #expires_at = :expires_at, #version = #version + :one"
        ),
    ),
    "if_not_exists": put_request(
        UpdateExpression=(
            "SET #payload = if_not_exists(#payload, :payload), "
            "#expires_at = :expires_at ADD #version :one"
        ),
    ),
    "the clauses in the other order": put_request(
        UpdateExpression="ADD #version :one SET #payload = :payload, #expires_at = :expires_at",
    ),
    "the write under the marker's condition": put_request(
        ConditionExpression="attribute_exists(#session_id)",
        ExpressionAttributeNames={**WRITE_NAMES, "#session_id": "session_id"},
    ),
    "the write under attribute_not_exists": put_request(
        ConditionExpression="attribute_not_exists(#version)",
    ),
    "the write under an inequality": put_request(
        ConditionExpression="#version < :expected",
        ExpressionAttributeValues={**WRITE_VALUES, ":expected": {"N": "5"}},
    ),
    "the write under a compound condition": put_request(
        ConditionExpression="#version = :expected AND attribute_exists(#payload)",
        ExpressionAttributeValues={**WRITE_VALUES, ":expected": {"N": "5"}},
    ),
    "the marker without its condition": {
        key: value for key, value in mark_request().items() if key != "ConditionExpression"
    },
    "the marker under the version condition": mark_request(
        ConditionExpression="#version = :expected",
        ExpressionAttributeNames={
            "#deliverables_generated": "deliverables_generated",
            "#version": "version",
        },
        ExpressionAttributeValues={":true": {"BOOL": True}, ":expected": {"N": "1"}},
    ),
    "the marker that also refreshes the expiry": mark_request(
        UpdateExpression="SET #deliverables_generated = :true, #expires_at = :expires_at",
        ExpressionAttributeNames={**MARK_NAMES, "#expires_at": "expires_at"},
        ExpressionAttributeValues={":true": {"BOOL": True}, ":expires_at": {"N": "10"}},
    ),
    "a null condition": put_request(ConditionExpression=None),
    "ReturnValues": put_request(ReturnValues="ALL_NEW"),
    "ReturnValuesOnConditionCheckFailure": put_request(
        ConditionExpression=REPLACE_CONDITION,
        ExpressionAttributeValues={**WRITE_VALUES, ":expected": {"N": "1"}},
        ReturnValuesOnConditionCheckFailure="ALL_OLD",
    ),
    "legacy AttributeUpdates": {
        "TableName": TABLE_NAME,
        "Key": copy.deepcopy(KEY),
        "AttributeUpdates": {"payload": {"Value": {"S": "{}"}, "Action": "PUT"}},
    },
    "a list value": put_request(
        ExpressionAttributeValues={**WRITE_VALUES, ":payload": {"L": [{"S": "{}"}]}},
    ),
    "a map value": put_request(
        ExpressionAttributeValues={**WRITE_VALUES, ":payload": {"M": {"a": {"S": "{}"}}}},
    ),
    "a binary value": put_request(
        ExpressionAttributeValues={**WRITE_VALUES, ":payload": {"B": b"{}"}},
    ),
}


class TestTheDoubleRefusesWhatR58DoesNotContain:
    @pytest.mark.parametrize("name", sorted(UNMODELLED_UPDATES))
    def test_r61_an_update_outside_r58_raises_and_is_recorded(self, name: str) -> None:
        client = InMemoryDynamoClient()
        with pytest.raises(UnmodelledCallError):
            client.update_item(**copy.deepcopy(UNMODELLED_UPDATES[name]))
        assert len(client.unmodelled) == 1
        assert client.items == {}, "a refused call must not have written anything"

    def test_r61_the_three_modelled_updates_are_accepted(self) -> None:
        """The control: the same harness, given R58's own three requests,
        records no refusal — so the parametrized test above is not passing
        because the double refuses everything."""
        client = InMemoryDynamoClient()
        client.update_item(**put_request())
        client.update_item(
            **put_request(
                ConditionExpression=REPLACE_CONDITION,
                ExpressionAttributeValues={**WRITE_VALUES, ":expected": {"N": "1"}},
            )
        )
        client.update_item(**mark_request())
        assert client.unmodelled == []
        assert client.items[SESSION_ID] == {
            "session_id": {"S": SESSION_ID},
            "payload": {"S": "{}"},
            "expires_at": {"N": "10"},
            "version": {"N": "2"},
            "deliverables_generated": {"BOOL": True},
        }

    @pytest.mark.parametrize(
        "extra",
        [
            {"ProjectionExpression": "#p", "ExpressionAttributeNames": {"#p": "payload"}},
            {"AttributesToGet": ["payload"]},
            {"ReturnConsumedCapacity": "TOTAL"},
        ],
        ids=["projection", "attributes-to-get", "consumed-capacity"],
    )
    def test_r61_a_read_with_anything_but_the_three_parameters_raises(
        self, extra: dict[str, Any]
    ) -> None:
        client = InMemoryDynamoClient()
        with pytest.raises(UnmodelledCallError):
            client.get_item(TableName=TABLE_NAME, Key=KEY, ConsistentRead=True, **extra)
        assert len(client.unmodelled) == 1

    @pytest.mark.parametrize("consistent", [False, None, 1, "true"])
    def test_r61_a_read_that_is_not_strongly_consistent_raises(self, consistent: Any) -> None:
        """R58: ``get_item`` with ``ConsistentRead=True``. An eventually
        consistent read after a write is how a conditional update gets
        computed from a stale version."""
        client = InMemoryDynamoClient()
        with pytest.raises(UnmodelledCallError):
            client.get_item(TableName=TABLE_NAME, Key=KEY, ConsistentRead=consistent)

    def test_r61_a_read_without_the_consistency_flag_raises(self) -> None:
        client = InMemoryDynamoClient()
        with pytest.raises(UnmodelledCallError):
            client.get_item(TableName=TABLE_NAME, Key=KEY)

    @pytest.mark.parametrize(
        "extra",
        [
            {
                "ConditionExpression": "attribute_exists(#s)",
                "ExpressionAttributeNames": {"#s": "x"},
            },
            {"ReturnValues": "ALL_OLD"},
        ],
        ids=["conditional-delete", "return-values"],
    )
    def test_r61_a_delete_with_anything_but_table_and_key_raises(
        self, extra: dict[str, Any]
    ) -> None:
        client = InMemoryDynamoClient()
        with pytest.raises(UnmodelledCallError):
            client.delete_item(TableName=TABLE_NAME, Key=KEY, **extra)

    @pytest.mark.parametrize(
        "operation",
        [
            "scan",
            "query",
            "put_item",
            "batch_get_item",
            "batch_write_item",
            "transact_get_items",
            "transact_write_items",
            "execute_statement",
            "batch_execute_statement",
            "execute_transaction",
            "describe_table",
        ],
    )
    def test_r61_no_other_operation_exists_on_the_double(self, operation: str) -> None:
        """R58: "never calls scan, query, batch, transaction or PartiQL
        operations". The double has no such attribute, so a store that tried
        would fail on the lookup, outside the store's own ``try``."""
        assert not hasattr(InMemoryDynamoClient(), operation)

    def test_r61_the_double_has_exactly_the_three_operations(self) -> None:
        public = {
            name
            for name in dir(InMemoryDynamoClient)
            if not name.startswith("_") and callable(getattr(InMemoryDynamoClient, name))
        }
        assert public == {"get_item", "update_item", "delete_item", "operations"}

    def test_r61_whitespace_in_an_expression_does_not_matter(self) -> None:
        """R58: "normative content; whitespace may vary"."""
        client = InMemoryDynamoClient()
        client.update_item(
            **put_request(
                UpdateExpression=(
                    "  SET   #payload = :payload ,\n  #expires_at = :expires_at\n"
                    "  ADD   #version   :one  "
                )
            )
        )
        client.update_item(**mark_request(ConditionExpression=" attribute_exists( #session_id ) "))
        assert client.unmodelled == []
        assert normalise("a  ,b ( c )") == "a,b(c)"

    def test_r61_the_expressions_are_restated_here_not_imported(self) -> None:
        """The double's strings and the store's are separate objects that
        happen to agree today. If the double imported the store's constants,
        changing one of them in the application could never fail a test."""
        import ast
        from pathlib import Path

        from . import dynamo_double

        tree = ast.parse(Path(dynamo_double.__file__).read_text(encoding="utf-8"))
        imported = {
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module
        } | {
            alias.name for node in ast.walk(tree) if isinstance(node, ast.Import)
            for alias in node.names
        }
        assert not any(name.startswith("draftsmith") for name in imported), imported
        assert normalise(dynamo.WRITE_UPDATE_EXPRESSION) == WRITE_UPDATE
        assert normalise(dynamo.REPLACE_CONDITION_EXPRESSION) == REPLACE_CONDITION
        assert normalise(dynamo.MARK_UPDATE_EXPRESSION) == MARK_UPDATE
        assert normalise(dynamo.MARK_CONDITION_EXPRESSION) == MARK_CONDITION


class TestTheDoubleRefusesWhatDynamoDBRefuses:
    """Refusals the real service makes too, reported as it reports them: a
    ``ValidationException``-shaped error, not an unmodelled call."""

    def refused(self, client: InMemoryDynamoClient, **request: Any) -> str:
        with pytest.raises(DoubleClientError) as caught:
            client.update_item(**request)
        assert client.items == {}
        return str(caught.value.response["Error"]["Code"])

    def test_r61_a_placeholder_name_that_is_used_but_not_defined(self) -> None:
        names = {key: value for key, value in WRITE_NAMES.items() if key != "#version"}
        client = InMemoryDynamoClient()
        assert self.refused(client, **put_request(ExpressionAttributeNames=names)) == (
            "ValidationException"
        )

    def test_r61_a_placeholder_value_that_is_used_but_not_defined(self) -> None:
        values = {key: value for key, value in WRITE_VALUES.items() if key != ":one"}
        client = InMemoryDynamoClient()
        assert self.refused(client, **put_request(ExpressionAttributeValues=values)) == (
            "ValidationException"
        )

    @pytest.mark.parametrize(
        "value",
        [{"N": "one"}, {"N": 1}, {"S": 5}, {"BOOL": "true"}, {"S": "a", "N": "1"}, {}, "bare"],
        ids=["unparseable", "int", "s-not-str", "bool-not-bool", "two-types", "none", "bare"],
    )
    def test_r61_a_malformed_attribute_value(self, value: Any) -> None:
        client = InMemoryDynamoClient()
        request = put_request(ExpressionAttributeValues={**WRITE_VALUES, ":expires_at": value})
        assert self.refused(client, **request) == "ValidationException"

    def test_r61_add_with_an_operand_that_is_not_a_number(self) -> None:
        client = InMemoryDynamoClient()
        request = put_request(ExpressionAttributeValues={**WRITE_VALUES, ":one": {"S": "1"}})
        assert self.refused(client, **request) == "ValidationException"

    def test_r61_a_write_aimed_at_the_key_attribute(self) -> None:
        client = InMemoryDynamoClient()
        request = put_request(ExpressionAttributeNames={**WRITE_NAMES, "#payload": "session_id"})
        assert self.refused(client, **request) == "ValidationException"

    def test_r61_two_placeholders_naming_one_attribute(self) -> None:
        client = InMemoryDynamoClient()
        request = put_request(ExpressionAttributeNames={**WRITE_NAMES, "#payload": "version"})
        assert self.refused(client, **request) == "ValidationException"

    @pytest.mark.parametrize(
        "key",
        [
            {},
            {"session_id": {"N": "1"}},
            {"session_id": {"S": "x"}, "sort": {"S": "y"}},
            {"id": {"S": "x"}},
            {"session_id": "bare"},
            {"session_id": {"S": 5}},
        ],
        ids=["empty", "wrong-type", "extra-attribute", "wrong-name", "untyped", "not-a-string"],
    )
    def test_r61_a_key_that_does_not_match_the_table_schema(self, key: dict[str, Any]) -> None:
        client = InMemoryDynamoClient()
        for call, extra in (
            (client.get_item, {"ConsistentRead": True}),
            (client.delete_item, {}),
        ):
            with pytest.raises(DoubleClientError) as caught:
                call(TableName=TABLE_NAME, Key=key, **extra)
            assert caught.value.response["Error"]["Code"] == "ValidationException"

    @pytest.mark.parametrize(
        "session_id",
        ["", "k" * 2049, "\U0001f600" * 512 + "a", "\u00e9" * 1025],
        ids=["empty", "2049-ascii", "2049-mixed", "2050-two-byte"],
    )
    def test_r61_a_key_outside_dynamodbs_bounds(self, session_id: str) -> None:
        """AWS documents a partition-key string as 1 to 2048 bytes. The double
        refuses anything else, on every operation, with a validation error and
        never as a failed condition — which is what makes the store's "no call
        for an impossible id" shortcut observable from the outside: without
        it, R60 turns this refusal into a 503 (see
        ``test_r60_without_the_shortcut_such_an_id_would_have_been_an_outage``).

        This is deliberately not a case of the shared contract. Whether
        DynamoDB Local enforces the same bounds could not be run where this
        was written, and the store never sends such a key to find out.
        """
        client = InMemoryDynamoClient()
        key = {"session_id": {"S": session_id}}
        calls = (
            lambda: client.get_item(TableName=TABLE_NAME, Key=key, ConsistentRead=True),
            lambda: client.delete_item(TableName=TABLE_NAME, Key=key),
            lambda: client.update_item(**put_request(Key=key)),
            lambda: client.update_item(**mark_request(Key=key)),
        )
        for call in calls:
            with pytest.raises(DoubleClientError) as caught:
                call()
            assert caught.value.response["Error"]["Code"] == "ValidationException"
        assert client.items == {} and client.unmodelled == []

    def test_r61_add_onto_an_attribute_that_is_not_a_number(self) -> None:
        client = InMemoryDynamoClient()
        client.items[SESSION_ID] = {"session_id": {"S": SESSION_ID}, "version": {"S": "1"}}
        with pytest.raises(DoubleClientError) as caught:
            client.update_item(**put_request())
        assert caught.value.response["Error"]["Code"] == "ValidationException"

    def test_r61_the_version_comparison_is_typed(self) -> None:
        """``#version = :expected`` with a string operand never equals a
        number, whatever the digits."""
        client = InMemoryDynamoClient()
        client.update_item(**put_request())
        with pytest.raises(DoubleClientError) as caught:
            client.update_item(
                **put_request(
                    ConditionExpression=REPLACE_CONDITION,
                    ExpressionAttributeValues={**WRITE_VALUES, ":expected": {"S": "1"}},
                )
            )
        assert caught.value.response["Error"]["Code"] == "ConditionalCheckFailedException"

    @pytest.mark.parametrize(
        ("given", "kept"),
        [("1", "1"), ("01", "1"), ("1.0", "1"), ("1e2", "100"), ("1.50", "1.5"), ("-0", "0")],
    )
    def test_r61_numbers_are_kept_in_canonical_form(self, given: str, kept: str) -> None:
        assert canonical_number(given) == kept


class TestTheStoreNeverLeavesR58:
    """The store side of the same statement, checked against the strict double."""

    def test_r58_every_store_operation_is_modelled(self) -> None:
        client = InMemoryDynamoClient()
        store = DynamoSessionStore(client, TABLE_NAME, clock=lambda: 1000.0)
        store.put(Session(session_id=SESSION_ID))
        store.replace(Session(session_id=SESSION_ID), expected_version=1)
        store.load(SESSION_ID)
        store.get(SESSION_ID)
        store.mark_deliverables_generated(SESSION_ID)
        store.delete(SESSION_ID)
        store.purge_expired()
        assert client.unmodelled == []
        assert client.operations() == [
            "update_item",
            "update_item",
            "get_item",
            "get_item",
            "update_item",
            "delete_item",
        ]

    def test_r61_an_unmodelled_call_from_the_store_cannot_hide_as_an_outage(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Why ``unmodelled`` is recorded and not only raised. A store that
        sends something outside R58 gets ``UnmodelledCallError`` from the
        double — and R60 turns *every* client exception into
        ``StoreUnavailableError``. Without the record, that is
        indistinguishable from a test of the 503 path."""
        monkeypatch.setattr(
            dynamo, "MARK_UPDATE_EXPRESSION", "SET #deliverables_generated = :true REMOVE #x"
        )
        client = InMemoryDynamoClient()
        store = DynamoSessionStore(client, TABLE_NAME)
        store.put(Session(session_id=SESSION_ID))
        with pytest.raises(StoreUnavailableError):
            store.mark_deliverables_generated(SESSION_ID)
        assert len(client.unmodelled) == 1


class TestTheConditionIgnoringVariant:
    """The deliberately unfaithful double used as AC19's control. It must
    fail the contract — if it passed, the contract could not tell a
    conditional write from an unconditional one."""

    def test_r61_it_lets_a_stale_replace_through(self) -> None:
        client = ConditionIgnoringDynamoClient()
        store = DynamoSessionStore(client, TABLE_NAME)
        store.put(Session(session_id=SESSION_ID))
        store.replace(Session(session_id=SESSION_ID), expected_version=99)
        assert client.items[SESSION_ID]["version"] == {"N": "2"}

    def test_r61_it_fails_the_contract_cases_about_conditions(self) -> None:
        table = DoubleTable()
        table.client = ConditionIgnoringDynamoClient()
        contract = DynamoStoreContract()
        failed = []
        stale = contract.test_contract_replace_at_any_other_version_conflicts_and_writes_nothing
        absent = contract.test_contract_replace_of_an_absent_item_conflicts_and_creates_nothing
        unmarked = contract.test_contract_marking_an_absent_item_returns_false_and_creates_nothing
        race = contract.test_contract_two_writers_from_one_read_cannot_both_win
        for case in (
            lambda: stale(table, 3),
            lambda: absent(table),
            lambda: unmarked(table),
            lambda: race(table),
        ):
            table.client.items.clear()
            try:
                case()
            except BaseException as error:  # pytest.raises failing is not an Exception
                failed.append(type(error).__name__)
        assert len(failed) == 4, failed
