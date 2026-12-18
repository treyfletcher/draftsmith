"""The store contract, written once (R61, AC22).

``DynamoSessionStore`` is correct only if DynamoDB means by four expression
strings what the store assumes. The offline suite cannot know that: it runs
the store over ``tests/dynamo_double.py``, and a store and a double written by
the same project can agree with each other and both be wrong. So the
assumptions are written down here as tests that never mention which backend
they run against, and the same class is collected twice:

* ``tests/test_r61_dynamo_double.py`` — over the double, offline, every run;
* ``tests_dynamodb/test_store_contract.py`` — over DynamoDB Local through
  ``boto3``, in the blocking ``dynamodb`` CI job.

A case that passes against the double and fails against DynamoDB Local is the
double being too lenient or simply wrong, and that is the finding the second
tree exists to produce. ``tests/test_dynamodb_suite_wiring.py`` fails if the
two trees stop collecting the same cases.

Each subclass supplies one fixture, ``table``, with:

``client``
    a ``DynamoClient`` for one empty table whose only key is ``session_id``;
``name``
    that table's name;
``raw(session_id)``
    the item as stored, in wire shape, or ``None`` — read by a path that is
    not the store's;
``seed(item)``
    write an item verbatim, by a path that is not the store's;
``count()``
    how many items the table holds.

Nothing here imports the double or an SDK.
"""

from __future__ import annotations

from typing import Any, Protocol

import pytest

from draftsmith.core.models import Session, StageId
from draftsmith.llm.client import Message
from draftsmith.web.dynamo import DynamoSessionStore
from draftsmith.web.store import SessionConflictError, SessionRecord

#: A wall-clock instant with a fractional part, so flooring is visible (R57).
NOW = 1_800_000_000.75
TTL = 3600

#: The whole-second expiry of a write made at ``NOW``.
EXPIRES = 1_800_003_600

SESSION_ID = "0b0e7a52-5d0c-4a8e-9f43-2f7a5c1d9e11"
OTHER_ID = "5f1c9d0a-7b44-4a43-8a6e-0f6f8e2b7c22"


class Table(Protocol):
    """What each tree's ``table`` fixture hands the contract."""

    client: Any
    name: str

    def raw(self, session_id: str) -> dict[str, Any] | None: ...

    def seed(self, item: dict[str, Any]) -> None: ...

    def count(self) -> int: ...


class Clock:
    """A hand-set wall clock."""

    def __init__(self, now: float = NOW) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def session(session_id: str = SESSION_ID, *answers: str) -> Session:
    """A session whose transcript holds ``answers``, so two writes differ."""
    return Session(
        session_id=session_id,
        transcript=[Message(role="user", content=answer) for answer in answers],
    )


def store_over(table: Table, clock: Clock | None = None) -> DynamoSessionStore:
    return DynamoSessionStore(
        table.client, table.name, ttl_seconds=TTL, clock=clock if clock is not None else Clock()
    )


def number(item: dict[str, Any], attribute: str) -> int:
    """An ``N`` attribute as an int, insisting on the plain form the store reads back."""
    value = item[attribute]
    assert set(value) == {"N"}, value
    assert value["N"].isascii() and value["N"].isdigit(), value
    return int(value["N"])


def error_code(error: BaseException) -> object:
    """The AWS error code an exception carries, read as the store reads it."""
    return getattr(error, "response", {}).get("Error", {}).get("Code")


