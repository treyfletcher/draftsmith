"""The in-memory ``DynamoClient`` double (R61), and its deliberately broken kin.

``DynamoSessionStore`` is written against a three-method client protocol
(R56). Offline, this module is that client: one table held in a dict, the
DynamoDB low-level wire shape in and out, and **exactly the R58 expression
set** — two update expressions and two conditions, in the three combinations
the store uses. Everything else raises :class:`UnmodelledCallError`.

Three rules keep it from becoming a check that cannot fail:

* **It does not import the store's expression constants.** The four strings
  are written out again here. A double that read them from
  ``draftsmith.web.dynamo`` would agree with whatever the store sent.
* **An unmodelled call is recorded as well as raised.** The store turns every
  exception from its client into ``StoreUnavailableError`` (R60), so a store
  that started sending a new expression would otherwise look like a 503 path
  being exercised. ``client.unmodelled`` keeps the evidence, and the fixtures
  that hand this double out assert it is empty when the test ends.
* **Its own fidelity is somebody else's job.** Whether DynamoDB means by these
  expressions what this file thinks they mean is settled by running the same
  contract (``tests/dynamo_contract.py``) against DynamoDB Local from
  ``tests_dynamodb/``. This file only has to be strict.

It models the refusals DynamoDB makes before it looks at an expression — a
wrong table name, a malformed key, a key outside 1..2048 bytes, a malformed
attribute value, a placeholder that is defined and unused or used and
undefined — because a double that accepted those would let the store send
requests the real service rejects.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Any

#: The table the offline tests use unless they say otherwise.
TABLE_NAME = "draftsmith-test-sessions"

#: The table's only key attribute (R57). Written out, not imported.
KEY_ATTRIBUTE = "session_id"

#: DynamoDB's bound on a partition-key string, in UTF-8 bytes.
MAX_KEY_BYTES = 2048

# The R58 expression set, restated. Whitespace is normalised before matching
# (R58: "normative content; whitespace may vary").
WRITE_UPDATE = "SET #payload = :payload, #expires_at = :expires_at ADD #version :one"
MARK_UPDATE = "SET #deliverables_generated = :true"
REPLACE_CONDITION = "#version = :expected"
MARK_CONDITION = "attribute_exists(#session_id)"

#: The three (update, condition) combinations R58 allows, and what each uses.
MODELLED_UPDATES: dict[tuple[str, str | None], tuple[frozenset[str], frozenset[str]]] = {
    (WRITE_UPDATE, None): (
        frozenset({"#payload", "#expires_at", "#version"}),
        frozenset({":payload", ":expires_at", ":one"}),
    ),
    (WRITE_UPDATE, REPLACE_CONDITION): (
        frozenset({"#payload", "#expires_at", "#version"}),
        frozenset({":payload", ":expires_at", ":one", ":expected"}),
    ),
    (MARK_UPDATE, MARK_CONDITION): (
        frozenset({"#deliverables_generated", "#session_id"}),
        frozenset({":true"}),
    ),
}

GET_PARAMETERS = frozenset({"TableName", "Key", "ConsistentRead"})
DELETE_PARAMETERS = frozenset({"TableName", "Key"})
UPDATE_REQUIRED = frozenset(
    {
        "TableName",
        "Key",
        "UpdateExpression",
        "ExpressionAttributeNames",
        "ExpressionAttributeValues",
    }
)
UPDATE_PARAMETERS = UPDATE_REQUIRED | {"ConditionExpression"}

CONDITIONAL_CHECK_FAILED = "ConditionalCheckFailedException"
VALIDATION = "ValidationException"
RESOURCE_NOT_FOUND = "ResourceNotFoundException"


class DoubleClientError(Exception):
    """Shaped like the AWS SDK's ``ClientError``: the code is in ``response``."""

    def __init__(self, code: str, message: str = "The request failed") -> None:
        super().__init__(f"An error occurred ({code}): {message}")
        self.response = {
            "Error": {"Code": code, "Message": message},
            "ResponseMetadata": {"HTTPStatusCode": 400},
        }


class UnmodelledCallError(Exception):
    """The double was asked for something outside the R58 set."""


