"""The JSON API: routes (R34), session views (R35), errors (R36), commit (R37).

Every engine-invoking route follows the same three-step shape:

1. fetch the stored session (404 ``unknown_session`` if it is gone),
2. run the engine against a **deep copy** of it,
3. store the copy only when the request's entire stage chain succeeded.

So a :class:`~draftsmith.core.errors.StageError` anywhere in the chain leaves
the stored session byte-for-byte what it was — including a mid-chain failure,
where an already-succeeded interview turn is rolled back with everything else —
and the identical request can simply be re-sent (R16, R37, A2).

**The store decides how step 3 is made safe (R55).** Two requests for one
session must not both commit against the state they read. With an in-process
store the routes hold a per-session lock across the whole cycle and commit with
``put`` — v1's path, unchanged. With a
:class:`~draftsmith.web.store.VersionedSessionStore`, which other processes
write to as well, a lock in this process means nothing: the routes ``load`` the
session with its version, and commit with ``replace(expected_version=…)``; the
loser of a race gets 409 ``session_conflict`` and repeats the request. A path
id not in the form :func:`~draftsmith.web.store.new_session_id` produces is
404 before the store is asked anything (R55 (f)). On that
path nothing about a session is kept in this process between requests — no
lock, no cached bundle — and "were the deliverables generated" is a marker in
the store, with the bundle re-rendered on every download (R62; rendering is
deterministic, R46). The routes never ask which *mode* they run in; they ask
the store what it can do.

Errors never leak internals: the body is always
``{"error": {"code", "message", "retryable"}}`` with a sanitized single-line
message, and the session view carries transcript and model data only, never a
prompt template, a raw LLM payload or a traceback (R35, R36).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Literal

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from draftsmith.core.engine import (
    Engine,
    UnknownCandidateError,
    WrongStageError,
)
from draftsmith.core.errors import DeliverableError, StageError
from draftsmith.core.models import ComponentKind, Session, StageId
from draftsmith.deliverables.archdoc import MissingDesignError
from draftsmith.deliverables.bundle import (
    ARCHITECTURE_MD,
    COST_ESTIMATE_MD,
    DELIVERABLE_NAMES,
    TERRAFORM_ZIP,
    Bundle,
    build_bundle,
)
from draftsmith.deliverables.cost import SnapshotSource
from draftsmith.llm.client import single_line
from draftsmith.web.store import (
    SessionConflictError,
    SessionLimitError,
    SessionRecord,
    SessionStore,
    StoreUnavailableError,
    VersionedSessionStore,
    is_session_id,
    new_session_id,
)

#: Largest request body accepted, in bytes; over it the API answers 413 (R36).
MAX_BODY_BYTES = 32 * 1024

#: Longest ``message`` a client may submit; over it the API answers 422 (R36).
MAX_MESSAGE_CHARS = 4000

#: Longest error message the API will emit — one sanitized, capped line (R36).
MAX_ERROR_MESSAGE_CHARS = 400

#: The 409 a lost conditional write is answered with (R53). Fixed text.
SESSION_CONFLICT_MESSAGE = (
    "this session changed while the request was being processed; send it again"
)

#: The 503 an unreachable store is answered with (R53). Fixed text: nothing the
#: store or its backend said is ever part of it (R60).
STORE_UNAVAILABLE_MESSAGE = "the session store is unavailable; try again shortly"

#: Content types for the three downloads, keyed by their fixed names (R34).
DELIVERABLE_MEDIA_TYPES: dict[str, str] = {
    ARCHITECTURE_MD: "text/markdown; charset=utf-8",
    COST_ESTIMATE_MD: "text/markdown; charset=utf-8",
    TERRAFORM_ZIP: "application/zip",
}


# --- Error plumbing (R36) ----------------------------------------------------


class ErrorDetail(BaseModel):
    """The inner object of every error body (R36)."""

    model_config = ConfigDict(frozen=True)

    code: str
    message: str
    retryable: bool


class ErrorBody(BaseModel):
    """``{"error": {"code", "message", "retryable"}}`` — the only error shape (R36)."""

    model_config = ConfigDict(frozen=True)

    error: ErrorDetail


class ApiError(Exception):
    """An HTTP-level failure with its R36 code, status and retryability.

    Raised by the routes and rendered by a single exception handler, so there is
    exactly one place that builds an error body.
    """

    def __init__(self, status_code: int, code: str, message: str, *, retryable: bool) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.retryable = retryable
        super().__init__(f"{status_code} {code}")


def error_response(status_code: int, code: str, message: str, *, retryable: bool) -> JSONResponse:
    """Render one R36 error body. The message is always a sanitized single line."""
    body = ErrorBody(
        error=ErrorDetail(code=code, message=sanitize_message(message), retryable=retryable)
    )
    return JSONResponse(status_code=status_code, content=body.model_dump())


def sanitize_message(message: str) -> str:
    """Flatten to one printable, length-capped line (R36, R42).

    Reuses the R2 flattening table so "single line" has one definition in the
    codebase; the cap keeps a long validation summary from becoming a wall of
    text in the UI.
    """
    flattened = single_line(message)
    if len(flattened) > MAX_ERROR_MESSAGE_CHARS:
        flattened = flattened[: MAX_ERROR_MESSAGE_CHARS - 3] + "..."
    return flattened


# --- Request bodies ----------------------------------------------------------


class MessageRequest(BaseModel):
    """``POST /api/sessions/{id}/messages`` body (R34).

    ``extra="forbid"`` makes an unexpected field a schema-invalid body, which
    R36 maps to 422 — the same answer as a wrong type or an over-long message.
    """

    model_config = ConfigDict(extra="forbid")

    message: str = Field(max_length=MAX_MESSAGE_CHARS)


class SelectRequest(BaseModel):
    """``POST /api/sessions/{id}/select`` body (R34).

    ``candidate_id`` is not pattern-checked here: an id outside the stored
    candidate set is a 409 ``unknown_candidate`` (R34), not a 422, and the
    engine checks it before any LLM call.
    """

    model_config = ConfigDict(extra="forbid")

    candidate_id: str


# --- Session view (R35) ------------------------------------------------------


class TranscriptEntry(BaseModel):
    """One chat turn: who said it and what was said."""

    model_config = ConfigDict(frozen=True)

    role: Literal["user", "assistant"]
    text: str


class CandidateView(BaseModel):
    """One candidate option as the UI sees it (R12, R35)."""

    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    summary: str
    tradeoffs: list[str]


class SelectionView(BaseModel):
    """The recorded choice and the model's rationale for it (R13, R35)."""

    model_config = ConfigDict(frozen=True)

    candidate_id: str
    rationale: str


