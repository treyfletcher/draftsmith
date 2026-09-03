# PR: draftsmith increment 5 — real adapters, provider wiring, docs (R40–R43, R18, T14)

Branch: `feature/ds-i5` → `main` (built on `feature/ds-i4` with the reviewer's
S24/BUG-8/S26 fixes)
Spec: `docs/specs/draftsmith-v1.md` (APPROVED, with the 2026-08-28 amendment)

## Summary

The last increment. Two real provider adapters, the environment wiring that
selects one, the entry point that serves it, the live-eval plumbing that was
left dangling in increment 2, and the docs.

New modules: `draftsmith/adapters/{__init__,bedrock,anthropic}.py`,
`draftsmith/web/{provider,__main__}.py`. New docs: `README.md` (rewritten),
`docs/CASE-STUDY.md`, `docs/iam-policy-bedrock.json`. One harness addition
(`tests/evals/harness.py`) and one narrowing of two increment-4 tests, explained
under A-k9.

The increment-4 review's **S25 caveat is the centre of this PR**: the web
layer's 502 handling guarantees only *shape*, so R42 is what guarantees content.
It is implemented so that the property is structural rather than a matter of
discipline — an adapter never interpolates provider text into a message at all
(A-k2), and never leaves a provider exception reachable from what it raises
(A-k1). See "Verified by hand" for the hostile-payload results.

Nothing in `core`, `stages`, `pricing`, `deliverables` or `llm` changed.
`web/app.py` is untouched: `create_app` still takes its client as an argument
and reads no environment.

## Requirements coverage

| Req | Where | Notes |
| --- | --- | --- |
| R40 | `adapters/bedrock.py`, `adapters/anthropic.py` | `BedrockClient` over the `converse` API from the standard IAM chain — no key parameter, no key flag, no config read; `AnthropicClient` over the Messages API with `ANTHROPIC_API_KEY` from the environment only (presence checked, the SDK reads the *value*, so the key never enters draftsmith's memory). Both SDKs are imported lazily behind a `sdk_installed` check, and these two modules are the only ones importing them — the existing R44 test enforces both halves over the new files. |
| R41 | `build_request`, `parse_response`, `classify_failure` in each adapter | Pure functions on plain dicts: no network, no SDK object, no I/O. `build_request` is total (A-k8). `parse_response` maps missing tool input, missing tool name, empty content, only-unknown blocks, a missing/unknown stop reason and a non-mapping payload to `LLMResponseError`. `classify_failure` takes only `exception_name` / `error_code` / `status_code`, so the taxonomy mapping is testable without botocore or the anthropic SDK; `failure_shape` duck-types those three values off a real SDK exception (`exc.response`, `exc.status_code`). Throttling, 5xx and network faults → `LLMTransportError`; credential, permission and region-config faults → `LLMAuthError`; other 4xx → `LLMResponseError`. |
| R42 | `adapters/__init__.py::adapter_message`, `safe_class_name` | Every adapter message is `"<label>: <summary>"` (+ `" (HTTP <n>)"`), where the summary is always a module constant chosen by classification and the label is either a module constant or the provider exception's class name passed through a class-name pattern. **No provider string is ever interpolated** (A-k2): a recognized error code *selects* one of our summaries and is not echoed; an unrecognized one selects the generic summary. Messages are flattened through the existing `single_line()` and capped at 200 chars. Failures are raised outside their handler, so neither `__cause__` nor `__context__` carries provider text (A-k1). |
| R43 | `web/provider.py`, `web/__main__.py` | `DRAFTSMITH_PROVIDER` ∈ `fixture` (default) / `bedrock` / `anthropic`; `DRAFTSMITH_MODEL` required for the two real providers; `AWS_REGION` passed to the AWS chain for Bedrock. Wiring only — `create_app` is unchanged. A real provider with a missing SDK, credential, region or model id raises `ProviderConfigError` **at startup**; `python -m draftsmith.web` prints that one line to stderr and exits 2 without binding a socket. This is also increment 4's deferred **A-j2**. |
| R18 | `tests/evals/harness.py::live_client`, `live_client_or_skip_reason` | `run_scenario_live` has taken a client since increment 2 and had no way to get one. It now asks the R43 wiring, so a live replay talks to exactly the provider a served draftsmith would. Gates layer in order: the `DRAFTSMITH_LIVE_EVALS` flag and credentials (unchanged `live_skip_reason`), then provider selection — `fixture` is the default and is *not* a live provider, so it skips rather than silently replaying against the demo client — then the adapter build. Both imports are inside the functions, so the offline harness still imports neither `web` nor an adapter. CI still deselects the marker. |
| T14 | `README.md`, `docs/CASE-STUDY.md`, `docs/iam-policy-bedrock.json` | Quickstart that runs with no keys; provider setup for both, with the verbatim fail-fast line; the localhost-only posture and the four injection defences; limitations (snapshot vintage and drift, free tiers ignored so small systems over-quote, skeleton-not-deployment Terraform, no streaming, in-memory sessions, one design/one region, the 8-turn cap). Case study in spend-sentinel's shape, with the twelve-defect table dug out of `docs/test-reports/` and `docs/reviews/`. IAM policy: `bedrock:InvokeModel` on one model ARN — the adapter's entire API surface. |

R44/R45/R46 continue to hold: the boundary test's `adapters` row (`llm` only)
and its "nothing but `web` imports `adapters`" and "`boto3` only in
`adapters/bedrock.py`" rules all pass over the new modules unchanged; importing
`draftsmith.web.app`, `draftsmith.web.provider`, `draftsmith.web.__main__` and
both adapters pulls in neither SDK; and the demo-wired app produces
byte-identical deliverables across independent app instances.

## Assumptions (flagged)

- **A-k1 (the provider exception is dropped entirely, not just suppressed)**:
  `raise … from None` clears `__cause__` but leaves `__context__` pointing at
  the SDK exception, so provider text stays reachable on the object. Each
  adapter therefore captures the classified error inside the handler and raises
  it *after* the handler returns, giving `__cause__ is None and __context__ is
  None`. The cost is real — a server-side traceback no longer carries the
  original SDK error — and it is paid deliberately, because the increment-4
  review ruled R42 load-bearing (S25) and this makes the property mechanically
  checkable rather than argued.
- **A-k2 (no provider-supplied string is ever interpolated)** — *the core R42
  decision*: classification *reads* error codes and statuses but never echoes
  them; a recognized code selects one of our own summaries, an unrecognized one
  selects the generic summary, and the status appears only as an `int`. The one
  provider-derived token that survives is the exception's class name, which
  comes from the SDK's own class definitions (botocore models its errors from a
  bundled service model, not from the response body) and is additionally
  required to match a short class-name pattern that no key, header or payload
  fragment can satisfy. The cost: a Bedrock `ValidationException` reads as
  `ClientError: Bedrock rejected the request (HTTP 400)`. Debuggability was
  traded for a guarantee that holds without anyone having to be careful.
