# PR: draftsmith increment 6 — hosted mode, the DynamoDB store, the Lambda entry point (R47–R69, T15–T20)

Branch: `feature/ds-i6` → `main`
Spec: `docs/specs/draftsmith-hosted-demo.md` (increment 6 only; R47–R69 frozen
as written), extending `docs/specs/draftsmith-v1.md`

## Summary

The application half of the hosted demo. After this PR draftsmith has a second,
explicitly separate way to run — a public, unauthenticated app that only ever
uses the built-in demo model and keeps its sessions in one DynamoDB table — and
the first way, `python -m draftsmith.web` on loopback, is unchanged. Nothing is
packaged, no Terraform is written and nothing is deployed: that is increments 7
and 8.

New modules: `draftsmith/web/hosted.py`, `draftsmith/web/dynamo.py`,
`hosting/lambda_handler.py`. Changed: `draftsmith/web/store.py` (additions
only), `draftsmith/web/api.py`, `draftsmith/web/app.py`,
`draftsmith/web/static/app.js`, `pyproject.toml`, `.github/workflows/ci.yml`.
`web/provider.py`, `web/__main__.py`, `index.html`, `styles.css`, the fonts and
everything in `core`, `stages`, `pricing`, `deliverables`, `llm` and `adapters`
are untouched. No file under `tests/`, `tests_browser/` or `tests_dynamodb/`
was created or edited.

Three decisions shape the code:

- **The store decides the commit strategy.** The routes ask
  `isinstance(store, VersionedSessionStore)` on every request. A versioned
  store gets one `load`, a conditional `replace`, a stored "generated" marker
  and a re-render on every download, and the process keeps nothing about the
  session afterwards. Any other store gets v1's path, line for line: the
  per-session lock, `put`, the bundle cache.
- **Hosted mode is a factory, not a flag.** `create_hosted_app` constructs
  `DemoLLMClient` itself and has no parameter through which another client
  could arrive. `create_app` keeps its pinned signature; both factories build
  through one new function, `assemble_app`, so the routes, handlers, body cap
  and static mount are wired in exactly one place.
- **Pure core, impure shell.** `hosted_settings` is a function of a mapping,
  `DynamoSessionStore` builds every request with pure functions and is handed
  its client. The only module that reads the real environment, builds a real
  AWS client or adapts Lambda events is `hosting/lambda_handler.py`.

**After the tester's increment-6 review** the PM ruled on BUG-12, S36 and S39
(spec, third amendment), and three fixes followed: no HTML file is served under
`/static/` in hosted mode (R52 (a)); over a versioned store a path id not in
the form `new_session_id()` produces is 404 before any store call (R55 (f));
and hosted mode issues no redirect (R52 (b)). Each changes what some of the
tester's increment-6 tests observe; those tests are listed under "Tests that
observe the old behaviour" and were not edited.

**Status at the branch head (`136428d`; added in review).** Parts of this
description were written before the tester's follow-up and describe the branch
as it was then. Since: the tester updated the six tests listed under "Tests
that observe the old behaviour" (test report, "The third amendment"), so
nothing fails; `tests_dynamodb/` exists and the `dynamodb` CI job ran it green
against DynamoDB Local 3.3.0 (A-m17's "exits 4 until that tree exists" no
longer holds); and the offline suite is **4,078 passed, 6 skipped,
4 deselected, 0 failed** on Python 3.11, 3.12 and 3.13, with 74 browser tests
passing. Review: `docs/reviews/feature-ds-i6.md`.

## Requirements coverage