class ComponentView(BaseModel):
    """One designed component, summarized (R35)."""

    model_config = ConfigDict(frozen=True)

    name: str
    kind: ComponentKind
    summary: str


class DesignSummaryView(BaseModel):
    """The final design's summary — no Well-Architected prose, no pricing (R35).

    The full document is a deliverable; this is only what the chat page shows.
    """

    model_config = ConfigDict(frozen=True)

    title: str
    overview: str
    region: str
    components: list[ComponentView]


class SessionView(BaseModel):
    """What every 2xx session response carries (R35).

    Stage-appropriate slots are ``None`` outside their stage: ``question``
    during INTERVIEW, ``candidates`` in SELECTION, ``selection``/``design``/
    ``deliverables`` in COMPLETE. Prompt templates, raw LLM payloads and
    tracebacks appear nowhere.
    """

    model_config = ConfigDict(frozen=True)

    session_id: str
    stage: StageId
    transcript: list[TranscriptEntry]
    question: str | None = None
    candidates: list[CandidateView] | None = None
    selection: SelectionView | None = None
    design: DesignSummaryView | None = None
    deliverables: list[str] | None = None
    deliverables_ready: bool = False


def build_session_view(session: Session, *, deliverables_ready: bool = False) -> SessionView:
    """Project a session into its R35 view."""
    view = SessionView(
        session_id=session.session_id,
        stage=session.stage,
        transcript=[
            TranscriptEntry(role=message.role, text=message.content)
            for message in session.transcript
        ],
        question=_current_question(session),
        candidates=(
            [
                CandidateView(
                    id=option.id,
                    title=option.title,
                    summary=option.summary,
                    tradeoffs=list(option.tradeoffs),
                )
                for option in session.candidates.options
            ]
            if session.stage is StageId.SELECTION and session.candidates is not None
            else None
        ),
        selection=None,
        design=None,
        deliverables=None,
        deliverables_ready=deliverables_ready,
    )
    if session.stage is not StageId.COMPLETE:
        return view
    selection = session.selection
    design = session.design
    return view.model_copy(
        update={
            "selection": (
                None
                if selection is None
                else SelectionView(
                    candidate_id=selection.candidate_id, rationale=selection.rationale
                )
            ),
            "design": (
                None
                if design is None
                else DesignSummaryView(
                    title=design.title,
                    overview=design.overview,
                    region=design.region,
                    components=[
                        ComponentView(
                            name=component.name, kind=component.kind, summary=component.summary
                        )
                        for component in design.components
                    ],
                )
            ),
            "deliverables": list(DELIVERABLE_NAMES),
        }
    )


