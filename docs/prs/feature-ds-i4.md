# PR: draftsmith increment 4 — the web app (R32–R39)

Branch: `feature/ds-i4` → `main` (built on `feature/ds-i3` with the reviewer's
BUG-6/BUG-7 fixes and the S18 ruling)
Spec: `docs/specs/draftsmith-v1.md` (APPROVED, with the 2026-08-28 amendment)

## Summary

Adds the localhost web layer: the session store, the app factory, the JSON API
with its error mapping and HTTP-level commit discipline, the three deliverable
downloads, the single-page vanilla-JS chat UI, and the security headers. The
whole surface is dependency-injected — `create_app(llm_client, store)` — so the
entire API is exercisable offline with `FixtureLLMClient` and no credentials
(R45). Nothing here reads an environment variable, detects a credential or
selects a provider: that wiring is R43 and lands with the adapters in
increment 5.

New modules: `draftsmith/web/{__init__,store,api,app}.py` and
`draftsmith/web/static/{index.html,styles.css,app.js}`. No existing module
changed; `web` imports everything and nothing imports `web` (R44), which the
existing boundary test already enforces over the new files.

## Requirements coverage

| Req | Where | Notes |
| --- | --- | --- |
| R32 | `web/app.py::create_app`, `serve` | `create_app(llm_client: LLMClient, store: SessionStore) -> FastAPI` exactly as pinned, plus keyword-only `pricing_source` / `stage_provider` / `max_body_bytes` / `static_dir` that all default to production values (A-j1). The engine, stage provider and snapshot are built inside; core and deliverables import nothing from `web`. `serve()` binds `127.0.0.1` by default and **refuses** any non-loopback host (A-j16); the module docstring carries the localhost-only posture and the invocation. |
| R33 | `web/store.py` | `SessionStore` protocol with exactly `get`/`put`/`delete`/`purge_expired`; `InMemorySessionStore(ttl_seconds=3600, max_sessions=100, clock=time.monotonic)`. `get` purges expired entries and returns `None` for expired *and* unknown ids alike. `put` purges, then refuses a **new** id when the store is at capacity (`SessionLimitError` → 429); updating a live session never trips the cap. Ids are server-side UUID4 (`new_session_id()`). |
| R34 | `web/api.py::create_router` | Exactly the pinned surface: `POST /api/sessions` (201, runs the opening turn), `GET /api/sessions/{id}`, `POST …/messages`, `POST …/select`, `POST …/deliverables`, `GET …/deliverables/{name}`, and `GET /` for the chat page. Interview completion chains CANDIDATES inside the same request; select chains SELECTION + DESIGN to COMPLETE. Downloads carry the right content type and `Content-Disposition: attachment` with the constant filename; any other `name` is 404; before generation, 409 `not_generated`. Generation is idempotent (cached bundle; determinism makes it moot either way — A10, A-j3). |
| R35 | `web/api.py::SessionView`, `build_session_view` | `session_id`, `stage`, `transcript` (role + text), and stage-appropriate slots: `question` in INTERVIEW, `candidates` in SELECTION, `selection` + `design` (title/overview/region/components) + `deliverables` names in COMPLETE, plus `deliverables_ready`. Built from session models only — no prompt text, no raw tool-call payloads, no tracebacks. |
| R36 | `web/api.py` + `web/app.py` handlers | One body shape everywhere: `{"error": {"code", "message", "retryable"}}`. 404 `unknown_session`; 409 `wrong_stage` / `unknown_candidate` / `not_generated` (all `retryable: false`); 429 `session_limit`; 413 over 32 KB; 422 for a schema-invalid body or a message over 4000 chars; 502 `stage_error` naming the stage with `retryable` copied from the `StageError`. Every message is flattened through the R2 `single_line` table and capped at 400 chars, and the 422 message is built from field locations and pydantic messages only — submitted values are never echoed. |
| R37 | `web/api.py` route bodies | Each engine-invoking route fetches the stored session, hands the engine `stored.model_copy(deep=True)`, and calls `store.put` **only** after the whole chain returns. A `StageError` therefore leaves the stored session byte-identical, mid-chain failures included (interview turn + CANDIDATES rolls back as one), and the identical request replays. `POST /api/sessions` reserves its store slot first and deletes it on any failure, so a failed create stores nothing (A-j4). |
| R38 | `web/static/` | One page, vanilla JS, no build step, no framework, no external or inline resources. Every dynamic string reaches the DOM through `textContent` (or `document.createTextNode`); no Markdown is rendered client-side — the deliverable preview shows plain source in a `<pre>`. Spinner + disabled controls while a stage call is in flight; a `retryable` 502 renders a "Retry that request" button that re-sends the identical request; candidate cards with a choose button; download links for all three artifacts. |
| R39 | `web/app.py::SecurityHeadersMiddleware`, `_DraftsmithApp` | `Content-Security-Policy: default-src 'self'; frame-ancestors 'none'; form-action 'self'` and `X-Content-Type-Options: nosniff` on **every** response — JSON, HTML, static assets, downloads, 4xx, 5xx. The middleware is plain ASGI and wraps the *entire* application stack (including the server's last-resort 500), which `add_middleware` alone cannot do (A-j11). |

R44/R45/R46 continue to hold: the boundary test's `web` row already allows
every subpackage and forbids anything importing `web`; the app opens no socket
of its own and reads no environment; and two app instances driven by the same
fixture script produce byte-identical deliverables (checked below).

## Assumptions (flagged)

- **A-j1 (`create_app` extras)**: R32 pins the two-positional signature, which
  is kept verbatim. Everything else is keyword-only with a production default
  (`pricing_source`, `stage_provider`, `max_body_bytes`, `static_dir`) so tests
  can inject without a second factory.
- **A-j2 (no entry-point module yet)** — *for the PM*: R32 names "module
  `__main__` / documented uvicorn factory". `serve()` implements the
  loopback-only binding and the docstring documents the invocation, but no
  `__main__` ships here: a factory with no arguments would have to *choose a
  provider*, which is R43's `DRAFTSMITH_PROVIDER` wiring in T13. Building it
  now would mean writing it twice. Seam left for increment 5.
- **A-j3 (the bundle cache lives beside the session, not on it)** — *for the
  PM*: R34 says the artifacts are cached "on the session". Putting ~5 KB of
  bytes on the pydantic `Session` would change a core model, bloat every deep
  copy R37 makes per request, and pull deliverable bytes into the very state
  comparison R37/AC2 asserts on. So `DeliverableCache` in `web/api.py` keys
  bundles by session id and prunes entries whose session is gone. A10 already
  says caching is an optimization, not a semantic, and R46 determinism makes
  the two indistinguishable from outside. Worth one word in R34.
- **A-j4 (the store slot is reserved before the opening LLM call)**: `POST
  /api/sessions` stores an empty session under the new id first, so a store at
  capacity answers 429 without spending a provider call (AC11 needs no script
  entry for it), then replaces it with the result and deletes it on any
  failure — R34's "on `StageError` nothing is stored" holds. The cost is a
  short window in which that id (server-generated, not yet returned to anyone)
  names an empty INTERVIEW session.
- **A-j5 (TTL refreshes on `put`)**: R33 does not say whether the TTL slides.
  Each `put` sets a fresh deadline, so an active conversation stays alive and
  an abandoned one dies an hour after its last turn; `get` does not refresh, so
  polling cannot keep a dead session alive.
- **A-j6 (the store owns its copies)**: `put` stores a deep copy, so a caller
  that keeps mutating the object it handed in cannot reach stored state; `get`
  returns the stored object and callers copy before mutating (which the API
  does explicitly for R37). `__bool__` is defined alongside `__len__` so an
  *empty* store is not falsy — otherwise the ordinary
  `store or InMemorySessionStore()` idiom would silently discard it.
- **A-j7 (`extra="forbid"` on request bodies)**: R36's "schema-invalid body →
  422" read strictly, so an unexpected field is a 422 rather than silently
  ignored.
- **A-j8 (codes R36 does not name)**: 413 `body_too_large`, 422
  `invalid_request`, 404 `unknown_deliverable` for a bad deliverable name, 404
  `not_found` / 405 `method_not_allowed` for framework-level errors, 500
  `deliverable_error` (R28 fail-closed) and 500 `internal_error` (crash path).
  All use the R36 body shape, so a client parses one format.
- **A-j9 (429 is retryable)**: R36 pins `retryable` for 409 (false) and 502
  (copied from the error) but not for 429. A slot frees when a session expires,
  so `session_limit` carries `retryable: true`.
- **A-j10 (`MissingDesignError` → 409 `wrong_stage`)**: exactly what A-h7 asked
  the web layer to do. Unreachable through the routes, which require COMPLETE,
  but mapped so a future caller cannot 500 on it.
- **A-j11 (headers outside the whole stack)**: `add_middleware` can only
  install *inside* Starlette's server-error handler, which would leave the
  last-resort 500 without a CSP. `_DraftsmithApp.build_middleware_stack`
  overrides the documented builder to wrap the finished stack, so R39's "every
  response" has no exception. Unhandled exceptions still re-raise after the
  response, so a genuine bug is still loud in the logs and in `TestClient`.
- **A-j12 (413 for a body with no `Content-Length`)**: the framework wraps any
  exception raised while reading the request body into a generic 400, so the
  `HTTPException` handler inspects `__cause__` and restores the 413 that
  `BodyLimitMiddleware` intended. Bodies that declare their size are refused by
  the header pre-check before a byte is read.
- **A-j13 (`question` is derived, not stored)**: the engine already appends the
  question to the transcript, so the view reads the last assistant turn rather
  than duplicating state.
- **A-j14 (stage-appropriate means exactly that)**: `candidates` appears only
  in SELECTION and `selection`/`design`/`deliverables` only in COMPLETE, per
  R35's wording. The page keeps whatever it needs from the previous view.
- **A-j15 (deliverable preview)**: the page offers a plain-source preview of
  the two Markdown files, inserted with `textContent`. No client-side Markdown
  rendering, by R38 and by the prompt-injection containment argument.
- **A-j16 (`serve` refuses non-loopback)**: R32's "binds `127.0.0.1` only" is
  enforced in code rather than only documented — v1 has no auth, and an
  unreachable socket is the single control that makes that acceptable.

## What the tester needs

**App factory** — `draftsmith.web.app`:

```python
create_app(
    llm_client: LLMClient,
    store: SessionStore,
    *,
    pricing_source: PricingSnapshot | None = None,   # defaults to SnapshotPricingSource()
    stage_provider: StageProvider | None = None,     # defaults to DefaultStageProvider(vocab)
    max_body_bytes: int = MAX_BODY_BYTES,            # 32 * 1024
    static_dir: Path | None = None,
) -> FastAPI
```

Also exported: `CONTENT_SECURITY_POLICY` (the R39 string, byte for byte),
`SECURITY_HEADERS`, `STATIC_DIR`, `SecurityHeadersMiddleware`,
`BodyLimitMiddleware`, `BodyTooLargeError`, `PricingSnapshot`, `serve`,
`DEFAULT_HOST`, `DEFAULT_PORT`, and the handlers
(`handle_stage_error`, `handle_validation_error`, `handle_http_exception`, …).
`app.state.context` is the live `ApiContext` (engine, store, pricing source,
`deliverables` cache) for white-box assertions.

**Store** — `draftsmith.web.store`: `SessionStore` (Protocol),
`InMemorySessionStore(ttl_seconds=3600.0, max_sessions=100, clock=time.monotonic)`
with `.ttl_seconds`, `.max_sessions`, `len(store)`, `SessionLimitError`,
`new_session_id()`, `DEFAULT_TTL_SECONDS`, `DEFAULT_MAX_SESSIONS`. Inject
`clock` to drive expiry without sleeping; `ttl_seconds=0` expires immediately
(AC11).

**API** — `draftsmith.web.api`: `MAX_BODY_BYTES`, `MAX_MESSAGE_CHARS` (4000),
`MAX_ERROR_MESSAGE_CHARS`, `DELIVERABLE_MEDIA_TYPES`, `ErrorBody`/`ErrorDetail`,
`ApiError`, `error_response`, `sanitize_message`, `MessageRequest`,
`SelectRequest`, the view models (`SessionView`, `TranscriptEntry`,
`CandidateView`, `SelectionView`, `ComponentView`, `DesignSummaryView`),
`build_session_view`, `DeliverableCache`, `ApiContext`, `create_router`.

**Routes** (all under the pinned R34 set):

| Method | Path | Success | Failures |
| --- | --- | --- | --- |
| POST | `/api/sessions` | 201 view | 429 `session_limit`, 502 `stage_error` |
| GET | `/api/sessions/{id}` | 200 view | 404 `unknown_session` |
| POST | `/api/sessions/{id}/messages` | 200 view | 404, 409 `wrong_stage`, 413, 422, 502 |
| POST | `/api/sessions/{id}/select` | 200 view | 404, 409 `wrong_stage` / `unknown_candidate`, 413, 422, 502 |
| POST | `/api/sessions/{id}/deliverables` | 200 view | 404, 409 `wrong_stage` |
| GET | `/api/sessions/{id}/deliverables/{name}` | 200 bytes | 404 `unknown_session` / `unknown_deliverable`, 409 `not_generated` |
| GET | `/` | 200 HTML | — |
| GET | `/static/{file}` | 200 asset | 404 |

Notes for assertions: an unknown candidate id makes **no** LLM call (AC10) and
is not echoed in the message; `POST /api/sessions` at the cap makes no LLM call
either (A-j4); the 502 message is `"<STAGE> stage failed: <sanitized detail>"`,
always one line. `FileResponse`/`StaticFiles` responses carry the R39 headers
like everything else, so AC15's "GET / returns the CSP verbatim" can compare
against `CONTENT_SECURITY_POLICY`.

**Static analysis (AC15)**: `draftsmith/web/static/` holds exactly
`index.html`, `styles.css`, `app.js`; none contains `innerHTML`, `outerHTML`,
`insertAdjacentHTML` or `document.write` (in code *or* comments — the comments
are worded to keep the grep honest), and the only `src`/`href` attributes are
`static/styles.css` and `static/app.js`.

## Seams left for increment 5

- Provider selection (`DRAFTSMITH_PROVIDER` / `DRAFTSMITH_MODEL`, fail-fast
  credential checks) and the `__main__` entry point it needs — R43, T13
  (A-j2). `create_app` already takes the client, so wiring is a one-function
  change with no route or store impact.
- README quickstart, the localhost-only posture section and the Bedrock IAM
  policy doc — T14. `web/app.py`'s and `web/__init__.py`'s docstrings carry the
  posture text those docs should quote.

## How to run

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pip install python-hcl2          # dev-only, as in increment 3 (A-h9)
.venv/bin/ruff check .                     # clean
.venv/bin/python -m mypy                   # clean (strict, 30 files)
.venv/bin/python -m pytest                 # 1628 passed, 3 skipped
```

Serve it by hand:

```python
from draftsmith.llm.fixture import FixtureLLMClient
from draftsmith.web.app import create_app, serve
from draftsmith.web.store import InMemorySessionStore

serve(create_app(FixtureLLMClient(script), InMemorySessionStore()))  # 127.0.0.1:8000
```

## Verified by hand

A 75-check smoke script over `TestClient` plus a real `uvicorn` run on
`127.0.0.1:8111` driven with `curl`:

- **Full flow (AC5)**: create → three interview answers → auto-chained
  SELECTION with a 3-option candidate set → select → COMPLETE with the design
  summary → generate → download all three. The zip unpacks to
  `terraform/{versions,variables,main}.tf`, every design component appears in
  `cost-estimate.md`, and each download carries its content type and
  `Content-Disposition: attachment; filename="<fixed name>"`.
- **Determinism (AC6)**: the three artifacts are byte-identical across a
  regenerating `POST` and across two independent app + store instances.
- **Every error path**: 404 `unknown_session` (GET and POST), 409
  `wrong_stage`, 409 `unknown_candidate` **with the fixture recording no LLM
  call and the id not echoed**, 409 `not_generated`, 404 for `evil.txt`, 404
  for an unknown path in the R36 shape, 413 for a 40 KB declared body *and* for
  an oversized chunked body, 422 for a 4001-char message / an unexpected field
  / non-JSON (with no payload echo), 429 `session_limit` with no LLM call and
  the live session untouched, and 404 after `ttl_seconds=0` expiry.
- **R37**: an injected `LLMTransportError` gives 502 `stage_error`
  `retryable: true` naming the stage on one line, the stored session is
  byte-identical before and after (`model_dump_json` compared), and re-sending
  the identical request against a valid script continuation succeeds. The
  mid-chain case is covered too: a completing interview turn followed by a
  failing CANDIDATES call rolls the interview completion back as well, leaving
  the session in INTERVIEW. A failed create stores nothing (`len(store) == 0`).
- **R39**: the CSP and `nosniff` verified on `GET /`, `/static/app.js`, every
  JSON 2xx, all three downloads, and the 404/409/413/422/429/502 bodies — over
  `TestClient` and over real uvicorn.
- **R38/AC15**: no unsafe DOM sink appears anywhere under `web/static/`; the
  page's only references are the two relative asset paths; no inline `<script>`
  or `<style>` block (which `default-src 'self'` would block anyway).

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01B5czSz3uY2q2uiiJiCC3iT
