"""Sessions in one DynamoDB table: :class:`DynamoSessionStore` (R56-R60).

The hosted demo runs as many short-lived processes that share nothing but a
table, so the session, its version and the "deliverables were generated" marker
all live in one item per session. This module is the whole of draftsmith's
knowledge of that table, and it is written the way the provider adapters are
(v1 R41): **pure functions build every request and decode every item, on plain
dicts, and a thin shell hands them to a client it was given.**

No AWS SDK is imported here, in any form, and nothing here performs I/O of
its own. The client is anything with the three methods of
:class:`DynamoClient`, taking and returning dicts in DynamoDB's low-level wire
shape (``{"S": …}``, ``{"N": "3"}``, ``{"BOOL": True}``). In production that is
the AWS SDK's DynamoDB client, built by the entry module; offline it is a
double.

**The item (R57).** The table's only key is the partition key ``session_id``.

========================== ==== =============================================
attribute                  type content
========================== ==== =============================================
``session_id``             S    the UUID4 session id (partition key)
``payload``                S    ``Session.model_dump_json()``
``version``                N    1 after the first write, +1 on every
                                put/replace
``expires_at``             N    whole epoch seconds: the clock at the last
                                put/replace plus the TTL; the table's TTL
                                attribute
``deliverables_generated`` BOOL absent until marked; then ``true``
========================== ==== =============================================

Nothing else is written: no deliverable bytes, no prompt, no raw model payload,
no address, no header.

**The calls (R58) — a closed set.** ``get_item`` with a consistent read;
``update_item`` with one of two update expressions and at most one of two
conditions; ``delete_item``. Every attribute is named through an
``ExpressionAttributeNames`` placeholder and every value through
``ExpressionAttributeValues``, so no DynamoDB reserved word can matter and no
stored text is ever part of an expression. There is no scan, query, batch,
transaction or PartiQL call anywhere.

**Expiry (R59).** DynamoDB deletes expired items late — days, sometimes — and
serves them until it does. The store therefore refuses to: a read of an item
whose ``expires_at`` is at or before the clock answers ``None``, exactly as if
the item were gone. There is no cap on live sessions here; what bounds a shared
table is its throughput ceiling, which is infrastructure, not code.

**Ids that cannot be keys.** A session id arrives from a URL, so it can be any
string. DynamoDB refuses a partition key that is empty or longer than 2048
bytes, and one that cannot be encoded as UTF-8 cannot be sent at all; either
would otherwise surface as an outage. Such an id
cannot name an item, so reads, deletes and the marker answer "absent" for it
without making a call.

**Failures (R60).** A failed condition is a lost race and is reported as one
(:class:`~draftsmith.web.store.SessionConflictError` from ``replace``, ``False``
from ``mark_deliverables_generated``). Every other exception from the client
becomes :class:`~draftsmith.web.store.StoreUnavailableError` carrying this
module's own constant. The error code is read from the exception's shape
without importing an SDK, and it only *selects* an outcome: no text supplied by
AWS, no table name and no session id is ever placed in an exception message or
a log record. The client's exception is dropped before ours is raised, so it is
not reachable through ``__cause__`` or ``__context__`` either.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Protocol

from pydantic import ValidationError

from draftsmith.core.models import Session
from draftsmith.web.store import SessionConflictError, SessionRecord, StoreUnavailableError

logger = logging.getLogger(__name__)

# --- Names the infrastructure must agree with (R57, R75) ---------------------

#: The table's partition key — its only key.
PARTITION_KEY: Final = "session_id"

#: The attribute the table's TTL is enabled on.
TTL_ATTRIBUTE: Final = "expires_at"

#: The remaining three attributes of an item. No other attribute is written.
PAYLOAD_ATTRIBUTE: Final = "payload"
VERSION_ATTRIBUTE: Final = "version"
DELIVERABLES_ATTRIBUTE: Final = "deliverables_generated"

#: How long a session lives after its last write, in seconds (R57).
DEFAULT_TTL_SECONDS: Final = 3600

#: DynamoDB's upper bound on a partition-key string, in UTF-8 bytes. The lower
#: bound is one byte.
MAX_KEY_BYTES: Final = 2048

# --- The four expressions (R58; normative content) ---------------------------

#: ``put`` and ``replace``: store the session, refresh its expiry, bump the version.
WRITE_UPDATE_EXPRESSION: Final = (
    "SET #payload = :payload, #expires_at = :expires_at ADD #version :one"
)

#: ``replace`` only: the write happens only against the version that was read.
REPLACE_CONDITION_EXPRESSION: Final = "#version = :expected"

#: ``mark_deliverables_generated``: touches neither the expiry nor the version.
MARK_UPDATE_EXPRESSION: Final = "SET #deliverables_generated = :true"

#: ``mark_deliverables_generated`` only: never creates an item.
MARK_CONDITION_EXPRESSION: Final = "attribute_exists(#session_id)"

# --- Failure classification (R60) --------------------------------------------

#: The one error code that is not an outage: a condition did not hold.
CONDITIONAL_CHECK_FAILED: Final = "ConditionalCheckFailedException"

#: The whole of what a :class:`StoreUnavailableError` from this module says.
STORE_UNAVAILABLE_MESSAGE: Final = "the DynamoDB session table could not be read or written"

#: Logged, once and with nothing appended, when a client call fails.
STORE_FAILURE_LOG: Final = "a session table call failed; the store is reporting itself unavailable"

#: Logged, once and with nothing appended, when a stored item cannot be read back.
INVALID_ITEM_LOG: Final = "a stored session item failed validation; it is treated as missing"


class DynamoClient(Protocol):
    """The three DynamoDB operations the store uses, keyword-only (R56).

    Requests and responses are plain dicts in the low-level wire shape. The
    parameters listed are exactly the ones the store ever sends — the AWS SDK's
    DynamoDB client accepts them, and so does a double that models nothing
    else. ``ConditionExpression`` is sent only by ``replace`` and
    ``mark_deliverables_generated``.
    """

    def get_item(
        self, *, TableName: str, Key: dict[str, Any], ConsistentRead: bool
    ) -> dict[str, Any]:
        """Read one item by key; the response has ``Item`` only if it exists."""
        ...

    def update_item(
        self,
        *,
        TableName: str,
        Key: dict[str, Any],
        UpdateExpression: str,
        ExpressionAttributeNames: dict[str, str],
        ExpressionAttributeValues: dict[str, Any],
        ConditionExpression: str = ...,
    ) -> dict[str, Any]:
        """Create or modify one item, optionally only if a condition holds."""
        ...

    def delete_item(self, *, TableName: str, Key: dict[str, Any]) -> dict[str, Any]:
        """Delete one item by key; deleting an absent item is not an error."""
        ...


# --- Pure request builders (R58) ---------------------------------------------


def item_key(session_id: str) -> dict[str, Any]:
    """The ``Key`` of a session's item."""
    return {PARTITION_KEY: {"S": session_id}}