def _current_question(session: Session) -> str | None:
    """The question awaiting an answer: the last assistant turn, in INTERVIEW."""
    if session.stage is not StageId.INTERVIEW:
        return None
    return next(
        (
            message.content
            for message in reversed(session.transcript)
            if message.role == "assistant"
        ),
        None,
    )


# --- Deliverable cache (A10) -------------------------------------------------


class DeliverableCache:
    """Generated bundles, keyed by session id (R34's idempotency, A10).

    Rendering is deterministic (R31, R46), so caching is an optimization rather
    than a semantic: a regenerated bundle would be byte-identical anyway. The
    bundle lives beside the session rather than on it so the stored
    :class:`~draftsmith.core.models.Session` stays exactly the model the engine
    round-trips and compares for R37.
    """

    def __init__(self) -> None:
        self._bundles: dict[str, Bundle] = {}

    def get(self, session_id: str) -> Bundle | None:
        """The cached bundle for this session, or ``None``."""
        return self._bundles.get(session_id)

    def put(self, session_id: str, bundle: Bundle) -> None:
        """Cache this session's bundle."""
        self._bundles[session_id] = bundle

    def discard(self, session_id: str) -> None:
        """Forget this session's bundle if it has one."""
        self._bundles.pop(session_id, None)

    def prune(self, store: SessionStore) -> None:
        """Drop bundles whose session has expired or been deleted.

        Bounded by the store's session cap, so this is a short sweep run when a
        bundle is added rather than a background task.
        """
        for session_id in [key for key in self._bundles if store.get(key) is None]:
            del self._bundles[session_id]

    def __len__(self) -> int:
        """How many bundles are cached."""
        return len(self._bundles)


# --- Routes (R34) ------------------------------------------------------------


#: One engine step applied to a private copy of the session (R37).
EngineStep = Callable[[Session], Session]