| Req | Where | Notes |
| --- | --- | --- |
| R47 | `web/hosted.py::create_hosted_app` | `create_hosted_app(store, *, pricing_source=None, static_dir=None) -> FastAPI`. No `llm_client`, no `stage_provider`. Accepts any `SessionStore`. Nothing in `__main__.py` or `provider.py` calls it. |
| R48 | `web/hosted.py::create_hosted_app` | Constructs `DemoLLMClient()` and passes it to the shared assembly. The module imports nothing from `draftsmith.adapters` and does not mention `build_llm_client`, `create_app_from_env` or `resolve_provider`, in code or in prose. |
| R49 | `web/hosted.py::hosted_settings`, `HostedSettings`, `HostedConfigError` | Pure; takes the mapping; reads exactly four keys. Uses `PROVIDER_ENV`, `MODEL_ENV` and `FIXTURE_PROVIDER` from `web/provider.py`, so the literal provider variable name does not appear. Every violation is listed, by variable name only (A-m3). |
| R50 | `web/hosted.py::hosted_page`, `LOCALHOST_POSTURE_ELEMENT`, `HOSTED_POSTURE_ELEMENT`; `web/app.py::assemble_app(page=…)`; `web/hosted.py::NoHtmlStaticFiles` | Substitution on bytes, computed once in `create_hosted_app`; `HostedPageError` unless the localhost element occurs exactly once (A-m5). No file added to `web/static/`. "Impossible to serve" at every URL: `/static/index.html` is a 404 in hosted mode (R52 (a), BUG-12). |
| R51 | `web/hosted.py::HOSTED_HEADERS`, `cache_control`, `response_headers`, `hosted_outermost`; `web/app.py::SecurityHeadersMiddleware(per_response=…)` | Stamped by the same outermost middleware as R39's, by the same replace-not-append rule. `public, max-age=300, s-maxage=86400` only for a path under `/static/` answered 200, 206 or 304; `no-store` for everything else. No route added. |
| R52 | Starlette's routing and `StaticFiles` path containment (both modes); hosted only: `web/hosted.py::NoHtmlStaticFiles`, `is_html_file`, `_refuse_static_html`, `_refuse_redirects` | A path beginning `/static/` can only reach the static mount, which answers file bytes or 404. Verified with raw, un-normalised ASGI scopes and with Function URL events in both modes. (a) The hosted static mount refuses any resolved file whose name ends `.html`/`.htm`, case-insensitive, with the mount's own 404 (A-m20). (b) The hosted router's `redirect_slashes` is off, so every trailing-slash miss, `/static` included, is a 404 `not_found` with no `Location` (A-m21). Localhost mode is unchanged in both respects. |
| R53 | `web/api.py::handle_session_conflict`, `handle_store_unavailable`, `SESSION_CONFLICT_MESSAGE`, `STORE_UNAVAILABLE_MESSAGE`; registered in `web/app.py::assemble_app` | 409 `session_conflict` and 503 `store_unavailable`, both `retryable: true`, R36 body shape, the two pinned messages. The 503 handler does not read the exception's own message. |
| R54 | `web/store.py::SessionConflictError`, `StoreUnavailableError`, `SessionRecord`, `VersionedSessionStore` | Additions only. `InMemorySessionStore` is not an instance of the protocol. |
| R55 | `web/api.py::ApiContext.versioned`, `ApiContext.commit`, `_require_record`, and the two-branch bodies of the six routes; `web/store.py::is_session_id`, `SESSION_ID_PATTERN` | (a) one `load` per request, none for an id that fails (f); (b) deep copy, then `replace(updated, expected_version=record.version)`; (c) a raising engine step writes nothing; (d) create is reserve-then-commit with `put`; (e) the versioned branch never touches `_locks` or the `DeliverableCache`; (f) `_require_record` checks `is_session_id` before `load`, and every versioned branch of the five `{session_id}` routes calls it first (A-m22). |
| R56 | `web/dynamo.py::DynamoClient`, `DynamoSessionStore`, `build_*_request`, `decode_item`, `failure_code` | No SDK import, no I/O of its own. |
| R57 | `web/dynamo.py::build_put_request`, `build_mark_request`, `PARTITION_KEY`, `TTL_ATTRIBUTE` | Exactly the five attributes. |
| R58 | `web/dynamo.py::WRITE_UPDATE_EXPRESSION`, `REPLACE_CONDITION_EXPRESSION`, `MARK_UPDATE_EXPRESSION`, `MARK_CONDITION_EXPRESSION` and the five builders | Names always through `ExpressionAttributeNames`, values always through `ExpressionAttributeValues`; every placeholder defined is used. Only `get_item`, `update_item`, `delete_item`. |
| R59 | `web/dynamo.py::DynamoSessionStore.load`, `is_expired`, `purge_expired`, `is_possible_key` | `None` for absent, expired (`expires_at <= clock`) or undecodable. `purge_expired()` returns 0 and makes no call. Never raises `SessionLimitError`. An id that is empty, over 2048 bytes or not encodable as UTF-8 is absent with no call (`is_possible_key` encodes strictly). |
| R60 | `web/dynamo.py::_invoke`, `failure_code`, `is_condition_failure`, `STORE_UNAVAILABLE_MESSAGE`, `INVALID_ITEM_LOG` | The code is read from `exc.response["Error"]["Code"]` and only selects an outcome. The client's exception is dropped before ours is raised (`__cause__` and `__context__` are both `None`). |
| R61 | `.github/workflows/ci.yml`, job `dynamodb` (coder's share) | The double, the contract suite, `tests_dynamodb/` and the guard are the tester's. ~~The job fails until that tree exists~~ — the tree exists and the job is green at the head (A-m17). |
| R62 | `web/api.py::post_deliverables`, `download_deliverable`, `get_session` (versioned branches) | Render once, mark, view with `deliverables_ready: true`; downloads re-render from the stored session; v1's answer order kept. Non-versioned branches are v1's code. |
| R63 | `hosting/lambda_handler.py::create_handler`, `handler`, `build_dynamo_client`, `configure_logging` | Signature as pinned. `boto3`/`botocore` imported inside `build_dynamo_client` only. No `uvicorn`, no `serve()`, no socket. |
| R64 | `hosting/lambda_handler.py::create_handler` (Mangum over the hosted app) | No translation code of ours: fidelity is Mangum's, checked by hand for the listed cases. |
| R65 | `web/hosted.py::ContainedErrorsMiddleware`, `safe_exception_name`, `frame_locations`, `UNHANDLED_LOG`; `web/dynamo.py::STORE_FAILURE_LOG`, `INVALID_ITEM_LOG`; `hosting/lambda_handler.py::configure_logging` | Three fixed log lines exist in total (A-m7). An escaped exception is answered with the bare 500, logged once, and not re-raised. |
| R66 | `web/static/app.js::withPayloadDigest`, `hex`, `request` | The only change under `web/static/`. |
| R67 | — | Tester's (`tests_browser/`). The existing 51 pass unedited. |
| R68 | by construction, plus the unedited suite | (a)–(e) verified by hand and by the v1 suite; (f) `create_app` gained **no** parameter (A-m1). The bookkeeping count is A-m2. |
| R69 | `pyproject.toml`; import structure of the three new modules | `hosted` extra; `mangum` in `dev`; `boto3` not in `dev`; base dependencies and `testpaths` unchanged; mypy `files` gains `hosting/lambda_handler.py`. The AST tests themselves are the tester's. |

## Assumptions (flagged)

- **A-m1 (`create_app` gains no parameter; `assemble_app` is new)** — *for the
  PM*: R68(f) permits new keyword-only parameters on `create_app`, but the
  existing `test_r32_every_other_parameter_is_keyword_only_with_a_default`
  asserts the set of extras **equals** the four v1 names, so any addition would
  need a test edit. `create_app` is therefore a thin wrapper with its v1
  signature, and the construction both factories share is the new public
  function `web/app.py::assemble_app`, which adds three keyword-only
  mechanisms, each defaulting to v1 behaviour: `page` (the body `GET /` answers
  with), `outermost` (the layer wrapped around the whole stack) and
  `description`. None of them is a mode switch; hosted mode is still obtained
  only through `create_hosted_app`.
- **A-m2 (the one failing test is the test-count bookkeeping)** — *for the
  tester*: `tests/test_boundaries_and_posture.py` parametrizes one R44 test
  over every module under `draftsmith/`, so the two new modules add two
  collected cases. The repository now collects 2535 tests; `docs/CASE-STUDY.md`
  says 2533, and
  `test_t14_the_stated_test_count_matches_the_repository` fails on that. R68
  names this value as expected to change and as the tester's last step, so it
  was left alone. It was then the only failure. *The tester has since updated
  the count; this test passes.*
- **A-m3 (`hosted_settings` details)**: all violations are reported in one
  line rather than the first one found. The provider value is stripped and
  compared case-sensitively (`Fixture` is refused). "Non-empty" for the model
  and key variables is taken literally: a whitespace-only value is refused.
  The table name is matched with `fullmatch`, which is stricter than a literal
  `^…$` in Python — `$` would accept a trailing newline, and a table name with
  a newline in it should not start a deployment.
- **A-m4 (AC16's example value `m`)** — *for the tester*: AC16 asks that the
  message contain "neither `bedrock` nor `m`". The messages name the variables
  in upper case and their fixed text currently happens to contain no lowercase
  `m`, so a literal substring assertion passes today, but nothing guarantees
  that wording. A distinctive sentinel as the model value tests the real
  property (no value is ever interpolated).
- **A-m5 (what the banner check raises)**: `HostedPageError`, a `ValueError`
  subclass, with fixed text and a count. It is also raised when the result
  would carry the hosted element twice (an `index.html` that already contains
  it). A missing `index.html` raises `OSError` from the read. All three happen
  in `create_hosted_app`, before an app exists.
- **A-m6 (which path R51 means)**: the ASGI `scope["path"]`, which servers and
  the Lambda adapter deliver percent-decoded. A decoded path under `/static/`
  can only reach the static mount, so `public` can never be attached to
  anything but static bytes; a request whose *raw* path is not literally under
  `/static/` is not matched by the edge's `/static/*` behaviour and is not
  cached there whatever the header says.
- **A-m7 (what is logged, and where the level is set)**: the application has
  exactly three log statements. `draftsmith.web.hosted` logs one ERROR for an
  escaped exception: fixed text, the status, a guarded class name and up to
  six `file:line in function` locations read from code objects.
  `draftsmith.web.dynamo` logs one fixed WARNING when a client call fails and
  one fixed WARNING when a stored item does not decode; neither has any
  variable part. R65 allows a class name "at most"; the store lines do not use
  one. The class-name guard is a second copy of the adapters' pattern (suffix
  required, no run of eight upper-case-or-digit characters): web modules may
  not import `draftsmith.adapters`, and a looser guard is what v1's BUG-9 was.
  The level is fixed in the entry module (`configure_logging`), not in the
  factory: setting logger levels is a process-wide side effect, and a factory
  that did it would change the localhost app built in the same process.
  Mangum's `mangum.http` logger emits an INFO line per request containing the
  path, and therefore the session id; `configure_logging` holds `mangum` and
  `draftsmith` at WARNING.
- **A-m8 (R65 residuals, stated rather than hidden)**: (1) if an exception
  escapes *after* a response has started but before its body is complete, the
  containment layer logs its one line and swallows it, and the adapter then
  fails on its own unfinished cycle with a fixed-text `AttributeError` that the
  runtime logs. Completing the response ourselves would hand the edge a
  truncated body marked cacheable, which is worse. No route streams, so this
  needs a file to vanish mid-read. (2) An exception raised by Mangum itself
  outside the app (a malformed event) is not contained; no visitor-controlled
  path to one was found.
- **A-m9 (create over a failing store)**: `POST /api/sessions` keeps v1's
  shape exactly, including the cleanup `delete` in the failure path. If that
  delete also fails, the response is the store's 503 rather than the original
  error, and the empty reservation stays until its TTL. A new session is at
  version 2 after creation (reservation, then the opening turn).
- **A-m10 (the marker on a vanished session)**: if
  `mark_deliverables_generated` returns `False` — the session went away between
  the read and the write — `POST …/deliverables` answers 404 `unknown_session`.
- **A-m11 (`DynamoClient` lists its parameters)**: the protocol's three
  methods are keyword-only with exactly the arguments the store sends, rather
  than `**kwargs`. `ConditionExpression` is omitted, not sent as `None`, when
  there is no condition.
- **A-m12 (what "does not validate" covers)**: besides a payload that is not a
  `Session`, an item is treated as invalid — one fixed log line, `None`, 404 —
  when an attribute is missing or has the wrong DynamoDB type, when `version`
  or `expires_at` is not a string of ASCII digits, when `version` is below 1,
  or when the payload's `session_id` differs from the key it was stored under.
  Unknown extra attributes are ignored.
- **A-m13 (`expires_at` rounding)**: `int(clock()) + ttl_seconds`, i.e. the
  clock is floored to whole seconds before the TTL is added.
- **A-m14 (ids that cannot be keys are absent)** — *security-relevant, for the
  PM*: a session id comes from a URL and can be any string. DynamoDB rejects a
  partition key that is empty or over 2048 bytes; through R60 that rejection
  would be a 503 `store_unavailable` with `retryable: true`, and a log line,
  for a request that can never succeed and that any visitor can send. `load`,
  `delete` and `mark_deliverables_generated` treat such an id as absent and
  make no call. The spec is silent on this; the alternative reading (let R60
  classify it) is one line to restore. *Accepted by the owner; since the third
  amendment `is_possible_key` also refuses a string with no UTF-8 encoding, and
  over the API R55 (f) (A-m22) refuses these ids before the store is reached,
  so this is now the second barrier, for direct callers.*
- **A-m15 (R66 details)**: the JSON text is encoded once with `TextEncoder`
  and that same `Uint8Array` is both hashed and passed to `fetch`, so "the same
  bytes" is literal. A POST without a body sends no body and the digest of zero
  bytes. There is no fallback when Web Crypto is missing: the page shows
  `no_web_crypto` in its error box and sends nothing, because R66 says *every*
  POST and an unsigned POST would be refused at the edge with an opaque 403.
  Loopback and HTTPS are both secure contexts, so neither mode is affected.
- **A-m16 (the default client)**: `Config(connect_timeout=2, read_timeout=3,
  retries={"total_max_attempts": 2, "mode": "standard"})`.
  `total_max_attempts` counts the first attempt, so this is "at most 2
  attempts"; `max_attempts` would have meant two *retries*. Checked against
  botocore 1.45.3 in a throwaway virtualenv. Region and credentials come from
  the standard chain.
- **A-m17 (the `dynamodb` job)** — *for the tester and the PM*: the job runs
  `python -m pytest tests_dynamodb` and **exits 4 until that tree exists**. The
  image is pinned as `amazon/dynamodb-local:3.3.0`, a tag the coordinator
  confirmed on Docker Hub's tag list; Docker Hub is not reachable from the
  build sandbox, so the job has not been run against it here, and a wrong tag
  fails the job at container start rather than passing. The service has no
  health check (the image is not known to ship a probe tool); the tree's own
  start-up should wait for the endpoint. The dummy access key id is letters
  only (`notarealkey`) because recent DynamoDB Local versions are documented
  as rejecting other characters there; that too is from memory.
- **A-m18 (module-scope import of Mangum)**: R63 requires the SDK imports to
  be inside functions; `mangum` is a declared dependency and is imported at the
  top of the entry module. `hosting/` has no `__init__.py`: the module must
  import as `lambda_handler` from the archive root.
- **A-m19 (mypy override)**: `botocore` joins `boto3` in the existing
  missing-import override, so the entry module type-checks without the SDK.
- **A-m20 (how R52 (a) is enforced — BUG-12)**: `create_hosted_app` replaces
  the static mount's handler with `NoHtmlStaticFiles`, a `StaticFiles` whose
  `file_response` raises the mount's own `HTTPException(404)` when the
  resolved file's name ends `.html` or `.htm` (casefolded). `file_response` is
  where Starlette serves a file it has already resolved — dot segments and
  doubled slashes normalised, percent-encoding decoded, symlinks followed to
  their target — for `GET` and `HEAD`, before any conditional handling, so the
  decision is on the file: a symlink `alias.txt → index.html` is refused, and
  a 304 is never answered for an HTML file. The swap happens after
  `assemble_app` returns because that function's signature is pinned (A-m1);
  the new `Mount` keeps the path `/static` and the name `static`, so the route
  table is still the localhost app's, and the factory raises `RuntimeError` if
  it does not find exactly one such mount. The method's trailing arguments are
  passed through as `*args, **kwargs` so `web/hosted.py` need not import `os`
  for their types (the hosted module imports nothing that could read the
  environment, a rule the tester pins).
- **A-m21 (how R52 (b) is enforced — S39)**: `create_hosted_app` sets
  `app.router.redirect_slashes = False`. Every redirect the app produced came
  from that one place: no route returns a redirect and the static mount is not
  in HTML mode. `/static` is a router miss too (the mount matches only
  `/static/…`), so it is covered by the same switch; this was verified rather
  than assumed, for `GET` and `HEAD`, over both stores and through the Lambda
  handler. There is no second guard at the outer layer: turning an
  already-started redirect into a 404 there would mean rewriting a response
  body, and there is no redirect left to catch.
- **A-m22 (how R55 (f) is enforced — S36)**: `web/store.py::is_session_id` is
  `SESSION_ID_PATTERN.fullmatch(value) is not None`, with the PM's pattern;
  explicit character classes, so a full-width digit or any non-ASCII
  character fails. The check is the first line of `web/api.py::_require_record`,
  which is the first call of every versioned branch, so a failing id raises
  the existing 404 `unknown_session` `ApiError` — no store call, no log
  record. A schema-invalid body is still 422 first (the framework validates
  the body before the route runs), and a failing id is answered before
  `unknown_deliverable`. The non-versioned branches do not call
  `_require_record` and are v1's code.

## What the tester needs

**Store protocol** — `draftsmith.web.store`: `SessionConflictError()` (no
arguments), `StoreUnavailableError(message=…)` with `.message`,
`SessionRecord(session, version, deliverables_generated)`,
`VersionedSessionStore`, `is_session_id(value) -> bool`, `SESSION_ID_PATTERN`.

**API** — `draftsmith.web.api`: `ApiContext.versioned` (the store or `None`),
`ApiContext.commit(session_id, step)`, `handle_session_conflict`,
`handle_store_unavailable`, `SESSION_CONFLICT_MESSAGE`,
`STORE_UNAVAILABLE_MESSAGE`. The engine is looked up at call time, so replacing
`context.engine.submit_message` on a built app still works.

**DynamoDB store** — `draftsmith.web.dynamo`:

```python
DynamoSessionStore(client, table_name, *, ttl_seconds=3600, clock=time.time)   # .table_name, .ttl_seconds
build_get_request(table_name, session_id) -> dict
build_put_request(table_name, session, *, expires_at) -> dict
build_replace_request(table_name, session, *, expires_at, expected_version) -> dict
build_mark_request(table_name, session_id) -> dict
build_delete_request(table_name, session_id) -> dict
item_key(session_id) -> dict            expiry_for(now, ttl_seconds) -> int
decode_item(item, session_id) -> StoredItem | None      # .record, .expires_at
is_expired(expires_at, now) -> bool     is_possible_key(session_id) -> bool
failure_code(exc) -> str | None         is_condition_failure(exc) -> bool
```

Constants: `PARTITION_KEY`, `TTL_ATTRIBUTE`, `PAYLOAD_ATTRIBUTE`,
`VERSION_ATTRIBUTE`, `DELIVERABLES_ATTRIBUTE`, `DEFAULT_TTL_SECONDS`,
`MAX_KEY_BYTES`, the four `*_EXPRESSION` strings, `CONDITIONAL_CHECK_FAILED`,
`STORE_UNAVAILABLE_MESSAGE`, `STORE_FAILURE_LOG`, `INVALID_ITEM_LOG`. A double
needs `get_item(*, TableName, Key, ConsistentRead)`, `update_item(*, TableName,
Key, UpdateExpression, ExpressionAttributeNames, ExpressionAttributeValues,
ConditionExpression=<absent>)` and `delete_item(*, TableName, Key)`; a failed
condition is any exception whose `.response["Error"]["Code"]` is
`ConditionalCheckFailedException`.

**Hosted mode** — `draftsmith.web.hosted`: `create_hosted_app`,
`hosted_settings`, `HostedSettings`, `HostedConfigError` (`.message`),
`HostedPageError`, `hosted_page(bytes) -> bytes`, `cache_control(path, status)`,
`response_headers(path, status)`, `HOSTED_HEADERS`, `STATIC_CACHE_CONTROL`,
`NO_STORE`, `CACHEABLE_STATUSES`, `ContainedErrorsMiddleware`,
`safe_exception_name`, `frame_locations`, `UNHANDLED_LOG`,
`FALLBACK_EXCEPTION_NAME`, `TABLE_ENV`, `API_KEY_ENV`, `TABLE_NAME_PATTERN`,
`NoHtmlStaticFiles`, `is_html_file(path) -> bool`, `HTML_SUFFIXES`,
`STATIC_MOUNT_NAME`.

**App** — `draftsmith.web.app`: `assemble_app`, `internal_error_response`,
`SecurityHeadersMiddleware(app, headers=None, *, per_response=None)`.

**Entry module** — `hosting/lambda_handler.py`: `create_handler`, `handler`,
`build_dynamo_client`, `configure_logging`, `QUIET_LOGGERS`,
`CONNECT_TIMEOUT_SECONDS`, `READ_TIMEOUT_SECONDS`, `MAX_ATTEMPTS`, `RETRY_MODE`.

**Things that are not in the spec and will bite if not known:**

- `create_handler(...)` returns the `Mangum` object; the hosted app is its
  `.app`, so `create_handler(env, double).app.state.context` reaches the store
  and the engine.
- `lambda_handler.handler` caches in the module global `_handler`. Reset it to
  `None` between cases, and note that with no arguments it reads the real
  environment and would build a real client.
- `configure_logging()` changes the `draftsmith` and `mangum` logger levels
  for the whole process and nothing restores them. A test that wants Mangum's
  INFO line back (the control for "the path would otherwise be logged") must
  set the `mangum` logger's level itself.
- Constructing `Mangum` on Python 3.12 and 3.13 emits `DeprecationWarning:
  There is no current event loop` from `mangum/adapter.py` when no loop exists
  yet. It is Mangum's, not ours, but it turns into a failure under `-W error`.
- The 413 for a body over 32 KB on a route that does not read its body
  (`POST /api/sessions`, `POST …/deliverables`) comes from the
  `Content-Length` pre-check. A canned event without a `content-length` header
  gets 413 on `…/messages` (the body is read and counted) but not on those two.
- For a 304, Mangum adds `content-type: application/json` to a payload-2.0
  response that has none; `TestClient` does not. R64's list does not include a
  304, and the three R51 headers are identical either way.
- In Playwright the body of the page's POSTs is in `request.post_data_buffer`
  (it is sent as bytes); for the two body-less POSTs it is `None`.
- A hosted app over `InMemorySessionStore` (the browser tree) takes the v1
  path: it *does* keep a lock entry and a cached bundle. "No per-session state"
  is a property of the versioned path.
- The localhost app re-raises an unexpected exception to the server after
  answering 500, as in v1; the hosted app does not. `TestClient` therefore
  raises for the first and returns the 500 for the second.

**Tests that observe the old behaviour.** Five of the tester's increment-6
tests fail after the three fixes, each because it asserts what the PM's rulings
changed; none was edited:

- `test_r50_r52_hosted_http.py::TestHostedBannerR50::test_ac17_no_hosted_url_serves_the_localhost_sentence`
  — the strict `xfail` for BUG-12, now `XPASS(strict)`. Expected.
- `test_t14_docs.py::TestCaseStudyClaims::test_t14_the_zero_known_bugs_claim_holds`
  — was already failing before these fixes, because the marker above names
  BUG-12 (the S37 rule); it passes once the marker is removed.
- `test_r50_r52_hosted_http.py::TestHostedBannerR50::test_ac17_the_search_above_requests_real_files`
  — the premise check of the test above asserts at least 7 static files are
  served; with `index.html` refused there are 6.
- `test_r50_r52_hosted_http.py::TestHostedHeaderMatrixR51::test_ac17_every_response_class_carries_exactly_its_headers[static-redirect]`
  — expects hosted `GET /static` to be 307; R52 (b) makes it 404.
- `test_r56_r60_dynamo_store.py::TestImpossibleIdsAC20::test_ac20_control_through_the_api_a_2048_byte_id_is_looked_up`
  and `::test_r60_without_the_shortcut_such_an_id_would_have_been_an_outage`
  — both drive the store-level guard through the API with ids (2048 and 2049
  `k`s) that R55 (f) now answers 404 before the store is reached: the first
  expects one `get_item`, the second a 503. The store-level behaviour they
  meant to show still holds when the store is called directly.

## Seams left for later increments

- **Increment 7** builds on four interfaces frozen here: the handler string
  `lambda_handler.handler`, the variable `DRAFTSMITH_SESSIONS_TABLE`
  (`hosted.TABLE_ENV`), `dynamo.PARTITION_KEY` / `dynamo.TTL_ATTRIBUTE`, and
  the `create_handler` signature. `draftsmith/adapters/__init__.py` must stay
  in the archive: `web/provider.py` imports it, and `web/hosted.py` imports
  `web/provider.py` for `DemoLLMClient`.
- **README** is untouched. R88 (increment 8) rescopes its sentence about the
  environment variables draftsmith reads; it is still true of the package
  today, because `hosted_settings` reads a mapping, not the environment.
- **No retry on conflict.** A 409 `session_conflict` is returned to the client
  as R53 says; the page shows it with its existing retry button because the
  error is `retryable`.

## How to run

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check .                     # clean
.venv/bin/python -m mypy                   # clean (strict, 38 files)
.venv/bin/python -m pytest -m "not live_eval"
# at the branch head: 4078 passed, 6 skipped, 4 deselected
# (when the coder's fixes landed, before the tester's follow-up, this was
# 3636 passed and 6 failed — the tests listed under "Tests that observe the
# old behaviour")
```

The browser tree (needs Playwright and Chromium):

```bash
.venv/bin/python -m pytest tests_browser   # 74 passed (51 before the tester's additions)
```

Localhost mode, exactly as before:

```bash
.venv/bin/python -m draftsmith.web         # http://127.0.0.1:8000
```

A hosted app on loopback, over the in-memory store:

```bash
.venv/bin/python -c "
from draftsmith.web.app import serve
from draftsmith.web.hosted import create_hosted_app
from draftsmith.web.store import InMemorySessionStore
serve(create_hosted_app(InMemorySessionStore()), port=8001)"
```

## Verified by hand

All of this was driven from scratch scripts outside the repository. Each check
is paired with a case in which it fails.

- **Localhost mode unchanged.** `python -m draftsmith.web` printed
  `draftsmith on http://127.0.0.1:8000 (localhost only)`; `GET /` over HTTP was
  byte-identical to `web/static/index.html` and carried no `Cache-Control`,
  HSTS or `X-Robots-Tag`; a complete session ran to three downloads. In
  Chromium the banner was the localhost sentence. Control: the same comparison
  rejects a page with one word changed.
- **Hosted over the in-memory store, on loopback.** Banner element exactly as
  R50, once, with `Do not expose this port` absent, and the page otherwise
  byte-identical to the file. R51 headers on `GET /`, a font, `app.js`, a 304,
  a 206, a static 404, each API success, a 409, all three downloads, router
  404 and 405, the 413, the 422 and a forced 500 — `public` only on the static
  200/206/304. Complete session over HTTP; downloads equal localhost mode's.
  Controls: localhost responses carry none of the three headers;
  `serve(hosted_app, host="0.0.0.0")` raises.
- **The page in Chromium, both modes.** A full walk with non-ASCII answers:
  six POSTs, each with `x-amz-content-sha256` equal to the SHA-256 of the body
  bytes the browser sent, the two body-less ones equal to `e3b0c442…`; no
  console or page error; three downloads equal to the HTTP walk's. Control:
  with `window.crypto` removed the page shows `no_web_crypto` and sends no
  POST.
- **Hosted over `DynamoSessionStore` and a dict-backed scratch client.** A
  complete session with every request served by a freshly built app over the
  same client: stages `INTERVIEW ×3 → SELECTION → COMPLETE`,
  `deliverables_ready` true on an instance that did not generate, item
  attributes exactly the five of R57 at version 6, downloads byte-identical to
  localhost mode's (control: a session that chose the other candidate differs).
  50 sessions through one instance left no lock entry and no cached bundle. A
  forced conflict gave 409 `session_conflict` and left only the winner's
  answer; the same request sent again gave 200 (control: against a client that
  ignores conditions the first answer is lost). Clients raising throttling,
  access-denied and timeout failures with a marker in their text gave 503
  `store_unavailable` on five routes with the marker, the table name and the
  session id in neither the body nor the log (control: a working client gives
  200; the marker *is* in `str()` of the injected exception). A 2049-byte id
  gave 404 with no client call. Worst-case payload: 52,728 bytes.
- **The entry point with canned Function URL events**, with no SDK importable:
  `GET /` (200, R50 banner, body equal to `TestClient`'s); both fonts
  (base64-flagged, decoded bytes equal to the files); `POST /api/sessions`
  (201, item written through the injected client); `POST …/messages` plain and
  base64-encoded; `terraform.zip` (base64-flagged, bytes equal); an unknown
  path (404, R36 shape); a 40 KB body (413); `/static/../api/sessions/<id>` raw
  and percent-encoded (404, no session data; control: the unprefixed path
  returns the session). Success path at DEBUG: no record from `draftsmith` or
  `mangum`. A forced exception whose message embeds a marker: 500, exactly one
  record, no marker, id or path in it (control: with the `mangum` logger put
  back to INFO it logs the path and the session id). `handler()` built once
  across two invocations.
- **`hosted_settings`.** Accepts the table variable alone, and with the
  provider variable empty or `fixture`. Rejects `bedrock`, `anthropic`, an
  unknown provider, `Fixture`, a set or whitespace-only model, a set API key,
  and a table name that is absent, empty, too short, 256 characters, has a
  forbidden character or ends in a newline — with no supplied value in any
  message. Control for the provider lock: the same variables given to
  `create_app_from_env` raise `ProviderConfigError`, so they are live on the
  other path.
- **BUG-12 / R52 (a).** Hosted, over a copy of the static directory with two
  extra HTML files and a symlink: `/static/index.html`, `/static/./index.html`,
  `/static//index.html`, `/static/fonts/../index.html` (raw ASGI paths),
  `/static/%69ndex.html`, `/static/index%2Ehtml`, a query string, `HEAD`, an
  `If-None-Match`, `extra.HTM`, `fonts/page.Html` and `alias.txt → index.html`
  are each 404 `not_found` with `no-store`. Controls: hosted
  `/static/styles.css`, `app.js`, a font and a licence are 200 with their
  bytes; hosted `GET /` is 200 with the R50 banner; localhost serves
  `/static/index.html`, `extra.HTM` and `alias.txt` with 200.
- **S39 / R52 (b).** Hosted, over both stores: `GET` and `HEAD /static`,
  `POST /api/sessions/`, `GET /api/sessions/`, `GET /api/sessions/<id>/`, the
  three POST routes and a download each with a trailing slash — all 404
  `not_found` (the `HEAD` with no body), `no-store`, no `Location`; the same
  through the Lambda handler. Controls: localhost `/static` is still 307 to
  `/static/`; a hosted 304 is unaffected.
- **S36 / R55 (f).** `is_session_id` accepts 10,000 `new_session_id()` outputs
  and rejects upper case, no hyphens, braces, a trailing newline, leading and
  trailing spaces, UUID versions 1 and 5, variant `c`, the empty string, 2049
  bytes, `..`, an unpaired surrogate and a full-width digit. Over a recording
  client, 12 of those ids on all five routes (raw ASGI scopes) and the
  surrogate in a Function URL event: every answer 404 `unknown_session`, zero
  client calls, no record from any `draftsmith` logger. A bad id with a
  schema-invalid body is 422; with an unknown deliverable name it is
  `unknown_session`. Controls: a well-formed unknown id makes exactly one
  `get_item` and is 404; a complete hosted session still works; localhost
  answers the same ids 404 `unknown_session` as v1 did.
- **Interpreters.** The offline suite gives the same result on Python 3.11.18,
  3.12.3 and 3.13.18. The scratch scripts that need no browser pass on all
  three; the two that drive Chromium ran on 3.13 only, the one interpreter
  here with Playwright installed.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01B5czSz3uY2q2uiiJiCC3iT
