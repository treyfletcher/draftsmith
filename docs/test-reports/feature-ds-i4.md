# Test report — feature/ds-i4, increment 4 (the web app, R32–R39)

Tester: tester-agent
Date: 2026-09-03
Scope: R32–R39, plus R44/R45/R46 as they touch the new `web` package, the
Security-considerations items for the frontend and session hygiene, AC5
(end-to-end web session) and AC6 (determinism). The coder's assumptions
A-j1..A-j16 were each tested as built; A-j3, A-j4 and A-j9 are called out
below. R40–R43 (adapters, provider selection) do not exist yet and were not
tested. All earlier suites pass unchanged, including the increment-3 suites now
that the reviewer's BUG-6/BUG-7 fixes have landed — my two xfail markers for
those are gone from the run, so the fixes are pinned by passing tests.

## Result summary

- **1,947 passed, 0 failed, 3 skipped, 1 xfailed.** 320 tests are new in this
  increment: `test_r32_r33_app_store.py` (54), `test_r34_r35_routes_views.py`
  (42), `test_r36_r37_errors_rollback.py` (62),
  `test_r38_r39_frontend_headers.py` (60), `test_ac5_ac6_end_to_end.py` (28),
  `test_web_adversarial.py` (71) and `test_suite_integrity.py` (3), with
  shared builders in `tests/web_helpers.py`.
- **The 148 Terraform tests ran.** `python-hcl2` is installed in this
  environment, `tests/test_r27_r30_terraform.py` collects 148 and 147 pass (the
  one skip is the real-`terraform fmt` test, which has no binary here). See
  **S24** — this is a live CI blind spot, not a hypothetical.
- Other skips (2, both pre-existing and environmental): the R18 live-eval gate
  and the offline wheel build when hatchling is absent.
- `ruff check .` clean. `python3 -m mypy` clean (30 source files).
- Suite stays offline and credential-free: every web test runs on
  `FixtureLLMClient` through `TestClient`, and no test opens a socket.
- **One new bug (BUG-8, low)** plus **six spec flags (S24–S29)**, two of which
  — the silent-skip blind spot and the commit's lack of a compare-and-swap —
  matter more than the bug does.

## The python-hcl2 silent-skip finding (asked for by name)

`tests/test_r27_r30_terraform.py` opens with
`hcl2 = pytest.importorskip("hcl2", ...)`. That is the right *shape* for an
optional dependency, but the consequence when it is missing is worse than it
looks. I reproduced it by blocking the import in a subprocess:

```
$ pytest tests/test_r27_r30_terraform.py    # with hcl2 unimportable
SKIPPED [1] tests/test_r27_r30_terraform.py:46: python-hcl2 is a dev-only local install
no tests collected in 0.03s
```

**Zero tests collected. One anonymous skip line, which the project's
`addopts = "-q"` does not print.** In a full-suite run the 148 cases simply
vanish into the totals: the run goes from "1,947 passed, 3 skipped" to
"1,799 passed, 3 skipped" and nothing says why. The lost coverage is not
peripheral — it is every R27 registry assertion, the whole R28 slug/dedup
matrix, and the R29 HCL-containment property that is the *only* mechanised
check that engine text cannot escape a comment into HCL.

**CI is blind to it today, not merely at risk.** `.github/workflows/ci.yml`
installs `python -m pip install -e ".[dev]"`, and `pyproject.toml`'s `dev`
extra is `pytest, pytest-cov, ruff, mypy, httpx` — no `python-hcl2` (deliberate,
per A-h9). So every CI run of this repo has been reporting green on a suite
that silently dropped 148 tests. The non-blocking `terraform` job does not
compensate: it runs `fmt`/`validate` on rendered fixtures and asserts nothing
about slugging, dedup or containment.

I did not change the policy — that is the pm-planner's call (**S24**). What I
added is `tests/test_suite_integrity.py`, three tests that make the loss loud:

- a canary that, when `hcl2` *is* importable, collects the module in a
  subprocess and fails if it yields fewer tests than the file defines;
- a second canary whose skip reason names the file and the 148 cases, so the
  skip line says what is missing instead of "dev-only local install";
- a guard that fails if any *other* test module grows a module-level
  `importorskip` without being registered for the same treatment.

The actual fix is one line — add `python-hcl2` to the `dev` extra — and it
costs nothing: the package is pure Python with no native build.

## Coverage table