class ApiContext:
    """Everything the routes need, wired once by ``create_app`` (R32).

    The lock registry and the bundle cache below belong to the non-versioned
    path only. Over a :class:`~draftsmith.web.store.VersionedSessionStore` they
    are never touched, so the context holds nothing keyed by a session once a
    request has completed (R55).
    """

    def __init__(
        self,
        engine: Engine,
        store: SessionStore,
        pricing_source: SnapshotSource,
        deliverables: DeliverableCache | None = None,
    ) -> None:
        self.engine = engine
        self.store = store
        self.pricing_source = pricing_source
        self.deliverables = deliverables if deliverables is not None else DeliverableCache()
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    @contextmanager
    def session_lock(self, session_id: str) -> Iterator[None]:
        """Serialize one session's read-modify-write commit (R37).

        R37's commit is read -> deep copy -> engine -> ``put``. Starlette runs
        these ``def`` routes in a threadpool, so two requests for the *same*
        session genuinely overlap and the second ``put`` overwrites a session
        the first never saw: an update is silently lost while both callers get
        200. Holding a per-session lock across the whole cycle turns that into
        correct serialization; different sessions never contend, and the
        single-user localhost case (R32) never contends at all.

        The lock registry is pruned when a session is dropped, and is bounded
        by the store's session cap regardless (R33).
        """
        with self._locks_guard:
            lock = self._locks.setdefault(session_id, threading.Lock())
        with lock:
            yield

    def forget_session(self, session_id: str) -> None:
        """Drop a session's lock and cached bundle once it is gone."""
        with self._locks_guard:
            self._locks.pop(session_id, None)
        self.deliverables.discard(session_id)

    def require_session(self, session_id: str) -> Session:
        """The stored session, or 404 ``unknown_session`` (R36).

        Expired and never-existed ids are answered identically.
        """
        session = self.store.get(session_id)
        if session is None:
            raise _unknown_session()
        return session

    def view(self, session: Session) -> SessionView:
        """The R35 view of ``session``, including whether deliverables exist.

        The non-versioned path's view: readiness is "a bundle is cached here".
        """
        return build_session_view(
            session, deliverables_ready=self.deliverables.get(session.session_id) is not None
        )

    # -- the store decides the commit strategy (R55) --------------------------

    @property
    def versioned(self) -> VersionedSessionStore | None:
        """The store, if it can be shared between processes; else ``None``.

        Asked on every request rather than remembered, so the answer is always
        about the store the context holds now.
        """
        store = self.store
        return store if isinstance(store, VersionedSessionStore) else None

    def commit(self, session_id: str, step: EngineStep) -> SessionView:
        """Run one engine step on a copy and store it only if it succeeded (R37).

        ``step`` receives a deep copy of the stored session. If it raises —
        ``StageError``, ``WrongStageError``, anything — nothing is written.

        Non-versioned store: v1's cycle, serialized by the per-session lock.
        Versioned store: one ``load``, then ``replace`` conditional on the
        version that was read; a request that lost a race raises
        :class:`~draftsmith.web.store.SessionConflictError` (409), and what is
        stored is exactly what the winner wrote (R55).
        """
        versioned = self.versioned
        if versioned is None:
            with self.session_lock(session_id):
                stored = self.require_session(session_id)
                updated = step(stored.model_copy(deep=True))
                self.store.put(updated)
                return self.view(updated)
        record = _require_record(versioned, session_id)
        updated = step(record.session.model_copy(deep=True))
        versioned.replace(updated, expected_version=record.version)
        return build_session_view(updated, deliverables_ready=record.deliverables_generated)