- **A-k3 (an unclassified provider failure is transport, therefore retryable)**:
  the taxonomy has three members and R41 names only the recognizable cases.
  Unknown failures map to `LLMTransportError`, which becomes a 502 with
  `retryable: true` — the honest answer when the adapter does not know what
  happened. Only auth is non-retryable.
- **A-k4 ("unexpected stop reason" means one the adapter does not recognize)**:
  a stop reason outside the provider's documented set (or missing) is an
  `LLMResponseError`, per R41's list. A *known* stop reason with no tool call is
  **not** an adapter error: it is handed to `StructuredCaller`, which treats it
  as a validation failure and spends the R4 repair on it — the shape the rest of
  the design uses.
- **A-k5 (unknown content-block types are skipped, not fatal)**: a provider
  adding a block type (Anthropic thinking blocks, Bedrock reasoning content)
  must not be an outage. A response consisting *only* of unrecognized blocks is
  still a parse failure, so "skip" never degrades into "return nothing".
- **A-k6 (`fixture` has to be a working demo, so `DemoLLMClient` exists)** —
  *for the PM*: T14 requires a quickstart that runs with no keys, and R43 makes
  `fixture` the default provider. `FixtureLLMClient` with an empty script raises
  `AssertionError` on the first turn ("test bug, not product behavior", R6), so
  wiring it would ship a quickstart that 500s. `DemoLLMClient` lives in
  `web/provider.py` — the wiring layer, not `llm/` — answers from module
  constants, opens no socket, and is stateless: the interview turn is derived
  from the transcript the engine replays (R10), so concurrent sessions cannot
  interfere and the response is a pure function of the request (R46). It
  discloses in its own notes, in the transcript, and in the rendered documents
  that it does not read the user's answers, so a demo artifact cannot be
  mistaken for a real one. Worth a clause in R43 naming what `fixture` selects.
- **A-k7 (the demo model reads the chosen id out of the SELECTION prompt)**:
  R13 requires the echo to match, and the prompt states the choice on one pinned
  line — which is exactly how a real model learns it. `CHOSEN_ID_PATTERN` is a
  module constant so a prompt-template change is one grep away; if the line ever
  goes missing the first demo candidate is used, and a wrong echo is an ordinary
  validation failure taking the R4 repair path, not a crash.
