"""The JSON API: routes (R34), session views (R35), errors (R36), commit (R37).

Every engine-invoking route follows the same three-step shape:

1. fetch the stored session (404 ``unknown_session`` if it is gone),
2. run the engine against a **deep copy** of it,
3. store the copy only when the request's entire stage chain succeeded.

So a :class:`~draftsmith.core.errors.StageError` anywhere in the chain leaves
the stored session byte-for-byte what it was — including a mid-chain failure,
where an already-succeeded interview turn is rolled back with everything else —
and the identical request can simply be re-sent (R16, R37, A2).

Errors never leak internals: the body is always
``{"error": {"code", "message", "retryable"}}`` with a sanitized single-line
message, and the session view carries transcript and model data only, never a
prompt template, a raw LLM payload or a traceback (R35, R36).
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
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
from draftsmith.web.store import SessionLimitError, SessionStore, new_session_id

#: Largest request body accepted, in bytes; over it the API answers 413 (R36).
MAX_BODY_BYTES = 32 * 1024

#: Longest ``message`` a client may submit; over it the API answers 422 (R36).
MAX_MESSAGE_CHARS = 4000

#: Longest error message the API will emit — one sanitized, capped line (R36).
MAX_ERROR_MESSAGE_CHARS = 400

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


class ApiContext:
    """Everything the routes need, wired once by ``create_app`` (R32)."""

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
            raise ApiError(404, "unknown_session", "no such session", retryable=False)
        return session

    def view(self, session: Session) -> SessionView:
        """The R35 view of ``session``, including whether deliverables exist."""
        return build_session_view(
            session, deliverables_ready=self.deliverables.get(session.session_id) is not None
        )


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
        return context.view(session)

    @router.get("/api/sessions/{session_id}", response_model=SessionView)
    def get_session(session_id: str) -> SessionView:
        """The current session view, or 404 ``unknown_session`` (R34)."""
        return context.view(context.require_session(session_id))

    @router.post("/api/sessions/{session_id}/messages", response_model=SessionView)
    def post_message(session_id: str, body: MessageRequest) -> SessionView:
        """Process one user answer, chaining CANDIDATES on completion (R34).

        Valid only in INTERVIEW; the engine raises ``WrongStageError``
        otherwise, which becomes 409 ``wrong_stage``.
        """
        with context.session_lock(session_id):
            stored = context.require_session(session_id)
            updated = context.engine.submit_message(stored.model_copy(deep=True), body.message)
            context.store.put(updated)
            return context.view(updated)

    @router.post("/api/sessions/{session_id}/select", response_model=SessionView)
    def post_select(session_id: str, body: SelectRequest) -> SessionView:
        """Record the choice and chain SELECTION + DESIGN to COMPLETE (R34).

        An id outside the stored candidate set is rejected before any LLM call
        (409 ``unknown_candidate``).
        """
        with context.session_lock(session_id):
            stored = context.require_session(session_id)
            updated = context.engine.select_candidate(
                stored.model_copy(deep=True), body.candidate_id
            )
            context.store.put(updated)
            return context.view(updated)

    @router.post("/api/sessions/{session_id}/deliverables", response_model=SessionView)
    def post_deliverables(session_id: str) -> SessionView:
        """Generate (once) the three artifacts for a COMPLETE session (R34).

        Idempotent: a repeat call returns the cached bytes, which determinism
        (R31, R46) makes indistinguishable from re-rendering.
        """
        with context.session_lock(session_id):
            session = context.require_session(session_id)
            if session.stage is not StageId.COMPLETE:
                raise _wrong_stage(StageId.COMPLETE, session.stage)
            if context.deliverables.get(session_id) is None:
                bundle = build_bundle(session, context.pricing_source)
                context.deliverables.prune(context.store)
                context.deliverables.put(session_id, bundle)
            return context.view(session)

    @router.get("/api/sessions/{session_id}/deliverables/{name}")
    def download_deliverable(session_id: str, name: str) -> Response:
        """Serve one generated artifact as an attachment (R34).

        The filename is the constant key, never anything a client supplied: an
        unknown ``name`` is a 404 before any lookup, and the served name and
        content type come from :data:`DELIVERABLE_MEDIA_TYPES`.
        """
        context.require_session(session_id)
        media_type = DELIVERABLE_MEDIA_TYPES.get(name)
        if media_type is None:
            raise ApiError(404, "unknown_deliverable", "no such deliverable", retryable=False)
        bundle = context.deliverables.get(session_id)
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