def is_possible_key(session_id: str) -> bool:
    """Whether DynamoDB could hold an item under this id at all.

    An id outside the partition-key bounds — empty, over 2048 bytes, or with
    no UTF-8 encoding at all (an unpaired surrogate) — is not a store failure
    waiting to happen; it is an id no session has, and is answered as one.
    """
    try:
        encoded = session_id.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return 0 < len(encoded) <= MAX_KEY_BYTES


def expiry_for(now: float, ttl_seconds: int) -> int:
    """The ``expires_at`` of a write made at ``now``: whole epoch seconds (R57)."""
    return int(now) + ttl_seconds


def build_get_request(table_name: str, session_id: str) -> dict[str, Any]:
    """``get_item``: a strongly consistent read of the whole item, no projection."""
    return {
        "TableName": table_name,
        "Key": item_key(session_id),
        "ConsistentRead": True,
    }


def build_put_request(table_name: str, session: Session, *, expires_at: int) -> dict[str, Any]:
    """``update_item`` for ``put``: unconditional, version bumped by one.

    ``ADD`` on a missing attribute starts from zero, so the first write of a
    session leaves ``version`` at 1 without a separate "create" call.
    """
    return {
        "TableName": table_name,
        "Key": item_key(session.session_id),
        "UpdateExpression": WRITE_UPDATE_EXPRESSION,
        "ExpressionAttributeNames": {
            "#payload": PAYLOAD_ATTRIBUTE,
            "#expires_at": TTL_ATTRIBUTE,
            "#version": VERSION_ATTRIBUTE,
        },
        "ExpressionAttributeValues": {
            ":payload": {"S": session.model_dump_json()},
            ":expires_at": {"N": str(expires_at)},
            ":one": {"N": "1"},
        },
    }


def build_replace_request(
    table_name: str, session: Session, *, expires_at: int, expected_version: int
) -> dict[str, Any]:
    """``update_item`` for ``replace``: the ``put`` write, if the version still matches."""
    request = build_put_request(table_name, session, expires_at=expires_at)
    request["ConditionExpression"] = REPLACE_CONDITION_EXPRESSION
    request["ExpressionAttributeValues"][":expected"] = {"N": str(expected_version)}
    return request


def build_mark_request(table_name: str, session_id: str) -> dict[str, Any]:
    """``update_item`` for the marker: sets one attribute on an item that exists."""
    return {
        "TableName": table_name,
        "Key": item_key(session_id),
        "UpdateExpression": MARK_UPDATE_EXPRESSION,
        "ConditionExpression": MARK_CONDITION_EXPRESSION,
        "ExpressionAttributeNames": {
            "#deliverables_generated": DELIVERABLES_ATTRIBUTE,
            "#session_id": PARTITION_KEY,
        },
        "ExpressionAttributeValues": {":true": {"BOOL": True}},
    }