- **A-k8 (build functions are total)**: `build_request` performs no validation
  and raises nothing, so a request shape the API dislikes comes back as a
  classified provider error rather than as an exception from a build step that
  `complete` would have to re-wrap — keeping "adapters may raise only the R2
  types from `complete`" true by construction. Empty `system` / `tools` are
  omitted rather than sent, because both APIs reject the empty forms.
- **A-k9 (two increment-4 R32 scans narrowed)** — *for the PM and the tester*:
  `test_r32_web_modules_import_no_adapter_and_no_sdk` and
  `test_r32_web_modules_never_read_the_environment` scanned **every** module
  under `web/` and asserted no environment read and no adapter import. R43 puts
  provider selection in the web entry point, which makes that false by design.
  The scans now cover every web module *except* `provider.py` and `__main__.py`
  (`factory_modules()`); the assertions themselves are unchanged, and
  `create_app`'s purity is still pinned by them plus the untouched
  `test_r45_a_hostile_credential_value_changes_nothing`. This is the only test
  edit in the increment and it is a scope change, not a weakening — but it is a
  coder touching a tester's file, so it is called out here rather than buried.
- **A-k10 (`NoRegionError` and friends → `LLMAuthError`)**: the taxonomy has
  three members and a misconfigured region is not retryable; like a missing key
  it is fixed by changing the environment, not by trying again. The message
  names `AWS_REGION`.
- **A-k11 (the two adapters share `adapters/__init__.py`)**: `adapter_message`,
  `safe_class_name` and `sdk_installed` have exactly one definition, mirroring
  the single-`_escape` discipline the renderers use — R42 is precisely the kind
  of property that rots when each adapter has its own copy. `__init__.py`
  imports neither submodule, so laziness is preserved and importing
  `draftsmith.adapters` pulls in no SDK.
- **A-k12 (`__main__` takes no flags)**: host and port changes go through the
  documented `uvicorn --factory` invocation. Adding flags would create a second
  configuration surface beside R43's three variables, and `serve()` already
  refuses non-loopback hosts however it is called.
- **A-k13 (the IAM policy ships as pure JSON)**: IAM rejects unrecognized
  top-level elements, so a self-documenting `_comment` key would produce a
  policy that fails validation when pasted. The scoping guidance — replace
  region and model id, never widen to `foundation-model/*`, add both ARNs for an
  inference profile — is in the README's Bedrock section instead.

## What the tester needs

**Adapters** — `draftsmith.adapters.bedrock` / `draftsmith.adapters.anthropic`,
symmetrical by design:

```python
build_request(request: LLMRequest, model_id: str) -> dict[str, Any]
parse_response(payload: Mapping[str, Any]) -> LLMResponse
classify_failure(*, exception_name, error_code=None, status_code=None) -> LLMError  # bedrock
classify_failure(*, exception_name, status_code=None) -> LLMError                   # anthropic
failure_shape(exc) -> tuple[str, str | None, int | None] | tuple[str, int | None]
failure_from_exception(exc) -> LLMError
create_client(model_id, region=None) -> BedrockClient
create_client(model_id) -> AnthropicClient
```

All four pure functions are importable and exercisable with **neither SDK
installed** — that is the point of R41, and AC13 is a canned-payload test
against them. The client shells take an injected transport
(`BedrockClient(model_id, runtime=…)`, `AnthropicClient(model_id, messages_api=…)`),
so `complete` is testable with a stub that returns a canned dict or raises a
fake SDK exception. `failure_shape` duck-types on `exc.response` (a mapping with
`Error.Code` and `ResponseMetadata.HTTPStatusCode`) and `exc.status_code`, so
fakes need no SDK.

Also exported per adapter: `SDK_NAME`, `SDK_EXTRA`, `RESPONSE_LABEL`,
`KNOWN_STOP_REASONS`, every `*_SUMMARY` constant, and the classification tables
(`TRANSPORT_ERROR_CODES`, `AUTH_ERROR_CODES`, `AUTH_EXCEPTION_NAMES`,
`TRANSPORT_EXCEPTION_NAMES`, `CONFIG_EXCEPTION_NAMES`). Bedrock adds
`SERVICE_NAME` and `build_runtime(region)`; Anthropic adds `API_KEY_ENV`,
`api_key_present(environ=None)`, `build_messages_api(environ=None)` and
`response_payload(raw)`.

