"""Hosted mode: the public demo's app factory and its fail-closed settings (R47-R52).

draftsmith has two ways to run and they are two factories, not one factory
with a switch (A13). :func:`draftsmith.web.app.create_app` builds the localhost
app. :func:`create_hosted_app`, here, builds the app that faces the internet:
the same routes, engine, deliverables and page, with four differences.

1. **The model is the built-in demo, always (R48).** This factory constructs
   :class:`~draftsmith.web.provider.DemoLLMClient` itself. It has no client
   parameter, imports no adapter, and consults no provider selection, so there
   is nothing to configure it away from the demo with.
2. **The banner tells the truth (R50).** ``GET /`` answers with ``index.html``
   in which the localhost posture line is replaced by the public one. The
   substitution is made once, when the app is built, and building fails unless
   it could be made exactly once.
3. **Every response carries the hosted headers (R51).** The two v1 headers,
   plus HSTS and ``X-Robots-Tag``, plus exactly one ``Cache-Control``: static
   files that were actually served may be cached, and *everything else* —
   every API answer, the page, the downloads, every error — is ``no-store``.
4. **No HTML file is served under ``/static/`` (R52 (a)).** ``GET /`` is
   the only URL that serves the page. The static mount refuses any file whose
   name ends in ``.html`` or ``.htm``, decided on the file it resolved rather
   than on the request string, so ``/static/index.html`` — which would be the
   unmodified page, localhost banner and all — is a 404 however it is spelled.
5. **No redirects (R52 (b)).** The framework answers a path that differs from
   a route only by a trailing slash — ``/static`` included — with a 307 to the
   other spelling, as an absolute URL built from the request's ``Host``.
   Behind the edge that host is the function's own, which refuses browsers,
   so hosted mode answers such a path 404 in the R36 shape instead. 304 Not
   Modified is not a redirect and is unaffected.
6. **Nothing a visitor typed reaches a log (R65).** An exception that escapes
   the app is answered with the bare 500 and logged as one line of fixed text,
   a guarded class name and code locations. It is not re-raised to whatever
   runs the app, whose logger would print its message.

Hosted mode is obtained by calling :func:`create_hosted_app` and in no other
way: no environment variable, argument, header or query parameter turns one
kind of app into the other.

**Pure.** This module reads no environment — :func:`hosted_settings` is a
function of the mapping it is handed — opens no socket and imports no SDK. The
impure shell that supplies the real environment and a real DynamoDB client is
the entry module outside the package.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePath
from types import TracebackType
from typing import Any, Final

from fastapi import FastAPI
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.routing import Mount
from starlette.staticfiles import PathLike, StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from draftsmith.llm.client import single_line
from draftsmith.web.app import (
    SECURITY_HEADERS,
    STATIC_DIR,
    PricingSnapshot,
    SecurityHeadersMiddleware,
    assemble_app,
    internal_error_response,
)
from draftsmith.web.provider import FIXTURE_PROVIDER, MODEL_ENV, PROVIDER_ENV, DemoLLMClient
from draftsmith.web.store import SessionStore

logger = logging.getLogger(__name__)

# --- Settings (R49) ----------------------------------------------------------

#: Names the table sessions are stored in. The only variable hosted mode needs.
TABLE_ENV: Final = "DRAFTSMITH_SESSIONS_TABLE"

#: A provider credential. Its presence alone is refused.
API_KEY_ENV: Final = "ANTHROPIC_API_KEY"

#: What a table name must look like, start to end.
TABLE_NAME_PATTERN: Final = re.compile(r"[A-Za-z0-9_.-]{3,255}")

#: How long a hosted session lives after its last write, in seconds.
SESSION_TTL_SECONDS: Final = 3600

#: Longest configuration error line.
MAX_CONFIG_MESSAGE_CHARS: Final = 400


class HostedConfigError(RuntimeError):
    """The environment is not one a hosted app may start in (R49).

    One sanitized line built from fixed text and variable *names*. No value of
    any variable is ever interpolated into it — the same discipline as the
    startup errors of provider selection (v1 R42).
    """

    def __init__(self, message: str) -> None:
        flattened = single_line(message)[:MAX_CONFIG_MESSAGE_CHARS]
        super().__init__(flattened)
        self.message = flattened


@dataclass(frozen=True)
class HostedSettings:
    """Everything the hosted entry point needs from its environment."""

    table_name: str
    session_ttl_seconds: int = SESSION_TTL_SECONDS


def hosted_settings(environ: Mapping[str, str]) -> HostedSettings:
    """Validate a hosted environment, or refuse it (R49). Pure.

    Fails closed: an environment that names a real provider, a model or an API
    key is not "ignored and the demo used anyway" — it is a deployment that
    someone has tried to point at a model, and it does not start. Reads the
    four keys named here and no other.

    Raises:
        HostedConfigError: the provider variable is present with a stripped
            value other than the empty string or ``fixture``; the model
            variable is present and non-empty; the API key variable is present
            and non-empty; or the table variable is absent or malformed. Every
            violation is listed, by variable name only.
    """
    problems: list[str] = []
    provider = environ.get(PROVIDER_ENV)
    if provider is not None and provider.strip() not in ("", FIXTURE_PROVIDER):
        problems.append(f"{PROVIDER_ENV} selects a provider other than {FIXTURE_PROVIDER}")
    if environ.get(MODEL_ENV):
        problems.append(f"{MODEL_ENV} is set")
    if environ.get(API_KEY_ENV):
        problems.append(f"{API_KEY_ENV} is set")
    table_name = environ.get(TABLE_ENV)
    if table_name is None:
        problems.append(f"{TABLE_ENV} is not set")
    elif TABLE_NAME_PATTERN.fullmatch(table_name) is None:
        problems.append(f"{TABLE_ENV} is not a table identifier (3-255 of A-Z a-z 0-9 _ . -)")
    if problems or table_name is None:
        raise HostedConfigError("hosted settings refused: " + "; ".join(problems))
    return HostedSettings(table_name=table_name)


# --- The banner (R50) --------------------------------------------------------

#: The posture line ``index.html`` ships with. Must occur exactly once.
LOCALHOST_POSTURE_ELEMENT: Final = (
    '<p class="posture">Localhost demo &mdash; no authentication. '
    "Do not expose this port.</p>"
)

#: What a hosted page says in its place.
HOSTED_POSTURE_ELEMENT: Final = (
    '<p class="posture">Public demo &mdash; built-in sample model, no login. '
    "Do not enter confidential information; what you type is stored temporarily.</p>"
)


class HostedPageError(ValueError):
    """``index.html`` cannot be turned into the hosted page (R50)."""


def hosted_page(index_html: bytes) -> bytes:
    """``index.html`` with the localhost posture element replaced (R50). Pure.

    The result differs from the input in that one element and nowhere else.

    Raises:
        HostedPageError: the localhost element does not occur exactly once, or
            the result would not carry the hosted element exactly once. A
            hosted page with the localhost banner, with two banners or with
            none must be impossible to build, so it is impossible to serve.
    """
    localhost = LOCALHOST_POSTURE_ELEMENT.encode("utf-8")
    hosted = HOSTED_POSTURE_ELEMENT.encode("utf-8")
    found = index_html.count(localhost)
    if found != 1:
        raise HostedPageError(
            f"index.html must contain the localhost posture element exactly once; found {found}"
        )
    page = index_html.replace(localhost, hosted)
    if page.count(hosted) != 1:
        raise HostedPageError("index.html already contains the hosted posture element")
    return page


# --- No HTML under /static/ (R52 (a)) -----------------------------------------

#: File-name endings the hosted static mount never serves, compared case-insensitively.
HTML_SUFFIXES: Final = (".html", ".htm")

#: The name the factory gives the static mount; the hosted factory finds it by it.
STATIC_MOUNT_NAME: Final = "static"


def is_html_file(path: PathLike) -> bool:
    """Whether a file's name ends in ``.html`` or ``.htm``, in any case. Pure."""
    return PurePath(path).name.casefold().endswith(HTML_SUFFIXES)


