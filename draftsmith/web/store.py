"""Session storage: the :class:`SessionStore` protocol and the in-memory one (R33).

Sessions live in process memory only — a restart drops them, which is in scope
for a localhost demo (Out of scope: persistent session store). Two limits keep
an unauthenticated local server bounded: a per-session TTL (default one hour)
and a cap on live sessions (default 100). Ids are server-generated UUID4
strings, never client-supplied, so one session cannot guess another's id.

The store owns its copies: :meth:`InMemorySessionStore.put` stores a deep copy,
so a caller that keeps mutating the object it handed in cannot reach into
stored state. Callers must in turn treat what :meth:`get` returns as read-only
and mutate a copy of it — which is exactly the R37 discipline the API layer
applies on every engine-invoking request.

**Stores shared between processes (hosted demo, R54).** A store that several
processes write to cannot rely on the API layer's in-process lock, so it offers
more than :class:`SessionStore`: :class:`VersionedSessionStore` adds a read that
returns the session together with its version, a conditional write that refuses
when the version has moved, and a persisted "deliverables were generated"
marker. The API asks a store whether it is versioned and commits accordingly;
:class:`InMemorySessionStore` is deliberately *not* versioned, so localhost mode
keeps v1's lock-and-``put`` path unchanged. Nothing in this module talks to a
network or an SDK: the DynamoDB implementation lives in
:mod:`draftsmith.web.dynamo`.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from draftsmith.core.models import Session
from draftsmith.llm.client import single_line

#: Per-session lifetime in seconds (R33 default; constructor-configurable).
DEFAULT_TTL_SECONDS = 3600.0

#: Most live sessions the store will hold (R33 default; constructor-configurable).
DEFAULT_MAX_SESSIONS = 100

#: What :class:`StoreUnavailableError` says when its raiser supplies nothing.
STORE_UNAVAILABLE_MESSAGE = "the session store could not complete the operation"

#: What :class:`SessionConflictError` says. Fixed: it never names the session.
SESSION_CONFLICT_MESSAGE = "the stored session changed since it was read"

#: Longest :class:`StoreUnavailableError` message (the R42 cap, applied here too).
MAX_STORE_MESSAGE_CHARS = 200

#: Exactly what :func:`new_session_id` produces: a lowercase, hyphenated UUID
#: of version 4 and the RFC 4122 variant.
SESSION_ID_PATTERN = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)


def new_session_id() -> str:
    """A fresh server-side session id: a UUID4 string (R33).

    Module-level rather than part of the protocol, which R33 pins to exactly
    ``get``/``put``/``delete``/``purge_expired``.
    """
    return str(uuid.uuid4())


def is_session_id(value: str) -> bool:
    """Whether ``value`` is in the exact form :func:`new_session_id` produces (R55 (f)).

    A full match only: lowercase, hyphenated, version 4, RFC 4122 variant,
    nothing before or after it — not even a trailing newline, which ``$``
    would allow. An id that fails can never name a session, so a store that
    other processes share is never asked about it.
    """
    return SESSION_ID_PATTERN.fullmatch(value) is not None


class SessionLimitError(Exception):
    """The store is full: a *new* session cannot be admitted (R33).

    Raised by :meth:`InMemorySessionStore.put` only after expired sessions have
    been purged, and only for an id the store does not already hold — updating
    a live session never trips the cap. The API maps it to 429
    ``session_limit`` (R36).
    """

    def __init__(self, max_sessions: int) -> None:
        self.max_sessions = max_sessions
        super().__init__(f"session limit reached ({max_sessions} live sessions)")


class SessionConflictError(Exception):
    """A conditional write lost: the stored version is not the expected one (R54).

    Raised by :meth:`VersionedSessionStore.replace`, in which case nothing was
    written. The API maps it to 409 ``session_conflict`` with
    ``retryable: true`` (R53): the caller's request was computed against a
    session that has since moved on, and sending it again runs it against the
    new state. The message is fixed text and names no session.
    """

    def __init__(self) -> None:
        super().__init__(SESSION_CONFLICT_MESSAGE)


class StoreUnavailableError(Exception):
    """The store could not be read or written at all (R54).

    Throttling, a timeout, a permission failure — anything that is not a lost
    conditional write. The API maps it to 503 ``store_unavailable`` with
    ``retryable: true`` and its own fixed message (R53); ``message`` here is for
    the server side only, and is a sanitized single line: a store builds it
    from its own constants, never from text its backend supplied (R60).
    """

    def __init__(self, message: str = STORE_UNAVAILABLE_MESSAGE) -> None:
        flattened = single_line(message)[:MAX_STORE_MESSAGE_CHARS]
        super().__init__(flattened)
        self.message = flattened


class SessionStore(Protocol):
    """What the API needs from a session store (R33).

    Structural, so a test double needs no base class and a future persistent
    store needs no changes here.
    """

    def get(self, session_id: str) -> Session | None:
        """The live session with this id, or ``None`` if unknown or expired."""
        ...

    def put(self, session: Session) -> None:
        """Store (or replace) a session.

        Raises:
            SessionLimitError: admitting a new session would exceed the cap.
        """
        ...

    def delete(self, session_id: str) -> None:
        """Drop this session if present; a no-op when it is not."""
        ...

    def purge_expired(self) -> int:
        """Drop every expired session and return how many were dropped."""
        ...


@dataclass(frozen=True)
class SessionRecord:
    """A stored session, the version it was read at, and its marker (R54).

    ``version`` is what :meth:`VersionedSessionStore.replace` must be given to
    overwrite exactly this state and no later one. It travels with the session
    rather than being remembered inside the store object, so a commit is
    correct however many processes share the store.
    """

    session: Session
    version: int
    deliverables_generated: bool


@runtime_checkable
class VersionedSessionStore(SessionStore, Protocol):
    """A :class:`SessionStore` that can be shared between processes (R54).

    ``runtime_checkable`` because the API decides its commit strategy by asking
    the store what it can do (``isinstance(store, VersionedSessionStore)``)
    rather than by asking which mode it runs in (R55).
    """

    def load(self, session_id: str) -> SessionRecord | None:
        """The live session with its version and marker, or ``None``.

        Raises:
            StoreUnavailableError: the store could not be read.
        """
        ...

    def replace(self, session: Session, *, expected_version: int) -> None:
        """Overwrite the stored session only if it is still at ``expected_version``.

        Raises:
            SessionConflictError: the stored version is not ``expected_version``
                (or the session is gone); nothing was written.
            StoreUnavailableError: the store could not be written.
        """
        ...

    def mark_deliverables_generated(self, session_id: str) -> bool:
        """Record that this session's deliverables were generated.

        Returns:
            ``False`` when the session no longer exists; never creates one.

        Raises:
            StoreUnavailableError: the store could not be written.
        """
        ...


class _Entry:
    """One stored session and the deadline after which it is gone."""

    __slots__ = ("expires_at", "session")

    def __init__(self, session: Session, expires_at: float) -> None:
        self.session = session
        self.expires_at = expires_at


class InMemorySessionStore:
    """A TTL- and cap-bounded in-process store; satisfies :class:`SessionStore`.

    Args:
        ttl_seconds: how long a session lives after it was last stored. ``0``
            expires it immediately (the AC11 case).
        max_sessions: how many live sessions may exist at once.
        clock: monotonic seconds source, injectable so a test can drive expiry
            without sleeping. Monotonic by default: a wall-clock jump must not
            resurrect or prematurely kill a session.
    """

    def __init__(
        self,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        max_sessions: int = DEFAULT_MAX_SESSIONS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl_seconds < 0:
            raise ValueError("ttl_seconds must not be negative")
        if max_sessions < 1:
            raise ValueError("max_sessions must be at least 1")
        self._ttl_seconds = float(ttl_seconds)
        self._max_sessions = max_sessions
        self._clock = clock
        self._entries: dict[str, _Entry] = {}

    # -- introspection -------------------------------------------------------

    @property
    def ttl_seconds(self) -> float:
        """The configured per-session TTL."""
        return self._ttl_seconds

    @property
    def max_sessions(self) -> int:
        """The configured live-session cap."""
        return self._max_sessions

    def __len__(self) -> int:
        """How many sessions are held, expired ones included until purged."""
        return len(self._entries)

    def __bool__(self) -> bool:
        """Always true.

        Without this, ``__len__`` would make an *empty* store falsy, and the
        ordinary ``store = supplied or InMemorySessionStore()`` idiom would
        silently discard a caller's fresh store. A store's truthiness is about
        the object existing, not about it holding sessions.
        """
        return True

    # -- SessionStore --------------------------------------------------------

    def get(self, session_id: str) -> Session | None:
        """The live session with this id, or ``None`` (R33).

        Expired entries are purged on the way, so an expired id is
        indistinguishable from an unknown one — both become 404
        ``unknown_session`` (R36), which is also the right disclosure posture.
        """
        self.purge_expired()
        entry = self._entries.get(session_id)
        return None if entry is None else entry.session

    def put(self, session: Session) -> None:
        """Store a deep copy of ``session``, refreshing its expiry (R33).

        The cap is checked only for an id the store does not already hold, and
        only after expired sessions have been purged, so a full store of dead
        sessions still admits a new one.

        Raises:
            SessionLimitError: the store is at capacity with live sessions.
        """
        self.purge_expired()
        if session.session_id not in self._entries and len(self._entries) >= self._max_sessions:
            raise SessionLimitError(self._max_sessions)
        self._entries[session.session_id] = _Entry(
            session.model_copy(deep=True), self._clock() + self._ttl_seconds
        )

    def delete(self, session_id: str) -> None:
        """Drop this session if present (R33)."""
        self._entries.pop(session_id, None)

    def purge_expired(self) -> int:
        """Drop every expired session, returning how many went (R33)."""
        now = self._clock()
        expired = [key for key, entry in self._entries.items() if entry.expires_at <= now]
        for key in expired:
            del self._entries[key]
        return len(expired)