Shared — `draftsmith.adapters`: `adapter_message(label, summary, *, status=None)`,
`safe_class_name(exc)`, `sdk_installed(name)`, `ProviderUnavailableError`,
`MAX_ADAPTER_MESSAGE_CHARS` (200), `FALLBACK_LABEL`.

**Wiring** — `draftsmith.web.provider`: `PROVIDER_ENV`, `MODEL_ENV`,
`REGION_ENV`, `PROVIDERS`, `DEFAULT_PROVIDER`, `ProviderConfigError`,
`resolve_provider(environ)`, `build_llm_client(environ=None)`,
`create_app_from_env(environ=None, store=None)`, `DemoLLMClient`,
`CHOSEN_ID_PATTERN`, `DEMO_QUESTIONS`, `DEMO_TURN_NOTES`, `DEMO_CANDIDATES`,
`DEMO_DESIGN`, `DEMO_DISCLOSURE`, `DEMO_REGION`.
Every function takes an injectable `environ`, so the whole R43 matrix is
testable without `monkeypatch.setenv` — though the default path (the real
`os.environ`) deserves at least one test too.

**Entry point** — `draftsmith.web.__main__`: `main() -> int`, `CONFIG_EXIT_CODE`
(2). A subprocess run is the honest test for the fail-fast path: it must exit 2,
print exactly one stderr line, print nothing on stdout, and show no traceback.

**Harness** — `tests/evals/harness.py`: `live_client()`,
`live_client_or_skip_reason() -> tuple[LLMClient | None, str | None]`.
`live_skip_reason()` is unchanged and still gate-only, so the increment-2 gate
tests still pass verbatim.

**Things worth pinning that I would want pinned:**

- R42 as a *content* property, not a shape one: feed hostile canned payloads
  (fake AWS keys, `sk-ant-…` strings, `KEY=value` text, prompt fragments,
  newlines, 10 KB blobs) through every parse and classify path and assert the
  message contains none of it — plus `exc.__cause__ is None and exc.__context__
  is None`.
- The two adapters' error tables are the kind of thing that rots: a test that
  every code in `AUTH_ERROR_CODES` really classifies as `LLMAuthError`, and that
  the tables do not overlap.
- `test_live_gate.py::test_r18_live_replay_placeholder_skips_at_the_gate` is now
  **stale**: it `importorskip`s `draftsmith.adapters.anthropic` (which now
  exists) and then `pytest.fail`s with "no live replay is wired". It is
  `live_eval`-marked and gated, so it never runs in CI or locally, but it should
  become the real replay: `client, reason = live_client_or_skip_reason()`,
  skip on `reason`, else `run_scenario_live(scenario, client)` and assert
  `not structural_failures(run)`.
- The demo client's determinism (R46) and its statelessness across interleaved
  sessions — two sessions advanced alternately must each get their own turn
  sequence.
- That `create_app` still reads nothing: A-k9 narrowed the file set those scans
  cover, so a positive test that `provider.py` is the *only* module reading the
  environment is worth adding to replace what the narrowing gave up.

## Seams left for a future version

- **Live evals are wired but unproven.** No provider call has ever been made
  from this repo: there are no credentials in the build environment, so the R18
  path is verified only up to "the adapter is built and handed to the harness".
  The first live run will be the first real exercise of `converse` /
  `messages.create` argument shapes.
- **No retry or backoff.** A `LLMTransportError` becomes a 502 with
  `retryable: true` and the *client* decides. Deliberate — a server-side retry
  loop would multiply token spend behind a user's back — but a bounded backoff
  is the obvious v2 addition, and it belongs above the adapter.
- **No token accounting.** Both APIs return usage; neither adapter reads it. A
  per-session token/cost meter is additive: `LLMResponse` would gain an optional
  usage field and both `parse_response` functions one line each.
- **Streaming**, per the spec's Out of scope. Both adapters call the unary API;
  the streaming variants are separate methods, so adding them is a new method on
  the same shells rather than a rewrite.
- **A third provider** needs one module implementing the same four functions,
  one branch in `build_llm_client`, and one entry in the R44 SDK table.