| Requirement | Tests | Result |
| --- | --- | --- |
| R32 factory signature: `create_app(llm_client, store)` positional and required, exactly as pinned; A-j1's four extras keyword-only with defaults; the injected client and store are the ones used; two apps are independent; A-j6's `__bool__` keeps an empty store truthy | `test_r32_r33_app_store.py::TestFactorySignatureR32` (6) | PASS |
| R32/R43/R45 no ambient wiring: `web` imports no adapter and no SDK (AST); no `os.environ`/`getenv`/`DRAFTSMITH_*` anywhere in `web`; importing `web.app` in a fresh interpreter loads no boto3/botocore/anthropic; a credential set in the environment changes nothing (7 vars); nothing is constructed at import time | `TestNoAmbientWiringR32` (11) | PASS |
| R32 loopback binding (A-j16): four loopback hosts accepted, six non-loopback refused with a message naming the reason, defaults are loopback, and the refusal happens *before* uvicorn is imported | `TestServeBindingR32` (12) | PASS |
| R33 ids: 50 distinct UUID4 strings, version-checked and round-tripped; the create route never reads an id from a request body | `TestStoreIdsR33` (2) | PASS |
| R33 protocol: exactly `get`/`put`/`delete`/`purge_expired`; `InMemorySessionStore` satisfies it structurally; defaults are 3600 s / 100; negative TTL and zero cap refused | `TestStoreProtocolR33` (5) | PASS |
| R33 TTL via an **injected clock** (no sleeping): alive until the deadline, expired entries purged rather than hidden, never resurrected even if the clock goes backwards, `ttl_seconds=0` expires immediately, A-j5's slide-on-`put`-but-not-on-`get`, `purge_expired` returns its count, monotonic by default | `TestStoreTtlR33` (7) | PASS |
| R33 cap: a new session raises `SessionLimitError` naming the cap; updating a live session never trips it; a full store of *dead* sessions still admits one; the message is single-line and leaks no id | `TestStoreCapR33` (4) | PASS |
| R33/A-j6 copies: `put` deep-copies so a caller cannot reach stored state; `get` does not return the object handed in; `delete`/`get` on unknown ids are no-ops | `TestStoreCopiesR33` (4) | PASS |
| R34 route surface enumerated from the app (not probed): exactly the six pinned API routes plus `GET /`, and seven unpinned method/path combinations refused in the R36 shape with headers | `test_r34_r35_routes_views.py::TestRouteSurfaceR34` (8 + 7 params) | PASS |
| R34 behaviour: 201 carries the first question and costs exactly one LLM call; the id is a server-generated UUID4; `GET` returns the stored view and costs none; interview completion chains CANDIDATES **in the same request**; select chains SELECTION + DESIGN in order; generation is idempotent down to identical download bytes; each download's content type and `Content-Disposition`; `GET /` serves the page; static assets are served | `TestRouteSurfaceR34` (rest) | PASS |
| R35 view shape asserted **exactly** (key sets, not subsets) in all three stages; A-j14's stage-appropriate slots (`candidates` only in SELECTION, `selection`/`design`/`deliverables` only in COMPLETE); `deliverables_ready` flips only after generation; the transcript carries the answers in order; the model declares exactly those fields and is frozen | `TestSessionViewShapeR35` (7) | PASS |
| R35 no leakage: every response body across a whole session is swept against prose drawn from the **live** stage prompt templates, and against 10 internal tokens (`Traceback`, `tool_calls`, `stop_reason`, `input_schema`, …); no Well-Architected prose in the view; no deliverable bytes in the view | `TestNoInternalLeakageR35` (14) | PASS |
| R36 one body shape on every code, with the R39 headers; unknown session is 404 `unknown_session`; **an expired session is byte-identical to an unknown one** (no id-existence oracle); messages are single-line and capped at 400 with an ellipsis | `test_r36_r37_errors_rollback.py::TestErrorShapeR36` (8) | PASS |
| R36 409 `wrong_stage` **in all three directions**: message from SELECTION and from COMPLETE, select from INTERVIEW and from COMPLETE, deliverables from INTERVIEW and from SELECTION — each `retryable: false`, each costing **no LLM call**; the message names both stages | `TestWrongStage409R36` (7) | PASS |
| R36 409 `unknown_candidate` with no LLM call and **no echo of the submitted id** (checked with a `<script>` id); 409 `not_generated` before generation; 404 for four bad deliverable names; unknown-session takes priority over unknown-deliverable | `TestUnknownCandidateAndNotGenerated409R36` (5) | PASS |
| R36 413 for a **declared** oversize body (no LLM call) **and** for a chunked body with no `Content-Length` (A-j12); a body just under the cap is not 413; an oversize select body too | `TestBodyLimits413And422R36` (4) | PASS |
| R36 422 for seven schema-invalid bodies and for non-JSON, each `invalid_request`, `retryable: false`, no LLM call; a submitted **value** is never echoed | `TestBodyLimits413And422R36` (10) | PASS |
| R36 422 must not echo a submitted **field name** | `test_r36_a_422_never_echoes_a_submitted_field_name` | **XFAIL — BUG-8** |
| R36 429 `session_limit` at the cap with **no LLM call spent** (A-j4), the live session untouched byte-for-byte, and A-j9's `retryable: true` pinned as the flagged reading | `TestSessionLimit429R36` (3) | PASS |
| R36 502 `stage_error` for transport/auth/response errors with `retryable` **copied from the error** (including `LLMResponseError`'s `True`, which is the R4-repair reading); the message names the stage on one line inside the cap; four hostile detail strings stay single-line, printable and capped; a failed create stores nothing; no traceback token anywhere in the body | `TestStageError502R36` (10) | PASS |
| R39 a **forced 500** on an unhandled exception still carries CSP + nosniff and the R36 body with no exception text — the case A-j11's stack-wrapping exists for | `TestForcedInternalError500R39` | PASS |
| **R37** for every mutating route, `model_dump_json` compared before/after: a failed message is byte-identical and does **not** accumulate the user turn; the identical retry then succeeds; a **mid-chain** failure (interview completes, CANDIDATES fails) rolls the completion back and stays in INTERVIEW, and replays; a failed SELECTION stays in SELECTION; a failed DESIGN rolls the recorded selection back too; wrong-stage, unknown-candidate and 422 change nothing; white-box: the engine is handed an object that is not the stored one | `TestRollbackR37` (11) | PASS |
| R37 cache interaction: a failed request does not disturb a generated bundle; deleting a session makes its deliverables 404 | `TestDeliverableCacheAfterRollbackR37` (2) | PASS |
| R38 static analysis: exactly three files; **eleven** forbidden sinks absent from all of them, comments included; every DOM write is a text/attribute write (regex over assignment targets); no inline `<script>`/`<style>`/`on*=` attribute; the only references are the two relative asset paths; no external host or CDN token; no build artefacts; spinner + disabled controls; retry affordance; no streaming client | `test_r38_r39_frontend_headers.py::TestNoUnsafeSinksR38` (19) | PASS |
| R38 dynamic: 11 hostile payload families (script tags, `onerror`, iframe+`javascript:`, tag breakout, Markdown, backticks/pipes, RTL override, zero-width, pre-escaped entities, U+2028, quote/brace/bracket) driven through **every** free-text slot of a real session — each round-trips as JSON **data** with `nosniff`, and never appears in the served HTML at all; a hostile user answer likewise | `TestHostileContentStaysDataR38` (23) | PASS |
| R39 the policy string byte for byte; headers on HTML, both static assets, a static 404, every JSON 2xx across a whole session, all three downloads, and 404/405/422 errors; **never duplicated**; a route that sets its own weaker CSP is overridden, not appended to | `TestSecurityHeadersR39` (12) | PASS |
| R39 `Content-Disposition` is a server constant: four hostile design titles (quote-breakout, traversal, CRLF header injection, `<script>`) all yield `attachment; filename="<fixed name>"`; every download is an attachment; the zip is served as bytes and unzips | `TestDownloadDispositionR39` (14) | PASS |
| **AC5** for three scenarios: create → every answer → select → generate → all three downloads, all 2xx with the pinned monotone stage progression and headers on every hop; the zip unpacks to `terraform/{versions,variables,main}.tf`; **every component priced or unpriced in `cost-estimate.md`**; **every component has a TF resource or an `other` stub**; the architecture table names them all; the served bytes equal what `build_bundle` produces directly | `test_ac5_ac6_end_to_end.py::TestFullSessionAC5` (16) | PASS |
| **AC6** byte-identity across a regenerating POST, across five repeated downloads, and across **two independent app instances with different session ids**; the session id appears in no artifact; R46's no-wall-clock sweep over both Markdown files; the zip's DOS-epoch entries with no extra fields | `TestDeterminismAC6` (6) | PASS |
| AC6 cross-process: three fresh interpreters under `PYTHONHASHSEED` 0/1/12345 agree on all three sha256 digests and match this process, with a guard test proving randomization really varied | `TestCrossProcessDeterminismAC6` (3) | PASS |
| AC5 scenario coverage: the default scenario really is a three-tier design; `serverless_api` is what exercises the `other` stub branch; `repair_retry` really costs the extra `candidate_set` call | `TestScenarioCoverageAC5` (3) | PASS |
| Adversarial session ids: 11 payloads (traversal, encoded traversal, two SQLi shapes, XSS, JNDI, template, NUL, 5,000 chars, emoji, CRLF) each a plain 404 in the R36 shape, never echoed, never costing an LLM call or storing anything; no response splitting; a near-miss UUID is a clean 404 | `test_web_adversarial.py::TestHostileSessionIds` (36) | PASS |
| Adversarial deliverable names: seven shapes (traversal, encoded, suffix games, case change, NUL, empty, trailing space) never serve a file; the static mount cannot escape its directory | `TestHostileDeliverableNames` (8) | PASS |
| Boundaries: 4,000 chars accepted and 4,001 refused; the cap counts **characters not bytes** (4,000 astral chars = 16 KB, still accepted); a body of exactly 32,768 bytes is not 413; seven unicode answers round-trip unchanged; an empty message is accepted (pinned as current behaviour) | `TestBodyBoundaries` (12) | PASS |
| Concurrency: 16 concurrent reads consistent; four concurrent writes leave a valid, re-parseable session; the commit's read-modify-write modelled directly (S26); the store survives eight threads mutating in parallel; the cap holds under concurrent creates | `TestConcurrency` (5) | PASS |
| Downloads without generation: 409 `not_generated` for all three names and from INTERVIEW; an expired session serves 404 rather than a stale bundle; the cache prunes | `TestDownloadsWithoutGeneration` (6) | PASS |
| Content-type confusion: form-encoded body refused; missing body refused; a body on the body-less route is ignored; query parameters are ignored (a `?candidate_id=evil` cannot override the JSON body); an unknown `/api/` path is a JSON 404, not the HTML page | `TestMethodAndContentTypeConfusion` (5) | PASS |
| Suite integrity: the gated Terraform module really collects its 148 cases; no other module hides behind an optional import | `test_suite_integrity.py` (3) | PASS |

## Bugs found

### BUG-8 — a 422 reflects a client-supplied field name verbatim

**Where:** `draftsmith/web/app.py`, `handle_validation_error`.
**Severity:** low. Not exploitable as XSS here, but it contradicts the module's
own stated invariant, and the fix is small.

`MessageRequest`/`SelectRequest` use `extra="forbid"` (A-j7), so an unexpected
field is a 422. The handler builds its message from `error["loc"]`, and for an
extra field the location **is the key the client sent**:

```
POST {"message": "ok", "SUPER-SECRET-VALUE-abcdef": 1}
→ 422 {"error": {"code": "invalid_request",
                 "message": "body.SUPER-SECRET-VALUE-abcdef: Extra inputs are not permitted",
                 "retryable": false}}
```

The handler's docstring says "submitted values are deliberately dropped, so an
over-long or hostile string is never echoed back into a response" — which holds
for values but not for keys, and a key is just as caller-controlled. The
reflection is bounded (single line, 400 chars) and the page inserts it with
`textContent` under `default-src 'self'`, so this is hygiene rather than a
vulnerability: the R36 "no echo" posture should be uniform, and today a client
can choose a substring of any error body it likes. Naming the count of
unexpected fields, or matching them against the model's declared field names
before quoting, both fix it.

Marked by
`TestBodyLimits413And422R36::test_r36_a_422_never_echoes_a_submitted_field_name`
(strict xfail). The sibling test asserting that submitted *values* are never
echoed passes and stays passing.

## Spec ambiguities / notes for the pm-planner (continuing S1–S23)

**S24 — `python-hcl2` is not in the `dev` extra, so CI silently runs 148 fewer
tests than it appears to.** Full analysis above. The suite reports green either
way, and the missing coverage includes R29's containment property — the
mechanised half of the "Terraform injection fails closed" claim in Security
considerations. Recommended: add `python-hcl2` to `[project.optional-dependencies].dev`.
If it must stay out (a supply-chain argument would be reasonable), then the
alternative is to make the skip *fail* CI rather than pass it, because a green
run that quietly skips a security property is worse than a red one. Either way
the choice should be written down; right now it is an accident of packaging.
More generally: a module-level `importorskip` should be a documented, reviewed
decision, not a line anyone can add — `tests/test_suite_integrity.py` now
enforces that any new one is registered.

**S25 — R36 says the 502 message is "sanitized", but the web layer's
sanitization is single-line-and-capped only; content hygiene rests entirely on
R42 at the adapter.** `handle_stage_error` renders
`f"{exc.stage} stage failed: {exc.detail}"` through `single_line` and a
400-char cap. Nothing filters *what* the detail says, so whatever a future
adapter puts in an `LLMError` message reaches the browser. That is a defensible
split — R2 already flattens at the taxonomy and R42 binds the adapters — but it
means the security property "no LLM payload echo" is enforced in a module that
does not exist yet, and cannot be tested end to end until increment 5. Worth
stating explicitly in R36 that the web layer's duty is shape and the adapter's
is content, so the increment-5 review knows R42 is load-bearing rather than
belt-and-braces. I verified what *is* testable now: the fixture path never
produces a multi-line or over-long message, and no environment value reaches a
response.

**S26 — R37's commit is a read-modify-write with no compare-and-swap, so two
concurrent requests on one session silently lose one update.** Each route does
`get` → `model_copy(deep=True)` → engine → `put`, with no version or token
check. Under real uvicorn the routes are `def` functions that Starlette runs in
a threadpool, so two requests for the same session genuinely overlap and the
second `put` overwrites a session the first never saw. I pinned the behaviour
deterministically in
`TestConcurrency::test_the_commit_is_a_read_modify_write_with_no_compare_and_swap`:
the loser is *lost*, never *merged* — the stored session is always exactly one
request's coherent result, which is the good half of the news. Filed as a flag
rather than a bug because the spec states no concurrency requirement and v1 is
a single-user localhost demo, so "last writer wins" may well be the intended
answer. It should be the *stated* answer, though: one sentence in R33 or R37
either accepting it or requiring a per-session lock. Note also that
`InMemorySessionStore` is not documented as thread-safe; its dict operations are
atomic enough under the GIL (I hammered it with eight threads and found no
corruption), but that is an implementation accident rather than a contract.
A caveat for whoever reads the other concurrency tests: `TestClient` serializes
requests through one portal, so those are smoke tests, not race detectors —
only a real server would exercise the true parallel path, and I did not open a
socket in the offline suite.

**S27 — A-j3's bundle cache sits beside the session, but R34 says the artifacts
are cached "on the session", and the difference is observable.** The coder's
reasoning is sound (keeping ~5 KB of bytes off the model that R37 deep-copies
per request and compares byte-for-byte). But because the cache is a separate
dict keyed by session id, its lifetime is managed by `prune`, called only when
a bundle is added. A session that expires between generations leaves its bundle
resident until the *next* generation anywhere in the process. It is bounded by
the session cap so it cannot grow without limit, and I verified an expired
session's downloads 404 rather than serving stale bytes — but "cached on the
session" and "cached beside it" have different eviction stories, and R34 should
say which one it means.

**S28 — R36 caps a message's maximum but says nothing about a minimum, and an
empty string is currently accepted.** `POST /messages` with `{"message": ""}`
returns 200 and spends an LLM call on an empty answer. That may be exactly
right (the engine decides what an empty answer means, and the page already
refuses to send blank input client-side), but it is unstated, so it is
untestable as intent. I pinned current behaviour so a future length rule is a
deliberate change rather than a surprise regression.

**S29 — R33's TTL is defined but nothing sweeps expired sessions in the
background.** `purge_expired` runs only inside `get` and `put`, so an idle
process holds every expired session's memory until the next request touches the
store. Harmless at 100 sessions on localhost, and the right design for v1's
"no background tasks" posture — but the spec presents TTL as a resource bound,
and a bound that only applies while traffic exists is a weaker guarantee than
it reads as. One clarifying clause would settle it.

## Notes on things I deliberately did not assert

- **A real browser.** R38 is enforced by static analysis of the page plus
  assertions on the JSON it consumes; no headless browser runs here. That is
  the same posture the spec takes ("grep-asserted by a test"), and the static
  half is the stronger guarantee — a sink that does not exist cannot be
  reached. What it cannot prove is that the page *behaves* correctly, only that
  it cannot inject.
- **A live uvicorn server.** The suite must stay offline, and a loopback socket
  makes CI flaky. The consequence is S26's caveat: true request parallelism is
  modelled, not exercised.
- **Golden response bodies.** Views are asserted by exact key sets and typed
  content, never by whole-body equality, so a prose change in a scenario
  fixture does not cascade into dozens of failures.

## How to run

```
pip install python-hcl2                    # dev-only; without it 148 tests vanish (S24)
python3 -m pytest -q                       # full suite, offline, no credentials
python3 -m pytest tests/test_r32_r33_app_store.py tests/test_r34_r35_routes_views.py \
                  tests/test_r36_r37_errors_rollback.py \
                  tests/test_r38_r39_frontend_headers.py -q
python3 -m pytest tests/test_ac5_ac6_end_to_end.py tests/test_web_adversarial.py -q
python3 -m pytest tests/test_suite_integrity.py -q -rs   # the silent-skip canaries
python3 -m pytest -q -rxs                  # BUG-8's xfail reason and the three skips
```