class NoHtmlStaticFiles(StaticFiles):
    """The static mount, minus every HTML file (R52 (a), BUG-12).

    :meth:`file_response` is where the static handler serves a regular file it
    has already resolved — dot segments removed, doubled slashes collapsed,
    percent-encoding decoded, symlinks followed to their target — for ``GET``
    and ``HEAD`` alike and before any conditional-request handling. Refusing
    there, on the resolved path, means no spelling of a request can reach an
    HTML file and no HTML file added later can be served. The refusal is the
    same ``HTTPException(404)`` the mount raises for a missing file, so it is
    answered in the R36 shape (``not_found``) and marked ``no-store``.

    The remaining arguments are passed through untouched; they are taken as
    ``*args`` so this module need not import ``os`` for their types (the
    hosted module imports nothing that could read the environment).
    """

    def file_response(self, full_path: PathLike, *args: Any, **kwargs: Any) -> Response:
        if is_html_file(full_path):
            raise HTTPException(status_code=404)
        return super().file_response(full_path, *args, **kwargs)


# --- Response headers (R51) --------------------------------------------------

#: On every hosted response: v1's two headers, HSTS, and no indexing.
HOSTED_HEADERS: Final[dict[str, str]] = {
    **SECURITY_HEADERS,
    "Strict-Transport-Security": "max-age=31536000",
    "X-Robots-Tag": "noindex, nofollow",
}