## How to run

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check .                     # clean
.venv/bin/python -m mypy                   # clean (strict, 35 files)
.venv/bin/python -m pytest                 # 1966 passed, 2 skipped, 1 deselected
```

`python-hcl2` is now in the `dev` extra (the reviewer's S24 fix), so the 148
R27–R30 tests run without a second install step.

The quickstart, with no keys and no SDKs:

```bash
python3 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/python -m draftsmith.web         # http://127.0.0.1:8000
```

## Verified by hand

Two smoke scripts, **445 checks, 0 failures**, run with every credential
unset and with neither `boto3` nor `anthropic` installed.

**Adapters (343 checks).**

- **R41 build round-trip, asserted key by key** for both providers: message
  translation, forced-tool encoding (`toolChoice.tool.name` /
  `{"type": "tool", "name": …}`), `inferenceConfig.maxTokens` vs `max_tokens`,
  the exact top-level key set, `system`/`tools` omitted when empty, and that the
  returned dict does not alias the frozen request's `input_schema` (mutating the
  built payload leaves the original schema untouched).
- **R41 parse round-trip**: text + tool-use, tool-use only (`text is None`), an
  empty tool input preserved verbatim (R1 — validation is `StructuredCaller`'s
  job), and Anthropic thinking blocks skipped without failing.
- **R41 malformed payloads → `LLMResponseError`**, ten shapes for Bedrock and
  nine for Anthropic (which has no separate output envelope): missing output
  message, non-mapping output, empty content, non-list content, missing tool
  input, non-object tool input, missing tool name, unknown stop reason, missing
  stop reason, only-unknown blocks.
- **R41 classification**, 18 Bedrock cases and 11 Anthropic cases against the
  taxonomy, including code-only, status-only and name-only inputs, plus
  `retryable` on both sides.
- **R42, the load-bearing one**: every message raised anywhere above was checked
  against seven hostile strings planted in the canned payloads — an
  `AKIA…EXAMPLE` key, a `wJalrXUtnFEMI/K7…` secret, an `sk-ant-api03-…` key, an
  `ANTHROPIC_API_KEY=…` assignment, an `Authorization: Bearer …` header, and two
  prompt fragments — and asserted single-line, printable, ≤200 chars, and
  containing none of them. A hostile `ClientError` (multi-line, key-bearing body,
  code `ValidationException`) maps to an `LLMResponseError` reading
  `<ExceptionClass>: Bedrock rejected the request (HTTP 400)` — the status
  survives, the provider's code and body do not. `safe_class_name` rejects a
  class name that is a secret, multi-line, or 200 chars, falling back to
  `ProviderError`. Both client shells raise with `__cause__` **and**
  `__context__` `None`.
- **R40 lazy imports**: `build_runtime()` and `build_messages_api()` with the
  SDK absent raise `ProviderUnavailableError` naming the package *and* the extra
  (`pip install 'draftsmith[aws]'`), and `boto3` / `anthropic` are absent from
  `sys.modules` throughout.

**Wiring and quickstart (102 checks).**

- **R43 resolution**: default, blank and explicit `fixture`; `bedrock` and
  `anthropic` with surrounding whitespace; five rejected values including
  `FIXTURE`, a multi-line secret and an `sk-ant-…` string — each rejected with a
  message that lists the legal values and **does not repeat the value supplied**.
- **R43 fail-fast**: missing/blank `DRAFTSMITH_MODEL` for both providers names
  the variable; a missing SDK names the package and the extra; with a stubbed
  `boto3`, an empty credential chain gives `LLMAuthError` naming the chain, a
  `NoRegionError` gives one naming `AWS_REGION`, and a `NoCredentialsError`
  maps without echoing "Unable to locate credentials". With credentials
  resolvable, `build_llm_client` returns a `BedrockClient` carrying the model id
  and region.
- **`python -m draftsmith.web`** as a subprocess, with a fake
  `AWS_SECRET_ACCESS_KEY` in the environment: exit code 2, empty stdout,
  **exactly one** stderr line, no traceback, names `boto3`, and does not contain
  the fake secret. An unknown provider likewise exits 2 without echoing the
  value.
- **T14 quickstart end to end** over `TestClient` on `create_app_from_env({})`:
  create → three interview turns → `SELECTION` with two candidates → select the
  second → `COMPLETE` with the selection echoing the user's choice → generate →
  download all three. The zip unpacks to
  `terraform/{versions,variables,main}.tf`, the cost estimate prices five
  components (`231.44 USD/month` in `us-east-1`) and lists the `other` component
  unpriced with a reason, and the architecture document carries the demo
  disclosure.
- **R46**: all three artifacts byte-identical across two independent
  app + store instances built from the environment.
- **R39**: CSP and `nosniff` still present on responses served through the new
  entry point.
- **AC12**: a subprocess importing `web.app`, `web.provider`, `web.__main__` and
  both adapters loads no `boto3`, `botocore` or `anthropic`.

Plus the suite itself: **1966 passed, 2 skipped, 1 deselected**; `ruff check .`
clean; `python3 -m mypy` (strict, 35 files) clean.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01B5czSz3uY2q2uiiJiCC3iT