class DynamoStoreContract:
    """Backend behaviour ``DynamoSessionStore`` depends on. Subclass per backend."""

    # -- get_item ---------------------------------------------------------------

    def test_contract_reading_an_absent_item_returns_no_item_key(self, table: Table) -> None:
        response = table.client.get_item(
            TableName=table.name, Key={"session_id": {"S": SESSION_ID}}, ConsistentRead=True
        )
        assert "Item" not in response
        assert store_over(table).load(SESSION_ID) is None
        assert store_over(table).get(SESSION_ID) is None

    def test_contract_a_stored_item_reads_back_in_wire_shape(self, table: Table) -> None:
        store_over(table).put(session(SESSION_ID, "first"))
        response = table.client.get_item(
            TableName=table.name, Key={"session_id": {"S": SESSION_ID}}, ConsistentRead=True
        )
        item = response["Item"]
        assert item == table.raw(SESSION_ID)
        assert {name: next(iter(value)) for name, value in item.items()} == {
            "session_id": "S",
            "payload": "S",
            "version": "N",
            "expires_at": "N",
        }
        assert item["session_id"] == {"S": SESSION_ID}
        assert item["payload"] == {"S": session(SESSION_ID, "first").model_dump_json()}

    # -- put: SET … ADD #version :one, unconditional -------------------------------

    def test_contract_the_first_put_creates_the_item_at_version_1(self, table: Table) -> None:
        """``ADD`` on an attribute that does not exist starts from zero."""
        assert table.count() == 0
        store_over(table).put(session())
        item = table.raw(SESSION_ID)
        assert item is not None
        assert set(item) == {"session_id", "payload", "version", "expires_at"}
        assert number(item, "version") == 1
        assert number(item, "expires_at") == EXPIRES
        assert table.count() == 1

    def test_contract_every_put_adds_exactly_one_to_the_version(self, table: Table) -> None:
        store = store_over(table)
        seen = []
        for answers in (("a",), ("a", "b"), ("a", "b", "c"), ("a", "b", "c", "d")):
            store.put(session(SESSION_ID, *answers))
            item = table.raw(SESSION_ID)
            assert item is not None
            seen.append(number(item, "version"))
        assert seen == [1, 2, 3, 4]
        record = store.load(SESSION_ID)
        assert record is not None
        assert record.version == 4

    def test_contract_put_overwrites_the_payload_and_refreshes_the_expiry(
        self, table: Table
    ) -> None:
        clock = Clock()
        store = store_over(table, clock)
        store.put(session(SESSION_ID, "first"))
        clock.now = NOW + 600
        store.put(session(SESSION_ID, "first", "second"))
        item = table.raw(SESSION_ID)
        assert item is not None
        assert item["payload"] == {"S": session(SESSION_ID, "first", "second").model_dump_json()}
        assert number(item, "expires_at") == EXPIRES + 600
        assert table.count() == 1

    def test_contract_put_is_unconditional_whatever_the_stored_version(self, table: Table) -> None:
        store = store_over(table)
        for _ in range(3):
            store.put(session(SESSION_ID, "x"))
        store.put(session(SESSION_ID, "overwritten without a condition"))
        record = store.load(SESSION_ID)
        assert record is not None
        assert record.version == 4
        assert record.session == session(SESSION_ID, "overwritten without a condition")

    def test_contract_items_are_independent_of_each_other(self, table: Table) -> None:
        store = store_over(table)
        store.put(session(SESSION_ID, "one"))
        store.put(session(OTHER_ID, "two"))
        store.put(session(OTHER_ID, "two", "three"))
        first, second = store.load(SESSION_ID), store.load(OTHER_ID)
        assert first is not None and second is not None
        assert (first.version, second.version) == (1, 2)
        assert first.session.session_id == SESSION_ID
        assert second.session.session_id == OTHER_ID
        assert table.count() == 2

    # -- replace: the same write, if #version = :expected --------------------------

    def test_contract_replace_at_the_stored_version_writes_and_bumps(self, table: Table) -> None:
        clock = Clock()
        store = store_over(table, clock)
        store.put(session(SESSION_ID, "first"))
        clock.now = NOW + 60
        store.replace(session(SESSION_ID, "first", "second"), expected_version=1)
        item = table.raw(SESSION_ID)
        assert item is not None
        assert number(item, "version") == 2
        assert number(item, "expires_at") == EXPIRES + 60
        assert item["payload"] == {"S": session(SESSION_ID, "first", "second").model_dump_json()}

    @pytest.mark.parametrize("stale", [0, 1, 3, 20])
    def test_contract_replace_at_any_other_version_conflicts_and_writes_nothing(
        self, table: Table, stale: int
    ) -> None:
        clock = Clock()
        store = store_over(table, clock)
        store.put(session(SESSION_ID, "first"))
        store.put(session(SESSION_ID, "first", "second"))
        before = table.raw(SESSION_ID)
        clock.now = NOW + 60
        with pytest.raises(SessionConflictError):
            store.replace(session(SESSION_ID, "the loser's write"), expected_version=stale)
        assert table.raw(SESSION_ID) == before

    def test_contract_the_condition_can_hold(self, table: Table) -> None:
        """The control for the case above: version 2 is the one that is stored."""
        store = store_over(table)
        store.put(session(SESSION_ID, "first"))
        store.put(session(SESSION_ID, "first", "second"))
        store.replace(session(SESSION_ID, "the winner's write"), expected_version=2)
        record = store.load(SESSION_ID)
        assert record == SessionRecord(
            session=session(SESSION_ID, "the winner's write"),
            version=3,
            deliverables_generated=False,
        )

    def test_contract_replace_of_an_absent_item_conflicts_and_creates_nothing(
        self, table: Table
    ) -> None:
        """A condition on a missing attribute is false; the ``ADD`` must not run."""
        with pytest.raises(SessionConflictError):
            store_over(table).replace(session(), expected_version=0)
        with pytest.raises(SessionConflictError):
            store_over(table).replace(session(), expected_version=1)
        assert table.raw(SESSION_ID) is None
        assert table.count() == 0

    def test_contract_a_failed_condition_is_reported_by_its_error_code(self, table: Table) -> None:
        """What R60 reads: ``exc.response["Error"]["Code"]``, straight from the client."""
        store_over(table).put(session())
        with pytest.raises(Exception) as caught:
            table.client.update_item(
                TableName=table.name,
                Key={"session_id": {"S": SESSION_ID}},
                UpdateExpression=(
                    "SET #payload = :payload, #expires_at = :expires_at ADD #version :one"
                ),
                ConditionExpression="#version = :expected",
                ExpressionAttributeNames={
                    "#payload": "payload",
                    "#expires_at": "expires_at",
                    "#version": "version",
                },
                ExpressionAttributeValues={
                    ":payload": {"S": "{}"},
                    ":expires_at": {"N": "1"},
                    ":one": {"N": "1"},
                    ":expected": {"N": "7"},
                },
            )
        assert error_code(caught.value) == "ConditionalCheckFailedException"

    def test_contract_two_writers_from_one_read_cannot_both_win(self, table: Table) -> None:
        """Two store objects, as two processes would hold: one read each, then
        both write. Exactly one write lands."""
        store_over(table).put(session(SESSION_ID, "question"))
        first, second = store_over(table), store_over(table)
        read_by_first, read_by_second = first.load(SESSION_ID), second.load(SESSION_ID)
        assert read_by_first is not None and read_by_second is not None
        first.replace(
            session(SESSION_ID, "question", "first"), expected_version=read_by_first.version
        )
        with pytest.raises(SessionConflictError):
            second.replace(
                session(SESSION_ID, "question", "second"),
                expected_version=read_by_second.version,
            )
        stored = store_over(table).load(SESSION_ID)
        assert stored is not None
        assert stored.session == session(SESSION_ID, "question", "first")
        assert stored.version == 2
        # Sent again against what is stored now, the loser's write succeeds.
        second.replace(
            session(SESSION_ID, "question", "first", "second"), expected_version=stored.version
        )
        final = store_over(table).load(SESSION_ID)
        assert final is not None and final.version == 3

    # -- the marker: SET #deliverables_generated = :true if attribute_exists --------

    def test_contract_marking_an_existing_item_sets_a_true_bool_and_nothing_else(
        self, table: Table
    ) -> None:
        clock = Clock()
        store = store_over(table, clock)
        store.put(session(SESSION_ID, "first"))
        before = table.raw(SESSION_ID)
        assert before is not None
        clock.now = NOW + 900
        assert store.mark_deliverables_generated(SESSION_ID) is True
        after = table.raw(SESSION_ID)
        assert after == {**before, "deliverables_generated": {"BOOL": True}}
        record = store.load(SESSION_ID)
        assert record is not None
        assert record.deliverables_generated is True
        assert record.version == 1

    def test_contract_an_unmarked_item_reads_as_not_generated(self, table: Table) -> None:
        store = store_over(table)
        store.put(session())
        record = store.load(SESSION_ID)
        assert record is not None
        assert record.deliverables_generated is False

    def test_contract_marking_an_absent_item_returns_false_and_creates_nothing(
        self, table: Table
    ) -> None:
        store = store_over(table)
        store.put(session(OTHER_ID))
        assert store.mark_deliverables_generated(SESSION_ID) is False
        assert table.raw(SESSION_ID) is None
        assert table.count() == 1

    def test_contract_marking_twice_changes_nothing_the_second_time(self, table: Table) -> None:
        store = store_over(table)
        store.put(session())
        assert store.mark_deliverables_generated(SESSION_ID) is True
        once = table.raw(SESSION_ID)
        assert store.mark_deliverables_generated(SESSION_ID) is True
        assert table.raw(SESSION_ID) == once

    def test_contract_a_later_write_keeps_the_marker(self, table: Table) -> None:
        """``SET`` touches the attributes it names and no others."""
        store = store_over(table)
        store.put(session(SESSION_ID, "first"))
        store.mark_deliverables_generated(SESSION_ID)
        store.replace(session(SESSION_ID, "first", "second"), expected_version=1)
        store.put(session(SESSION_ID, "first", "second", "third"))
        item = table.raw(SESSION_ID)
        assert item is not None
        assert item["deliverables_generated"] == {"BOOL": True}
        assert number(item, "version") == 3

    # -- delete_item ----------------------------------------------------------------

    def test_contract_delete_removes_the_item(self, table: Table) -> None:
        store = store_over(table)
        store.put(session())
        store.put(session(OTHER_ID))
        store.delete(SESSION_ID)
        assert table.raw(SESSION_ID) is None
        assert store.load(SESSION_ID) is None
        assert table.raw(OTHER_ID) is not None
        assert table.count() == 1

    def test_contract_deleting_an_absent_item_is_not_an_error(self, table: Table) -> None:
        store_over(table).delete(SESSION_ID)
        assert table.count() == 0

    def test_contract_a_deleted_session_starts_again_at_version_1(self, table: Table) -> None:
        store = store_over(table)
        store.put(session())
        store.put(session())
        store.mark_deliverables_generated(SESSION_ID)
        store.delete(SESSION_ID)
        store.put(session())
        item = table.raw(SESSION_ID)
        assert item is not None
        assert number(item, "version") == 1
        assert "deliverables_generated" not in item

    # -- what is stored is what comes back ---------------------------------------------

    @pytest.mark.parametrize(
        "text",
        [
            "plain ASCII",
            "naïve café — “quoted”",
            "\U0001f600\U0001f680 four-byte \U00010348",
            'a "quoted" \\ back\\slash and a\nnew line\tand tab',
            "#payload :payload SET ADD attribute_exists(#session_id)",
            "payload version expires_at session_id TTL status name",
            "",
        ],
        ids=["ascii", "latin", "astral", "escapes", "expression-like", "reserved-words", "empty"],
    )
    def test_contract_text_round_trips_exactly(self, table: Table, text: str) -> None:
        """Stored text is a value, never part of an expression (R58)."""
        store = store_over(table)
        written = session(SESSION_ID, text, text)
        store.put(written)
        record = store.load(SESSION_ID)
        assert record is not None
        assert record.session == written
        item = table.raw(SESSION_ID)
        assert item is not None
        assert item["payload"]["S"] == written.model_dump_json()

    def test_contract_the_worst_case_payload_round_trips(self, table: Table) -> None:
        """Three answers of 4000 four-byte characters: about 48 KB of text."""
        answers = [character * 4000 for character in ("\U0001f600", "\U00010348", "\U0001f680")]
        written = session(SESSION_ID, *answers)
        assert len(written.model_dump_json().encode("utf-8")) > 48_000
        store = store_over(table)
        store.put(written)
        store.replace(written, expected_version=1)
        record = store.load(SESSION_ID)
        assert record is not None
        assert record.session == written
        assert record.version == 2

    def test_contract_a_completed_session_round_trips(self, table: Table) -> None:
        written = Session(session_id=SESSION_ID, stage=StageId.COMPLETE, interview_turns=4)
        store = store_over(table)
        store.put(written)
        assert store.get(SESSION_ID) == written

    def test_contract_an_item_with_an_attribute_the_store_never_wrote_is_still_read(
        self, table: Table
    ) -> None:
        store = store_over(table)
        store.put(session(SESSION_ID, "kept"))
        item = table.raw(SESSION_ID)
        assert item is not None
        table.seed({**item, "added_by_an_operator": {"S": "ignored"}})
        record = store.load(SESSION_ID)
        assert record is not None
        assert record.session == session(SESSION_ID, "kept")
        # And a write through the store leaves the foreign attribute alone.
        store.replace(session(SESSION_ID, "kept", "more"), expected_version=1)
        after = table.raw(SESSION_ID)
        assert after is not None
        assert after["added_by_an_operator"] == {"S": "ignored"}

    def test_contract_a_seeded_item_is_read_exactly_as_seeded(self, table: Table) -> None:
        """The premise of every "invalid item" test: ``seed`` really writes
        what it is given, and the store really reads that."""
        seeded = {
            "session_id": {"S": SESSION_ID},
            "payload": {"S": session(SESSION_ID, "seeded").model_dump_json()},
            "version": {"N": "41"},
            "expires_at": {"N": str(EXPIRES)},
            "deliverables_generated": {"BOOL": True},
        }
        table.seed(seeded)
        assert table.raw(SESSION_ID) == seeded
        assert store_over(table).load(SESSION_ID) == SessionRecord(
            session=session(SESSION_ID, "seeded"), version=41, deliverables_generated=True
        )
        store_over(table).replace(session(SESSION_ID, "seeded", "next"), expected_version=41)
        after = table.raw(SESSION_ID)
        assert after is not None
        assert number(after, "version") == 42

    # -- keys ---------------------------------------------------------------------------

    @pytest.mark.parametrize(
        "session_id",
        ["k" * 2048, "\u00e9" * 1024, "\U0001f600" * 512, "a", "with space/and?odd#chars%2f.."],
        ids=["2048-ascii", "2048-two-byte", "2048-four-byte", "one-byte", "odd-characters"],
    )
    def test_contract_any_id_the_store_calls_possible_is_storable(
        self, table: Table, session_id: str
    ) -> None:
        """The store answers "absent" without a call for ids outside 1..2048
        bytes (R59). That shortcut is only safe if every id *inside* the bound
        really can be a key — otherwise it would be hiding a different limit."""
        assert 1 <= len(session_id.encode("utf-8")) <= 2048
        store = store_over(table)
        store.put(session(session_id, "stored under a long key"))
        record = store.load(session_id)
        assert record is not None
        assert record.session.session_id == session_id
        assert store.mark_deliverables_generated(session_id) is True
        store.delete(session_id)
        assert store.load(session_id) is None

    @pytest.mark.parametrize(
        "session_id",
        ["", "k" * 2049, "\U0001f600" * 512 + "a"],
        ids=["empty", "2049", "2049-mixed"],
    )
    def test_contract_the_backend_refuses_a_key_outside_the_bounds(
        self, table: Table, session_id: str
    ) -> None:
        """Why the shortcut exists: asked directly, the backend rejects such a
        key — and not as a failed condition, so through R60 it would have been
        a retryable 503 that any visitor could provoke."""
        for call, arguments in (
            (table.client.get_item, {"ConsistentRead": True}),
            (table.client.delete_item, {}),
        ):
            with pytest.raises(Exception) as caught:
                call(TableName=table.name, Key={"session_id": {"S": session_id}}, **arguments)
            assert error_code(caught.value) == "ValidationException", caught.value
        assert table.count() == 0

    # -- expression hygiene ----------------------------------------------------------------

    def test_contract_an_unused_placeholder_is_refused(self, table: Table) -> None:
        """DynamoDB rejects a name or value that is defined and not used. A
        backend that tolerated one would let the store ship a request the
        real service refuses."""
        base: dict[str, Any] = {
            "TableName": table.name,
            "Key": {"session_id": {"S": SESSION_ID}},
            "UpdateExpression": (
                "SET #payload = :payload, #expires_at = :expires_at ADD #version :one"
            ),
        }
        names = {"#payload": "payload", "#expires_at": "expires_at", "#version": "version"}
        values = {":payload": {"S": "{}"}, ":expires_at": {"N": "1"}, ":one": {"N": "1"}}
        with pytest.raises(Exception) as unused_name:
            table.client.update_item(
                **base,
                ExpressionAttributeNames={**names, "#unused": "unused"},
                ExpressionAttributeValues=values,
            )
        assert error_code(unused_name.value) == "ValidationException"
        with pytest.raises(Exception) as unused_value:
            table.client.update_item(
                **base,
                ExpressionAttributeNames=names,
                ExpressionAttributeValues={**values, ":unused": {"N": "1"}},
            )
        assert error_code(unused_value.value) == "ValidationException"
        assert table.count() == 0

    def test_contract_a_wrong_table_name_is_a_failure_not_an_empty_answer(
        self, table: Table
    ) -> None:
        """A misnamed table must surface as an outage (R60), never as "no such
        session" — which is what a backend that auto-created tables would say."""
        with pytest.raises(Exception) as caught:
            table.client.get_item(
                TableName=table.name + "-missing",
                Key={"session_id": {"S": SESSION_ID}},
                ConsistentRead=True,
            )
        assert error_code(caught.value) == "ResourceNotFoundException"