def create_router(context: ApiContext) -> APIRouter:
    """Build the R34 route set bound to ``context``."""
    router = APIRouter()

    @router.post("/api/sessions", status_code=201, response_model=SessionView)
    def create_session() -> SessionView:
        """Create a session and run the opening INTERVIEW turn (R34, A3).

        The store slot is reserved *before* the LLM call, so a request that the
        cap will refuse costs nothing (429 ``session_limit``) and no provider
        call is wasted. On any failure the reservation is dropped again, so a
        failed create stores nothing at all (R34).
        """
        session_id = new_session_id()
        context.store.put(Session(session_id=session_id))
        try:
            session = context.engine.start_session(session_id)
            context.store.put(session)
        except BaseException:
            context.store.delete(session_id)
            context.forget_session(session_id)
            raise
        if context.versioned is not None:
            # A session that has just been created cannot have deliverables,
            # and over a versioned store nothing in this process may say so.
            return build_session_view(session, deliverables_ready=False)
        return context.view(session)

    @router.get("/api/sessions/{session_id}", response_model=SessionView)
    def get_session(session_id: str) -> SessionView:
        """The current session view, or 404 ``unknown_session`` (R34)."""
        versioned = context.versioned
        if versioned is None:
            return context.view(context.require_session(session_id))
        record = _require_record(versioned, session_id)
        return build_session_view(
            record.session, deliverables_ready=record.deliverables_generated
        )

    @router.post("/api/sessions/{session_id}/messages", response_model=SessionView)
    def post_message(session_id: str, body: MessageRequest) -> SessionView:
        """Process one user answer, chaining CANDIDATES on completion (R34).

        Valid only in INTERVIEW; the engine raises ``WrongStageError``
        otherwise, which becomes 409 ``wrong_stage``.
        """
        return context.commit(
            session_id,
            lambda session: context.engine.submit_message(session, body.message),
        )

    @router.post("/api/sessions/{session_id}/select", response_model=SessionView)
    def post_select(session_id: str, body: SelectRequest) -> SessionView:
        """Record the choice and chain SELECTION + DESIGN to COMPLETE (R34).

        An id outside the stored candidate set is rejected before any LLM call
        (409 ``unknown_candidate``).
        """
        return context.commit(
            session_id,
            lambda session: context.engine.select_candidate(session, body.candidate_id),
        )

    @router.post("/api/sessions/{session_id}/deliverables", response_model=SessionView)
    def post_deliverables(session_id: str) -> SessionView:
        """Generate (once) the three artifacts for a COMPLETE session (R34).

        Idempotent: a repeat call returns the cached bytes, which determinism
        (R31, R46) makes indistinguishable from re-rendering.

        Over a versioned store nothing is cached (R62): the bundle is rendered
        once to prove that it renders, the store records that generation
        happened, and every download re-renders from the stored session.
        """
        versioned = context.versioned
        if versioned is None:
            with context.session_lock(session_id):
                session = context.require_session(session_id)
                if session.stage is not StageId.COMPLETE:
                    raise _wrong_stage(StageId.COMPLETE, session.stage)
                if context.deliverables.get(session_id) is None:
                    bundle = build_bundle(session, context.pricing_source)
                    context.deliverables.prune(context.store)
                    context.deliverables.put(session_id, bundle)
                return context.view(session)
        record = _require_record(versioned, session_id)
        if record.session.stage is not StageId.COMPLETE:
            raise _wrong_stage(StageId.COMPLETE, record.session.stage)
        build_bundle(record.session, context.pricing_source)
        if not versioned.mark_deliverables_generated(session_id):
            # The session went away between the read and the marker.
            raise _unknown_session()
        return build_session_view(record.session, deliverables_ready=True)

    @router.get("/api/sessions/{session_id}/deliverables/{name}")
    def download_deliverable(session_id: str, name: str) -> Response:
        """Serve one generated artifact as an attachment (R34).

        The filename is the constant key, never anything a client supplied: an
        unknown ``name`` is a 404 before any lookup, and the served name and
        content type come from :data:`DELIVERABLE_MEDIA_TYPES`.

        The three answers come in the same order whichever store is behind the
        app: unknown session, unknown name, not generated. Over a versioned
        store "generated" is the stored marker and the bundle is re-rendered
        from the stored session (R62).
        """
        versioned = context.versioned
        bundle: Bundle | None
        if versioned is None:
            context.require_session(session_id)
            media_type = _media_type(name)
            bundle = context.deliverables.get(session_id)
        else:
            record = _require_record(versioned, session_id)
            media_type = _media_type(name)
            bundle = (
                build_bundle(record.session, context.pricing_source)
                if record.deliverables_generated
                else None
            )
        if bundle is None:
            raise ApiError(
                409,
                "not_generated",
                "deliverables have not been generated for this session",
                retryable=False,
            )
        content = bundle.as_mapping()[name]
        payload = content.encode("utf-8") if isinstance(content, str) else content
        return Response(
            content=payload,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    return router


def _unknown_session() -> ApiError:
    """The 404 ``unknown_session`` error: unknown and expired ids look alike (R36)."""
    return ApiError(404, "unknown_session", "no such session", retryable=False)


def _require_record(store: VersionedSessionStore, session_id: str) -> SessionRecord:
    """The stored record, or 404 ``unknown_session`` — the request's one ``load`` (R55).

    The id is checked first (R55 (f)): one not in the form
    :func:`~draftsmith.web.store.new_session_id` produces is answered 404
    ``unknown_session`` with no store call and no log record. Every versioned
    branch of every route with a ``{session_id}`` parameter comes through here
    before doing anything else, so a failing id is answered before
    ``unknown_deliverable``; a schema-invalid body has already been answered
    422 by the framework, as in v1.
    """
    if not is_session_id(session_id):
        raise _unknown_session()
    record = store.load(session_id)
    if record is None:
        raise _unknown_session()
    return record


def _media_type(name: str) -> str:
    """The content type for a deliverable name, or 404 ``unknown_deliverable`` (R34)."""
    media_type = DELIVERABLE_MEDIA_TYPES.get(name)
    if media_type is None:
        raise ApiError(404, "unknown_deliverable", "no such deliverable", retryable=False)
    return media_type


def _wrong_stage(expected: StageId, actual: StageId) -> ApiError:
    """The 409 ``wrong_stage`` error, worded identically wherever it is raised."""
    return ApiError(
        409,
        "wrong_stage",
        f"this action requires stage {expected.value}; session is in {actual.value}",
        retryable=False,
    )


# --- Exception handlers (R36) ------------------------------------------------


def handle_api_error(request: Request, exc: Exception) -> Response:
    """Render an :class:`ApiError` — the routes' own 4xx paths."""
    assert isinstance(exc, ApiError)
    return error_response(exc.status_code, exc.code, exc.message, retryable=exc.retryable)


def handle_wrong_stage(request: Request, exc: Exception) -> Response:
    """Engine ``WrongStageError`` → 409 ``wrong_stage`` (R34, R36)."""
    assert isinstance(exc, WrongStageError)
    error = _wrong_stage(exc.expected, exc.actual)
    return error_response(error.status_code, error.code, error.message, retryable=False)


def handle_unknown_candidate(request: Request, exc: Exception) -> Response:
    """Engine ``UnknownCandidateError`` → 409 ``unknown_candidate`` (R34, R36).

    The message never echoes the submitted id.
    """
    assert isinstance(exc, UnknownCandidateError)
    return error_response(
        409,
        "unknown_candidate",
        "that candidate id is not in this session's candidate set",
        retryable=False,
    )


def handle_missing_design(request: Request, exc: Exception) -> Response:
    """``MissingDesignError`` → 409 ``wrong_stage`` (A-h7).

    Unreachable through the routes, which require COMPLETE before rendering;
    mapped rather than left to crash so a future caller cannot 500 on it.
    """
    assert isinstance(exc, MissingDesignError)
    return error_response(
        409, "wrong_stage", "this session has no final design to render", retryable=False
    )


def handle_session_limit(request: Request, exc: Exception) -> Response:
    """``SessionLimitError`` → 429 ``session_limit`` (R33, R36).

    Retryable: a slot frees up when a session expires, so repeating later can
    succeed.
    """
    assert isinstance(exc, SessionLimitError)
    return error_response(
        429, "session_limit", "too many live sessions; try again later", retryable=True
    )


def handle_session_conflict(request: Request, exc: Exception) -> Response:
    """``SessionConflictError`` → 409 ``session_conflict`` (R53).

    Another request for the same session committed first; nothing of this one
    was written. Retryable: sent again, it runs against the new state.
    """
    assert isinstance(exc, SessionConflictError)
    return error_response(409, "session_conflict", SESSION_CONFLICT_MESSAGE, retryable=True)


def handle_store_unavailable(request: Request, exc: Exception) -> Response:
    """``StoreUnavailableError`` → 503 ``store_unavailable`` (R53).

    The body is this module's fixed text. The exception's own message is not
    read, so nothing a store or its backend said can reach a response (R60).
    """
    assert isinstance(exc, StoreUnavailableError)
    return error_response(503, "store_unavailable", STORE_UNAVAILABLE_MESSAGE, retryable=True)


def handle_stage_error(request: Request, exc: Exception) -> Response:
    """``StageError`` → 502 ``stage_error`` (R36).

    The message names the stage and carries the caller's sanitized detail —
    schema locations and error kinds only, never LLM payload content. Nothing
    was committed (R37), so a ``retryable: true`` answer invites the client to
    repeat the identical request.
    """
    assert isinstance(exc, StageError)
    return error_response(
        502, "stage_error", f"{exc.stage} stage failed: {exc.detail}", retryable=exc.retryable
    )


def handle_deliverable_error(request: Request, exc: Exception) -> Response:
    """``DeliverableError`` → 500 ``deliverable_error`` (R28 fail-closed).

    Unreachable by construction of the R28 slug pipeline; mapped so that if it
    ever fires the client gets the standard error shape and no traceback.
    """
    assert isinstance(exc, DeliverableError)
    return error_response(
        500, "deliverable_error", "a deliverable could not be rendered safely", retryable=False
    )