#: Paths the edge may cache begin with this. No such path can answer with
#: session data (R52): everything under it is routed to the static mount.
STATIC_PREFIX: Final = "/static/"

#: A static file may be kept five minutes by a browser and a day by the edge.
STATIC_CACHE_CONTROL: Final = "public, max-age=300, s-maxage=86400"

#: Every other response must not be stored by anyone.
NO_STORE: Final = "no-store"

#: The statuses with which a static file is actually served.
CACHEABLE_STATUSES: Final = frozenset({200, 206, 304})


def cache_control(path: str, status: int) -> str:
    """The one ``Cache-Control`` value for a response (R51). Pure.

    Cacheable only when both hold: the path is under the static prefix *and*
    the status says a file was served. A static 404, and every API answer,
    page, download and error, is ``no-store``.
    """
    if path.startswith(STATIC_PREFIX) and status in CACHEABLE_STATUSES:
        return STATIC_CACHE_CONTROL
    return NO_STORE


def response_headers(path: str, status: int) -> dict[str, str]:
    """The response-dependent hosted headers, for the outermost layer's hook."""
    return {"Cache-Control": cache_control(path, status)}


# --- Containing a crash (R65) ------------------------------------------------

#: The single record an escaped exception produces: status, class, locations.
UNHANDLED_LOG: Final = "unhandled exception answered with status %d: %s at %s"

#: Logged in place of a class name that does not look like one.
FALLBACK_EXCEPTION_NAME: Final = "UnclassifiedError"

#: How many frames of the traceback are located, innermost first.
MAX_LOGGED_FRAMES: Final = 6

#: An exception class name and nothing else. The same two conditions as the
#: adapters' guard, which web modules may not import: the conventional suffix,
#: and no long uniform-case run — a credential is a valid identifier too, and
#: remains one with ``Error`` appended (v1 BUG-9).
_EXCEPTION_NAME: Final = re.compile(
    r"(?![A-Za-z0-9]*[A-Z0-9]{8})[A-Z][A-Za-z0-9]{0,32}(?:Error|Exception)"
)


def safe_exception_name(exc: BaseException) -> str:
    """The exception's class name if it looks like one, else a fixed label."""
    name = type(exc).__name__
    return name if _EXCEPTION_NAME.fullmatch(name) else FALLBACK_EXCEPTION_NAME


def frame_locations(traceback: TracebackType | None) -> str:
    """Where an exception travelled: ``file:line in function``, innermost first.

    Read from code objects only — file names, line numbers and function names,
    which come from source files. No source line is loaded, no local variable
    is touched, and nothing from the exception's message or arguments is read.
    """
    locations: list[str] = []
    while traceback is not None:
        code = traceback.tb_frame.f_code
        file = "/".join(Path(code.co_filename).parts[-2:])
        locations.append(f"{file}:{traceback.tb_lineno} in {code.co_name}")
        traceback = traceback.tb_next
    innermost_first = locations[::-1][:MAX_LOGGED_FRAMES]
    return single_line("; ".join(innermost_first)) or "an unknown location"