def normalise(expression: str) -> str:
    """Collapse whitespace runs, and drop the space a comma or bracket may carry."""
    text = " ".join(expression.split())
    for before, after in ((" ,", ","), ("( ", "("), (" )", ")"), (" (", "(")):
        text = text.replace(before, after)
    return text


def canonical_number(text: str) -> str:
    """A DynamoDB ``N`` as the service hands it back: no sign, zeros or exponent noise."""
    number = Decimal(text)
    if number == number.to_integral_value():
        return str(int(number))
    return format(number.normalize(), "f")


class InMemoryDynamoClient:
    """One DynamoDB table in a dict, behind the three calls of R56.

    Attributes:
        table_name: the only table that exists.
        items: the table, ``session_id -> item`` in wire shape. Tests read and
            seed it directly; the client never hands out a reference to it.
        calls: every call received, as ``(operation, deep-copied kwargs)``, in
            order — including calls that went on to fail.
        unmodelled: a description of every call refused as outside R58.
    """

    #: Subclasses switch this off to model a backend that ignores conditions.
    enforce_conditions = True

    def __init__(self, table_name: str = TABLE_NAME) -> None:
        self.table_name = table_name
        self.items: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.unmodelled: list[str] = []

    # -- the three operations ------------------------------------------------

    def get_item(self, **kwargs: Any) -> dict[str, Any]:
        self._record("get_item", kwargs, required=GET_PARAMETERS, allowed=GET_PARAMETERS)
        if kwargs["ConsistentRead"] is not True:
            raise self._refuse("get_item without ConsistentRead=True")
        session_id = self._key(kwargs)
        item = self.items.get(session_id)
        return {} if item is None else {"Item": copy.deepcopy(item)}

    def update_item(self, **kwargs: Any) -> dict[str, Any]:
        self._record("update_item", kwargs, required=UPDATE_REQUIRED, allowed=UPDATE_PARAMETERS)
        update = kwargs["UpdateExpression"]
        condition = kwargs.get("ConditionExpression")
        if not isinstance(update, str) or not (condition is None or isinstance(condition, str)):
            raise self._refuse("an expression that is not a string")
        if "ConditionExpression" in kwargs and condition is None:
            raise self._refuse("ConditionExpression=None (it must be omitted, not null)")
        shape = (normalise(update), None if condition is None else normalise(condition))
        if shape not in MODELLED_UPDATES:
            raise self._refuse(f"update_item with expressions {shape!r}")
        used_names, used_values = MODELLED_UPDATES[shape]
        names = kwargs["ExpressionAttributeNames"]
        values = kwargs["ExpressionAttributeValues"]
        if not isinstance(names, dict) or not isinstance(values, dict):
            raise DoubleClientError(VALIDATION, "expression attribute maps must be maps")
        if set(names) != used_names:
            raise DoubleClientError(
                VALIDATION, "ExpressionAttributeNames must define exactly the names used"
            )
        if set(values) != used_values:
            raise DoubleClientError(
                VALIDATION, "ExpressionAttributeValues must define exactly the values used"
            )
        if not all(isinstance(name, str) and name for name in names.values()):
            raise DoubleClientError(VALIDATION, "an attribute name must be a non-empty string")
        for value in values.values():
            self._check_value(value)
        session_id = self._key(kwargs)
        if shape[0] == WRITE_UPDATE:
            self._write(session_id, names, values, conditional=shape[1] is not None)
        else:
            self._mark(session_id, names, values)
        return {}

    def delete_item(self, **kwargs: Any) -> dict[str, Any]:
        self._record("delete_item", kwargs, required=DELETE_PARAMETERS, allowed=DELETE_PARAMETERS)
        self.items.pop(self._key(kwargs), None)
        return {}

    # -- the two modelled updates ---------------------------------------------

    def _write(
        self, session_id: str, names: dict[str, str], values: dict[str, Any], *, conditional: bool
    ) -> None:
        """``SET #payload = :payload, #expires_at = :expires_at ADD #version :one``."""
        current = self.items.get(session_id)
        version_name = names["#version"]
        if "N" not in values[":one"]:
            raise DoubleClientError(VALIDATION, "ADD needs a number operand here")
        stored_version = None if current is None else current.get(version_name)
        # `#version = :expected`: false when the attribute is missing, and
        # false across types — DynamoDB never coerces.
        if (
            conditional
            and self.enforce_conditions
            and (stored_version is None or not _equal(stored_version, values[":expected"]))
        ):
            raise DoubleClientError(CONDITIONAL_CHECK_FAILED, "The conditional request failed")
        if stored_version is not None and "N" not in stored_version:
            raise DoubleClientError(VALIDATION, "ADD on an attribute that is not a number")
        targets = [names["#payload"], names["#expires_at"], version_name]
        if len(set(targets)) != len(targets):
            raise DoubleClientError(VALIDATION, "two document paths overlap")
        if KEY_ATTRIBUTE in targets:
            raise DoubleClientError(VALIDATION, "cannot update a key attribute")
        item = {KEY_ATTRIBUTE: {"S": session_id}} if current is None else copy.deepcopy(current)
        item[names["#payload"]] = _stored(values[":payload"])
        item[names["#expires_at"]] = _stored(values[":expires_at"])
        before = Decimal(0) if stored_version is None else Decimal(stored_version["N"])
        item[version_name] = {"N": canonical_number(str(before + Decimal(values[":one"]["N"])))}
        self.items[session_id] = item

    def _mark(self, session_id: str, names: dict[str, str], values: dict[str, Any]) -> None:
        """``SET #deliverables_generated = :true`` if ``attribute_exists(#session_id)``."""
        current = self.items.get(session_id)
        if self.enforce_conditions and (current is None or names["#session_id"] not in current):
            raise DoubleClientError(CONDITIONAL_CHECK_FAILED, "The conditional request failed")
        target = names["#deliverables_generated"]
        if target == KEY_ATTRIBUTE:
            raise DoubleClientError(VALIDATION, "cannot update a key attribute")
        item = {KEY_ATTRIBUTE: {"S": session_id}} if current is None else copy.deepcopy(current)
        item[target] = _stored(values[":true"])
        self.items[session_id] = item

    # -- what DynamoDB checks before any expression ----------------------------

    def _record(
        self,
        operation: str,
        kwargs: dict[str, Any],
        *,
        required: frozenset[str],
        allowed: frozenset[str],
    ) -> None:
        self.calls.append((operation, copy.deepcopy(kwargs)))
        extra = sorted(set(kwargs) - allowed)
        if extra:
            raise self._refuse(f"{operation} with parameters outside R58: {extra}")
        missing = sorted(required - set(kwargs))
        if missing:
            raise self._refuse(f"{operation} without {missing}")
        if kwargs["TableName"] != self.table_name:
            raise DoubleClientError(RESOURCE_NOT_FOUND, "Requested resource not found")

    def _key(self, kwargs: dict[str, Any]) -> str:
        mismatch = DoubleClientError(VALIDATION, "The key element does not match the schema")
        key = kwargs["Key"]
        if not isinstance(key, dict) or set(key) != {KEY_ATTRIBUTE}:
            raise mismatch
        attribute = key[KEY_ATTRIBUTE]
        if not isinstance(attribute, dict) or set(attribute) != {"S"}:
            raise mismatch
        value = attribute["S"]
        if not isinstance(value, str):
            raise mismatch
        size = len(value.encode("utf-8"))
        if size == 0:
            raise DoubleClientError(VALIDATION, "A key attribute cannot be an empty string")
        if size > MAX_KEY_BYTES:
            raise DoubleClientError(VALIDATION, "Size of hashkey has exceeded the maximum size")
        return value

    def _check_value(self, value: Any) -> None:
        """An attribute value this double can hold: one of ``S``, ``N``, ``BOOL``."""
        if not isinstance(value, dict) or len(value) != 1:
            raise DoubleClientError(VALIDATION, "an attribute value must have exactly one type")
        ((kind, content),) = value.items()
        if kind == "S" and isinstance(content, str):
            return
        if kind == "BOOL" and isinstance(content, bool):
            return
        if kind == "N" and isinstance(content, str):
            try:
                Decimal(content)
            except InvalidOperation:
                raise DoubleClientError(VALIDATION, "a number could not be parsed") from None
            return
        if kind in {"S", "N", "BOOL"}:
            raise DoubleClientError(VALIDATION, "an attribute value has the wrong content")
        raise self._refuse(f"an attribute value of DynamoDB type {kind!r}")

    def _refuse(self, what: str) -> UnmodelledCallError:
        self.unmodelled.append(what)
        return UnmodelledCallError(f"the DynamoClient double does not model {what}")

    # -- conveniences for tests -------------------------------------------------

    def operations(self) -> list[str]:
        """The names of the calls received, in order."""
        return [operation for operation, _ in self.calls]