def build_delete_request(table_name: str, session_id: str) -> dict[str, Any]:
    """``delete_item`` for ``delete``."""
    return {"TableName": table_name, "Key": item_key(session_id)}


# --- Pure item codec (R57, R59) ----------------------------------------------


@dataclass(frozen=True)
class StoredItem:
    """One decoded item: the record the API works with, and when it expires."""

    record: SessionRecord
    expires_at: int


def decode_item(item: object, session_id: str) -> StoredItem | None:
    """Decode a ``get_item`` ``Item``, or ``None`` if it is not a valid session item.

    Invalid means anything the store did not write: a missing or mistyped
    attribute, a version or expiry that is not a whole number, a payload that
    does not validate as a :class:`Session`, or a payload for a different
    session than the key it was stored under. Attributes the store does not
    know are ignored. Total: it raises nothing, and nothing from the item —
    the validation error included, which quotes the payload — leaves it.
    """
    if not isinstance(item, Mapping):
        return None
    payload = _typed(item, PAYLOAD_ATTRIBUTE, "S")
    version = _whole_number(_typed(item, VERSION_ATTRIBUTE, "N"))
    expires_at = _whole_number(_typed(item, TTL_ATTRIBUTE, "N"))
    if (
        _typed(item, PARTITION_KEY, "S") != session_id
        or not isinstance(payload, str)
        or version is None
        or version < 1
        or expires_at is None
    ):
        return None
    if DELIVERABLES_ATTRIBUTE in item:
        generated = _typed(item, DELIVERABLES_ATTRIBUTE, "BOOL")
        if not isinstance(generated, bool):
            return None
    else:
        generated = False
    session = _session_from(payload)
    if session is None or session.session_id != session_id:
        return None
    return StoredItem(
        record=SessionRecord(session=session, version=version, deliverables_generated=generated),
        expires_at=expires_at,
    )


def is_expired(expires_at: int, now: float) -> bool:
    """Whether an item with this expiry must no longer be served (R59)."""
    return expires_at <= now


def _typed(item: Mapping[str, Any], name: str, kind: str) -> object:
    """The value of attribute ``name`` if it has DynamoDB type ``kind``, else ``None``."""
    attribute = item.get(name)
    if not isinstance(attribute, Mapping) or set(attribute) != {kind}:
        return None
    return attribute[kind]


def _whole_number(value: object) -> int | None:
    """A DynamoDB ``N`` string holding a non-negative whole number, as an ``int``.

    ASCII digits only: ``int()`` alone would also accept signs, spaces,
    underscores and non-ASCII digits, none of which this store ever writes.
    """
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    return None


def _session_from(payload: str) -> Session | None:
    """The session a payload holds, or ``None`` when it does not validate."""
    try:
        return Session.model_validate_json(payload)
    except ValidationError:
        return None


# --- Pure failure classification (R60) ---------------------------------------


def failure_code(exc: BaseException) -> str | None:
    """The AWS error code an exception carries, read from its shape.

    Duck-typed on ``exc.response["Error"]["Code"]`` — the mapping every
    AWS SDK ``ClientError`` carries — exactly as
    ``adapters/bedrock.py::failure_shape`` does, so no SDK import is needed
    here or in the tests. The code is used to *classify* and is never echoed.
    """
    response = getattr(exc, "response", None)
    if not isinstance(response, Mapping):
        return None
    error = response.get("Error")
    code = error.get("Code") if isinstance(error, Mapping) else None
    return code if isinstance(code, str) else None


def is_condition_failure(exc: BaseException) -> bool:
    """Whether ``exc`` says a condition expression did not hold."""
    return failure_code(exc) == CONDITIONAL_CHECK_FAILED


# --- The store (R56) ---------------------------------------------------------


@dataclass(frozen=True)
class _Outcome:
    """What one client call came to, with the client's exception already gone."""

    response: object = None
    failed: bool = False
    condition_failed: bool = False


def _invoke(operation: Callable[..., Any], request: Mapping[str, Any]) -> _Outcome:
    """Make one client call and report how it went, raising nothing.

    The exception is classified inside the handler and discarded with it, so
    whatever the caller raises next has no ``__context__`` leading back to
    AWS-supplied text (the adapters' A-k1 discipline). ``Exception`` only:
    an interrupt or an exit is not a store failure.
    """
    try:
        return _Outcome(response=operation(**request))
    except Exception as exc:
        condition_failed = is_condition_failure(exc)
    return _Outcome(failed=True, condition_failed=condition_failed)


