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
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from typing import Protocol

from draftsmith.core.models import Session

#: Per-session lifetime in seconds (R33 default; constructor-configurable).
DEFAULT_TTL_SECONDS = 3600.0

#: Most live sessions the store will hold (R33 default; constructor-configurable).
DEFAULT_MAX_SESSIONS = 100


def new_session_id() -> str:
    """A fresh server-side session id: a UUID4 string (R33).

    Module-level rather than part of the protocol, which R33 pins to exactly
    ``get``/``put``/``delete``/``purge_expired``.
    """
    return str(uuid.uuid4())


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