class ConditionIgnoringDynamoClient(InMemoryDynamoClient):
    """A backend whose conditional writes are not conditional.

    Not a model of anything real: it is the control for the lost-update test
    (AC19). Run against this, the scenario must end with an answer lost — and
    the test's own detector must say so — or the detector proves nothing when
    it reports no loss against the faithful double.
    """

    enforce_conditions = False


def _stored(value: dict[str, Any]) -> dict[str, Any]:
    """A value as it is kept: numbers canonical, everything else copied."""
    if "N" in value:
        return {"N": canonical_number(value["N"])}
    return copy.deepcopy(value)


def _equal(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """DynamoDB's ``=``: same type, and numbers compared as numbers."""
    if set(left) != set(right):
        return False
    if "N" in left:
        return Decimal(left["N"]) == Decimal(right["N"])
    return bool(left == right)


# --- Failure injection ---------------------------------------------------------


class ScriptedFailureClient:
    """Wraps a client and makes chosen calls fail; counts what failed.

    ``fail`` decides, per call, whether to raise: it receives the operation
    name and the zero-based index of that call among all calls made through
    this wrapper, and returns an exception to raise or ``None`` to delegate.
    """

    def __init__(
        self,
        inner: InMemoryDynamoClient,
        fail: Callable[[str, int], BaseException | None],
    ) -> None:
        self.inner = inner
        self._fail = fail
        self.attempts: list[str] = []
        self.failures: list[str] = []

    def _call(self, operation: str, kwargs: dict[str, Any]) -> dict[str, Any]:
        index = len(self.attempts)
        self.attempts.append(operation)
        failure = self._fail(operation, index)
        if failure is not None:
            self.failures.append(operation)
            raise failure
        result: dict[str, Any] = getattr(self.inner, operation)(**kwargs)
        return result

    def get_item(self, **kwargs: Any) -> dict[str, Any]:
        return self._call("get_item", kwargs)

    def update_item(self, **kwargs: Any) -> dict[str, Any]:
        return self._call("update_item", kwargs)

    def delete_item(self, **kwargs: Any) -> dict[str, Any]:
        return self._call("delete_item", kwargs)


def always(exception: BaseException) -> Callable[[str, int], BaseException | None]:
    """Every call fails with ``exception``."""
    return lambda operation, index: exception


def only(
    operations: set[str], exception: BaseException
) -> Callable[[str, int], BaseException | None]:
    """Calls to the named operations fail; the others go through."""
    return lambda operation, index: exception if operation in operations else None


class ReadTimeoutError(Exception):
    """Named like the SDK's timeout; carries no ``response`` at all."""


class ConnectTimeoutError(Exception):
    """Named like the SDK's connect timeout; carries no ``response`` at all."""


class InterleavingClient:
    """Runs ``before_update`` once, just before the first ``update_item``.

    This is how two requests are made to overlap deterministically: the
    request using this client has already read the session when the hook
    fires, and the hook drives the *other* request to completion before this
    one's write is attempted.
    """

    def __init__(self, inner: InMemoryDynamoClient, before_update: Callable[[], None]) -> None:
        self.inner = inner
        self._before_update: Callable[[], None] | None = before_update

    def get_item(self, **kwargs: Any) -> dict[str, Any]:
        return self.inner.get_item(**kwargs)

    def update_item(self, **kwargs: Any) -> dict[str, Any]:
        hook, self._before_update = self._before_update, None
        if hook is not None:
            hook()
        return self.inner.update_item(**kwargs)

    def delete_item(self, **kwargs: Any) -> dict[str, Any]:
        return self.inner.delete_item(**kwargs)