class ContainedErrorsMiddleware:
    """Answer and log an escaped exception here; do not pass it on (R65).

    The framework's own last-resort handler sends the bare 500 and then
    re-raises, so that a server can log the error. In hosted mode "the server"
    is an adapter and a runtime whose loggers print the exception's message,
    and a message can quote what a visitor typed. This layer sits just inside
    the header layer, takes the exception, emits exactly one sanitized record
    and lets nothing further out see it. If no response had been started, it
    sends the bare 500 itself.

    ``Exception`` only: an interrupt or an exit still propagates.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = False

        async def send_tracking(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, send_tracking)
            return
        except Exception as exc:
            name = safe_exception_name(exc)
            locations = frame_locations(exc.__traceback__)
        logger.error(UNHANDLED_LOG, 500, name, locations)
        if not started:
            await internal_error_response()(scope, receive, send)


def hosted_outermost(inner: ASGIApp) -> ASGIApp:
    """The hosted app's outside layers: headers around crash containment.

    Headers are outermost — the same place v1 puts its two — so they cover the
    500 the containment layer may send as well as everything the routes did.
    """
    return SecurityHeadersMiddleware(
        ContainedErrorsMiddleware(inner), HOSTED_HEADERS, per_response=response_headers
    )


# --- The factory (R47, R48) --------------------------------------------------

#: The hosted app's self-description. Not served (the schema routes are disabled).
HOSTED_DESCRIPTION: Final = "Public draftsmith demo: built-in sample model, no login."


def create_hosted_app(
    store: SessionStore,
    *,
    pricing_source: PricingSnapshot | None = None,
    static_dir: Path | None = None,
) -> FastAPI:
    """Build a hosted app over ``store`` (R47).

    Args:
        store: any :class:`~draftsmith.web.store.SessionStore`. A versioned
            one (the DynamoDB store) gets the conditional-write path; an
            in-memory one gets v1's — the routes ask the store, not the mode.
        pricing_source: the pricing snapshot; defaults to the bundled one.
        static_dir: overrides the static page's directory.

    Returns:
        A ``FastAPI`` app whose engine client is exactly a
        :class:`~draftsmith.web.provider.DemoLLMClient`, whatever the process
        environment contains (R48). It adds no route to v1's API surface.

    Raises:
        HostedPageError: ``index.html`` does not carry the localhost posture
            element exactly once (R50).
        OSError: ``index.html`` cannot be read.
    """
    assets = static_dir if static_dir is not None else STATIC_DIR
    page = hosted_page((assets / "index.html").read_bytes())
    app = assemble_app(
        DemoLLMClient(),
        store,
        pricing_source=pricing_source,
        static_dir=assets,
        page=page,
        outermost=hosted_outermost,
        description=HOSTED_DESCRIPTION,
    )
    _refuse_static_html(app, assets)
    _refuse_redirects(app)
    return app


def _refuse_redirects(app: FastAPI) -> None:
    """Answer every trailing-slash miss 404 instead of redirecting (R52 (b)).

    The router's slash redirect is the only redirect the app can produce: no
    route returns one, and the static mount (not in HTML mode) never does. It
    is also what answers ``/static``: the mount matches only ``/static/…``, so
    the bare path is a router miss whose slash-added spelling would match.
    With the redirect off, every such miss falls through to the router's
    ordinary 404, raised as ``HTTPException`` and answered ``not_found``.
    """
    app.router.redirect_slashes = False


def _refuse_static_html(app: FastAPI, assets: Path) -> None:
    """Swap the static mount's handler for one that serves no HTML (R52 (a)).

    The mount keeps its path and name, so the route table is the localhost
    app's (R51: hosted mode adds no route). Fails closed: if the assembly ever
    stops producing exactly one mount by that name, no hosted app is built.

    Raises:
        RuntimeError: the static mount was not found exactly once.
    """
    routes = app.router.routes
    found = [
        index
        for index, route in enumerate(routes)
        if isinstance(route, Mount) and route.name == STATIC_MOUNT_NAME
    ]
    if len(found) != 1:
        raise RuntimeError("the hosted app could not find its static mount")
    mount = routes[found[0]]
    assert isinstance(mount, Mount)
    routes[found[0]] = Mount(
        mount.path, app=NoHtmlStaticFiles(directory=assets), name=STATIC_MOUNT_NAME
    )