class DynamoSessionStore:
    """Sessions in one DynamoDB table; satisfies both store protocols (R56).

    It maps four store operations onto three client calls and back, and knows
    nothing about HTTP, Lambda or any SDK.

    Args:
        client: anything satisfying :class:`DynamoClient`.
        table_name: the table to use. Taken as given: the entry point has
            already validated it (``hosted_settings``).
        ttl_seconds: how long a session lives after its last ``put`` or
            ``replace``.
        clock: epoch seconds. Wall-clock by default, because ``expires_at`` is
            compared by DynamoDB's own TTL sweep; injectable so a test can
            drive expiry without sleeping.
    """

    def __init__(
        self,
        client: DynamoClient,
        table_name: str,
        *,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if ttl_seconds < 0:
            raise ValueError("ttl_seconds must not be negative")
        self._client = client
        self._table_name = table_name
        self._ttl_seconds = ttl_seconds
        self._clock = clock

    # -- introspection -------------------------------------------------------

    @property
    def table_name(self) -> str:
        """The table this store reads and writes."""
        return self._table_name

    @property
    def ttl_seconds(self) -> int:
        """The configured per-session TTL."""
        return self._ttl_seconds

    # -- SessionStore --------------------------------------------------------

    def get(self, session_id: str) -> Session | None:
        """The live session with this id, or ``None`` (R59)."""
        record = self.load(session_id)
        return None if record is None else record.session

    def put(self, session: Session) -> None:
        """Store ``session`` unconditionally, refreshing its expiry (R58).

        Never raises ``SessionLimitError``: there is no cap on live sessions
        in a shared table (R59).

        Raises:
            StoreUnavailableError: the write failed.
        """
        request = build_put_request(self._table_name, session, expires_at=self._expiry())
        if _invoke(self._client.update_item, request).failed:
            raise self._unavailable()

    def delete(self, session_id: str) -> None:
        """Drop this session if present (R58).

        Raises:
            StoreUnavailableError: the delete failed.
        """
        if not is_possible_key(session_id):
            return
        request = build_delete_request(self._table_name, session_id)
        if _invoke(self._client.delete_item, request).failed:
            raise self._unavailable()

    def purge_expired(self) -> int:
        """Nothing to do, and no call is made: the table's TTL deletes (R59)."""
        return 0

    # -- VersionedSessionStore -----------------------------------------------

    def load(self, session_id: str) -> SessionRecord | None:
        """The live session with its version and marker, or ``None`` (R59).

        ``None`` covers three cases the caller must not tell apart: no item,
        an item past its expiry that DynamoDB has not deleted yet, and an item
        that does not decode. The last is logged as one fixed line.

        An id that cannot be a key at all is absent too, and costs no call.

        Raises:
            StoreUnavailableError: the read failed.
        """
        if not is_possible_key(session_id):
            return None
        request = build_get_request(self._table_name, session_id)
        outcome = _invoke(self._client.get_item, request)
        if outcome.failed or not isinstance(outcome.response, Mapping):
            raise self._unavailable()
        item = outcome.response.get("Item")
        if item is None:
            return None
        stored = decode_item(item, session_id)
        if stored is None:
            logger.warning(INVALID_ITEM_LOG)
            return None
        if is_expired(stored.expires_at, self._clock()):
            return None
        return stored.record

    def replace(self, session: Session, *, expected_version: int) -> None:
        """Store ``session`` only if the item is still at ``expected_version`` (R58).

        Raises:
            SessionConflictError: the stored version differs, or the item is
                gone; nothing was written.
            StoreUnavailableError: the write failed for any other reason.
        """
        request = build_replace_request(
            self._table_name,
            session,
            expires_at=self._expiry(),
            expected_version=expected_version,
        )
        outcome = _invoke(self._client.update_item, request)
        if outcome.condition_failed:
            raise SessionConflictError()
        if outcome.failed:
            raise self._unavailable()

    def mark_deliverables_generated(self, session_id: str) -> bool:
        """Set the marker on an existing item; ``False`` if there is none (R58).

        Changes neither ``expires_at`` nor ``version``, and never creates an
        item.

        Raises:
            StoreUnavailableError: the write failed for a reason other than
                the item being absent.
        """
        if not is_possible_key(session_id):
            return False
        request = build_mark_request(self._table_name, session_id)
        outcome = _invoke(self._client.update_item, request)
        if outcome.condition_failed:
            return False
        if outcome.failed:
            raise self._unavailable()
        return True

    # -- internals -----------------------------------------------------------

    def _expiry(self) -> int:
        return expiry_for(self._clock(), self._ttl_seconds)

    def _unavailable(self) -> StoreUnavailableError:
        """Log the fixed line and build the error; nothing dynamic in either."""
        logger.warning(STORE_FAILURE_LOG)
        return StoreUnavailableError(STORE_UNAVAILABLE_MESSAGE)
