"""The app factory: dependency-injected wiring, middleware, static page (R32, R39).

:func:`create_app` takes its LLM client and session store as arguments and
builds everything else from them, so the whole API is exercisable offline with
:class:`~draftsmith.llm.fixture.FixtureLLMClient` and no credentials of any kind
(R45). Nothing here reads the environment, auto-detects credentials or picks a
provider: provider selection is wiring in the entry point and lands with the
real adapters (R43, increment 5).

**Localhost only.** v1 has no authentication, no authorization, no rate
limiting and no TLS; it is a demo you run on your own machine. Build the app
and serve it on loopback::

    from draftsmith.llm.fixture import FixtureLLMClient
    from draftsmith.web.app import create_app, serve
    from draftsmith.web.store import InMemorySessionStore

    serve(create_app(FixtureLLMClient(script), InMemorySessionStore()))

:func:`serve` refuses any non-loopback host, and a ``uvicorn --factory`` target
works the same way as long as the factory it names binds ``127.0.0.1``. Never
expose the port beyond loopback (Security considerations; README, T14).

**Two factories, one assembly.** :func:`create_app` is the localhost factory
and its signature is pinned (R32). The hosted demo is a different factory in a
different module (:mod:`draftsmith.web.hosted`), not a flag on this one. Both
build their app through :func:`assemble_app`, which is where the routes, the
handlers, the body cap and the static mount are wired exactly once; the two
factories differ only in what they hand it — the client, the page body, and
the outermost layer that stamps headers on every response.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Protocol

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from draftsmith import __version__
from draftsmith.core.engine import Engine, StageProvider, UnknownCandidateError, WrongStageError
from draftsmith.core.errors import DeliverableError, StageError
from draftsmith.deliverables.archdoc import MissingDesignError
from draftsmith.deliverables.cost import SnapshotSource
from draftsmith.llm.client import LLMClient
from draftsmith.pricing.snapshot import SnapshotPricingSource
from draftsmith.stages.provider import DefaultStageProvider
from draftsmith.stages.vocabulary import VocabularySource, vocabulary_from_source
from draftsmith.web.api import (
    MAX_BODY_BYTES,
    ApiContext,
    ApiError,
    create_router,
    error_response,
    handle_api_error,
    handle_deliverable_error,
    handle_missing_design,
    handle_session_conflict,
    handle_session_limit,
    handle_stage_error,
    handle_store_unavailable,
    handle_unknown_candidate,
    handle_wrong_stage,
)
from draftsmith.web.store import (
    SessionConflictError,
    SessionLimitError,
    SessionStore,
    StoreUnavailableError,
)

#: The exact policy R39 pins, byte for byte.
CONTENT_SECURITY_POLICY = "default-src 'self'; frame-ancestors 'none'; form-action 'self'"

#: Sent on every response (R39). ``default-src 'self'`` also bans inline script
#: and inline style, which is why the page loads both from separate files.
SECURITY_HEADERS: dict[str, str] = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
}

#: The static chat page's directory (package data, served read-only).
STATIC_DIR = Path(__file__).parent / "static"

#: The only kind of host v1 may bind (R32; Security considerations).
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000

#: The app's self-description. Not served (the schema routes are disabled).
LOCALHOST_DESCRIPTION = "Localhost AWS solutions-architect chatbot. No auth: bind 127.0.0.1 only."

#: Wraps the finished application stack in its outermost ASGI layer.
OutermostLayer = Callable[[ASGIApp], ASGIApp]

#: Headers that depend on the response: called with the request path and the
#: status code, for every response, at the outermost layer.
PerResponseHeaders = Callable[[str, int], Mapping[str, str]]


class PricingSnapshot(SnapshotSource, VocabularySource, Protocol):
    """Everything the web layer needs from a pricing snapshot, in one type.

    The two halves are declared where they are used — ``deliverables.cost``
    wants rates, regions and provenance; ``stages.vocabulary`` wants the price
    keys the R8 prompt enumerations are generated from — and the web layer is
    the one place that needs both at once, so it is the right place to join
    them. The vendored ``SnapshotPricingSource`` satisfies it structurally.
    """


class BodyTooLargeError(Exception):
    """The request body ran past the cap while being read (R36 → 413).

    Raised from the wrapped ``receive`` for a body that arrives without a
    ``Content-Length`` (chunked), where the header pre-check cannot see the
    size in advance. Carries the cap it broke so the 413 names the configured
    limit rather than the module default.
    """

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes
        super().__init__(f"request body exceeds the {max_bytes} byte limit")


class SecurityHeadersMiddleware:
    """Stamp R39's headers onto **every** response.

    Plain ASGI, and installed outside the whole application stack (see
    :meth:`_DraftsmithApp.build_middleware_stack`), so it covers responses it
    does not generate: static files, router 404s, the body cap's 413,
    validation errors, and even the server's last-resort 500. Existing values
    are replaced rather than appended, so nothing downstream can weaken the
    policy or emit it twice.

    ``per_response`` is the hook the hosted factory uses (R51): a pure function
    of the request path and the status code whose headers are stamped in the
    same place and by the same replace-not-append rule, so a header that
    depends on the response — ``Cache-Control`` — also covers responses no
    route generated. Localhost apps pass none and behave exactly as before.
    """

    def __init__(
        self,
        app: ASGIApp,
        headers: dict[str, str] | None = None,
        *,
        per_response: PerResponseHeaders | None = None,
    ) -> None:
        self.app = app
        self.headers = dict(headers if headers is not None else SECURITY_HEADERS)
        self.per_response = per_response
        self._encoded = _encode_headers(self.headers)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                stamped = self._encoded
                if self.per_response is not None:
                    extra = self.per_response(scope["path"], message["status"])
                    stamped = {**stamped, **_encode_headers(extra)}
                headers = [
                    (name, value)
                    for name, value in message.get("headers", [])
                    if name.lower() not in stamped
                ]
                headers.extend(stamped.items())
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def _encode_headers(headers: Mapping[str, str]) -> dict[bytes, bytes]:
    """Header names lower-cased and both halves encoded, as ASGI carries them."""
    return {
        name.lower().encode("latin-1"): value.encode("latin-1") for name, value in headers.items()
    }


class BodyLimitMiddleware:
    """Refuse request bodies over the cap with 413 (R36).

    Two layers: a ``Content-Length`` pre-check that answers before a byte of
    body is read, and a counting wrapper around ``receive`` for bodies that
    arrive without one, which raises :class:`BodyTooLargeError` — mapped to the
    same 413 body — rather than letting an unbounded stream accumulate.
    """

    def __init__(self, app: ASGIApp, max_bytes: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = _content_length(scope)
        if declared is not None and declared > self.max_bytes:
            await _body_too_large_response(self.max_bytes)(scope, receive, send)
            return

        received = 0

        async def receive_capped() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise BodyTooLargeError(self.max_bytes)
            return message

        await self.app(scope, receive_capped, send)


def _content_length(scope: Scope) -> int | None:
    """The declared body size, or ``None`` when absent or unparseable."""
    for name, value in scope.get("headers", []):
        if name.lower() == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


def _body_too_large_response(max_bytes: int) -> Response:
    return error_response(
        413, "body_too_large", f"request body exceeds the {max_bytes} byte limit", retryable=False
    )


def handle_body_too_large(request: Request, exc: Exception) -> Response:
    """A body that ran past the cap mid-stream → 413 (R36)."""
    assert isinstance(exc, BodyTooLargeError)
    return _body_too_large_response(exc.max_bytes)


def handle_validation_error(request: Request, exc: Exception) -> Response:
    """A schema-invalid body → 422 ``invalid_request`` (R36).

    The message is built from field locations and pydantic's own messages only;
    submitted values are deliberately dropped, so an over-long or hostile
    string is never echoed back into a response.

    Nothing client-supplied reaches it, keys included (BUG-8). With
    ``extra="forbid"`` (A-j7) the *location* of an unexpected field is the key
    the caller chose, so those errors are reported by count instead of by name;
    any other location component that is not a declared-field identifier or a
    list index is replaced too, so a future model with dict-keyed fields cannot
    reopen the hole.
    """
    assert isinstance(exc, RequestValidationError)
    problems: list[str] = []
    unexpected = 0
    for error in exc.errors():
        if error["type"] == "extra_forbidden":
            unexpected += 1
            continue
        location = ".".join(_safe_loc_part(part) for part in error["loc"])
        problems.append(f"{location}: {error['msg']}")
    if unexpected:
        problems.append(
            f"body: {unexpected} unexpected field{'s' if unexpected > 1 else ''} "
            "(not permitted)"
        )
    return error_response(
        422,
        "invalid_request",
        "; ".join(problems) or "request body failed validation",
        retryable=False,
    )


def _safe_loc_part(part: object) -> str:
    """One component of a pydantic error location, with nothing caller-chosen.

    Declared field names are identifiers and list positions are integers; both
    come from the model, not the request. Anything else is caller-influenced
    and is reported positionally instead of quoted (BUG-8).
    """
    if isinstance(part, int):
        return str(part)
    text = str(part)
    return text if text.isidentifier() else "<field>"


#: Codes for the HTTP errors the framework raises before a route is reached.
_HTTP_ERROR_CODES: dict[int, str] = {404: "not_found", 405: "method_not_allowed"}


def handle_http_exception(request: Request, exc: Exception) -> Response:
    """Framework-raised ``HTTPException`` → the R36 error body.

    Unknown paths and wrong methods answer in the same shape as everything
    else, so a client never has to parse two error formats.

    One rewrite: the framework wraps *any* exception raised while reading the
    request body — :class:`BodyTooLargeError` included — into a generic 400, so
    an over-long chunked body would otherwise lose its 413. The cause is
    inspected and the R36 answer restored.
    """
    assert isinstance(exc, StarletteHTTPException)
    cause = exc.__cause__
    if isinstance(cause, BodyTooLargeError):
        return _body_too_large_response(cause.max_bytes)
    code = _HTTP_ERROR_CODES.get(exc.status_code, "http_error")
    detail = exc.detail if isinstance(exc.detail, str) else "request failed"
    return error_response(exc.status_code, code, detail, retryable=False)


def handle_unexpected_error(request: Request, exc: Exception) -> Response:
    """Anything unhandled → a bare 500 carrying no internals (R35, R42).

    This is the crash path, not a product path: every failure the app can
    actually produce has its own handler above. The server re-raises after
    sending this, so a real bug still surfaces with its traceback in the logs
    and in ``TestClient``.
    """
    return internal_error_response()


def internal_error_response() -> Response:
    """The bare 500: the R36 shape and nothing about what went wrong."""
    return error_response(500, "internal_error", "internal error", retryable=False)


class _DraftsmithApp(FastAPI):
    """FastAPI with R39's headers wrapped around the *entire* stack.

    ``add_middleware`` can only install inside the server's error handler, which
    would leave the last-resort 500 without a CSP. Overriding the documented
    stack builder puts :class:`SecurityHeadersMiddleware` outside everything, so
    "every HTTP response carries the headers" is true without exception.

    ``outermost`` is that outside layer. It defaults to the R39 middleware as
    is; the hosted factory supplies its own (R51, R65), which is how its
    headers end up at this same layer rather than one further in.
    """

    def __init__(
        self, *args: Any, outermost: OutermostLayer = SecurityHeadersMiddleware, **kwargs: Any
    ) -> None:
        super().__init__(*args, **kwargs)
        self._outermost = outermost

    def build_middleware_stack(self) -> ASGIApp:
        return self._outermost(super().build_middleware_stack())


def create_app(
    llm_client: LLMClient,
    store: SessionStore,
    *,
    pricing_source: PricingSnapshot | None = None,
    stage_provider: StageProvider | None = None,
    max_body_bytes: int = MAX_BODY_BYTES,
    static_dir: Path | None = None,
) -> FastAPI:
    """Build the app around an injected LLM client and session store (R32).

    Args:
        llm_client: any :class:`~draftsmith.llm.client.LLMClient`; the offline
            suite passes a ``FixtureLLMClient``.
        store: where sessions live (R33).
        pricing_source: the pricing snapshot, which also supplies the R8 prompt
            vocabulary; defaults to the bundled snapshot.
        stage_provider: overrides the stage wiring; the default builds its
            prompt enumerations from ``pricing_source`` (R8).
        max_body_bytes: request-body cap (R36).
        static_dir: overrides the static chat page's directory.

    Returns:
        A ``FastAPI`` app that reads no environment variable and opens no
        socket of its own, so two apps built from equal arguments behave
        identically (R45, R46).
    """
    return assemble_app(
        llm_client,
        store,
        pricing_source=pricing_source,
        stage_provider=stage_provider,
        max_body_bytes=max_body_bytes,
        static_dir=static_dir,
    )


def assemble_app(
    llm_client: LLMClient,
    store: SessionStore,
    *,
    pricing_source: PricingSnapshot | None = None,
    stage_provider: StageProvider | None = None,
    max_body_bytes: int = MAX_BODY_BYTES,
    static_dir: Path | None = None,
    page: bytes | None = None,
    outermost: OutermostLayer = SecurityHeadersMiddleware,
    description: str = LOCALHOST_DESCRIPTION,
) -> FastAPI:
    """Wire one app: the single assembly behind both factories.

    Called with only :func:`create_app`'s arguments it builds exactly the v1
    localhost app — that is all :func:`create_app` does. The three further
    arguments are mechanisms, not a mode switch, and each defaults to v1's
    behaviour:

    Args:
        llm_client: as :func:`create_app`.
        store: as :func:`create_app`.
        pricing_source: as :func:`create_app`.
        stage_provider: as :func:`create_app`.
        max_body_bytes: as :func:`create_app`.
        static_dir: as :func:`create_app`.
        page: the body ``GET /`` answers with. ``None`` serves ``index.html``
            from the static directory as a file, byte for byte.
        outermost: the layer wrapped around the whole stack; by default the
            R39 headers and nothing else.
        description: the app's self-description (never served).

    Like :func:`create_app`, it reads no environment variable and opens no
    socket.
    """
    source: PricingSnapshot = (
        pricing_source if pricing_source is not None else SnapshotPricingSource()
    )
    stages: StageProvider = (
        stage_provider
        if stage_provider is not None
        else DefaultStageProvider(vocabulary_from_source(source))
    )
    context = ApiContext(Engine(llm_client, stages), store, source)
    assets = static_dir if static_dir is not None else STATIC_DIR

    app = _DraftsmithApp(
        title="draftsmith",
        version=__version__,
        description=description,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        outermost=outermost,
    )
    #: Handy for tests and for a future entry point; the routes use the closure.
    app.state.context = context

    app.add_middleware(BodyLimitMiddleware, max_bytes=max_body_bytes)

    app.add_exception_handler(ApiError, handle_api_error)
    app.add_exception_handler(WrongStageError, handle_wrong_stage)
    app.add_exception_handler(UnknownCandidateError, handle_unknown_candidate)
    app.add_exception_handler(MissingDesignError, handle_missing_design)
    app.add_exception_handler(SessionLimitError, handle_session_limit)
    app.add_exception_handler(SessionConflictError, handle_session_conflict)
    app.add_exception_handler(StoreUnavailableError, handle_store_unavailable)
    app.add_exception_handler(StageError, handle_stage_error)
    app.add_exception_handler(DeliverableError, handle_deliverable_error)
    app.add_exception_handler(BodyTooLargeError, handle_body_too_large)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, handle_http_exception)
    app.add_exception_handler(Exception, handle_unexpected_error)

    app.include_router(create_router(context))

    index = assets / "index.html"
    app.mount("/static", StaticFiles(directory=assets), name="static")

    if page is None:

        @app.get("/", include_in_schema=False)
        def chat_page() -> FileResponse:
            """The single-page chat UI (R34, R38)."""
            return FileResponse(index, media_type="text/html; charset=utf-8")

    else:
        body = page

        @app.get("/", include_in_schema=False)
        def supplied_page() -> Response:
            """The chat UI, from the body the factory computed when it built the app."""
            return Response(content=body, media_type="text/html; charset=utf-8")

    return app


def serve(app: FastAPI, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    """Run ``app`` on a loopback address only (R32).

    Refuses any other host: v1 has no authentication, and the single control
    that makes that acceptable is a socket unreachable from off the machine.
    ``uvicorn`` is imported inside the function so importing the package never
    pulls in a server.
    """
    if not _is_loopback(host):
        raise ValueError(
            f"refusing to bind {host!r}: draftsmith v1 has no authentication and "
            "must be served on loopback only"
        )
    import uvicorn

    uvicorn.run(app, host=host, port=port)


def _is_loopback(host: str) -> bool:
    """Whether ``host`` names a loopback address (``localhost`` included)."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
