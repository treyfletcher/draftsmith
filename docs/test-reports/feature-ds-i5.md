# Test report — feature/ds-i5, final increment (adapters, provider wiring, docs; R40–R43, R18, T14)

Tester: tester-agent
Date: 2026-09-03
Scope: R40, R41, R42, R43, R18's live-replay wiring, T14's three documents, and
R44/R45/R46 plus AC12/AC13/AC14 as they touch the new modules. The coder's
assumptions A-k1..A-k13 were each tested as built; **A-k9 (the coder edited my
tests) and A-k6 (the new demo client) are called out in full below**, as
requested. Every earlier suite passes unchanged.

## Result summary

- **2,359 passed, 0 failed, 10 skipped, 6 xfailed.** 394 tests are new or
  rewritten this increment: `test_r40_r41_adapters.py` (197),
  `test_r42_sanitization.py` (106), `test_r43_provider_wiring.py` (65),
  `test_t14_docs.py` (26), plus `tests/evals/test_live_gate.py` rebuilt from 20
  to 28 and `test_r32_r33_app_store.py` extended from 54 to 58.
- **`python-hcl2` installs from `.[dev]` — verified.** `pip install --dry-run -e
  ".[dev]"` resolves it (and its `lark`/`regex` dependencies), and
  `tests/test_r27_r30_terraform.py` collects **148** and runs 147 (the one skip
  is the real-`terraform fmt` test, no binary here). The S24 blind spot from
  increment 4 is closed, and `tests/test_suite_integrity.py`'s canaries now pass
  rather than skip.
- Skips (10): 4 live-replay parametrizations at the R18 gate, 4 R42
  identifier-shaped-secret cases routed to BUG-9's marker, the terraform binary,
  and the hatchling wheel build. None is a silent loss of coverage.
- `ruff check .` clean. `python3 -m mypy` clean (35 source files).
- **Neither `boto3` nor `anthropic` is installed in this environment**, which is
  the premise of the whole adapter suite and is asserted explicitly
  (`test_r40_neither_sdk_is_installed_in_this_environment`) so the laziness
  tests cannot go vacuous. AC12 holds.
- **Three new bugs — BUG-9 and BUG-10 in R42's sanitization, BUG-11 in the
  case study's factual claims.** All three are low severity; none is reachable
  through the production path today. But R42 is the layer increment 4's review
  made load-bearing (S25), so a latent hole in it is worth the reviewer's time.

## A-k9 — the coder edited the tester's file. Verdict.

**What happened.** In `c2b197e` the coder modified
`tests/test_r32_r33_app_store.py`, which I wrote in increment 4. It introduced
`ENTRY_POINT_MODULES = {"provider.py", "__main__.py"}` and a `factory_modules()`
helper, and pointed two scans at that reduced set:

- `test_r32_web_modules_import_no_adapter_and_no_sdk`
- `test_r32_web_modules_never_read_the_environment`

The assertion bodies were untouched; only the file set shrank.

**Was the change necessary?** Yes, in direction. Both scans asserted a property
over *every* module under `draftsmith/web/`, and R43 deliberately puts the one
environment read and the one adapter import in the web layer. My increment-4
tests encoded "no web module reads the environment" as though it were permanent;
R43 makes it false by design. Leaving the tests as written would have forced the
coder to either fail CI or move R43's wiring somewhere the spec does not put it.
That is a legitimate scope change, and the coder was right that it is not a
weakening: `create_app`'s purity is still pinned by the same two scans over the
factory modules, and by `test_r45_a_hostile_credential_value_changes_nothing`,
which it did not touch.

**Was it minimal? No — it was wider than it needed to be.** I checked each
excluded file against the code rather than the text:

| Module | reads env? | imports adapter? | needs the exemption? |
| --- | --- | --- | --- |
| `web/provider.py` | yes (`os.environ`, all three variables) | yes (both, inside the branch) | **yes** |
| `web/__main__.py` | **no** | **no** | **no** |

`__main__.py` contains `DRAFTSMITH_PROVIDER` and `DRAFTSMITH_MODEL` **only inside
its module docstring**, where they appear in `DRAFTSMITH_PROVIDER=bedrock …`
usage examples. It tripped the scan because the scan was a raw-substring grep
over the file, not because the module does anything the scan forbids. So the
exemption bought nothing and cost real coverage: after the narrowing, nothing in
the suite asserted that the entry point stays free of adapter imports and
environment reads — and the entry point is precisely the module most likely to
grow one.

**What I did about it.** I did not revert the change; the direction was right.
I tightened it:

1. `ENV_READING_MODULES` is now `{"provider.py"}` alone, and `__main__.py` is
   back inside both scans.
2. The environment scan now runs over the module's **executable text** (parsed,
   docstrings and comments dropped via `ast.unparse`), so a module may
   *document* `DRAFTSMITH_PROVIDER=…` without being exempted from the check.
   `test_r32_the_entry_point_module_needs_no_exemption` pins both halves: the
   entry point's code is clean, and its raw text is not — which is the whole
   reason the grep-shaped scan needed narrowing in the first place.
3. I added the positive tests the coder itself said were owed ("a positive test
   that `provider.py` is the *only* module reading the environment is worth
   adding to replace what the narrowing gave up"):
   `test_r43_provider_is_the_only_module_in_the_package_reading_the_environment`
   asserts that across the **whole package** exactly two modules read the
   environment — `web/provider.py` and `adapters/anthropic.py` — and two
   companions pin that provider reads only the three documented variables and
   that the adapter reads only its own key variable and never returns its value.
   That is a stronger statement than the original scan made, because it covers
   `core`, `stages`, `pricing`, `deliverables` and `llm` too.

**Verdict: not a bug, but a role-boundary exception the reviewer should
explicitly ratify.** The edit was correct in intent, unchanged in assertion
strength, and over-broad by one module for a reason (a text-grep implementation)
that the coder could not have known without reading my scan closely. The coder
disclosed it prominently in A-k9 rather than burying it, which is the behaviour
the process wants. What the process is missing is a rule for the case, which I
raise as **S31**.

## A-k6 — `DRAFTSMITH_PROVIDER=fixture` now selects `DemoLLMClient`

Tested as built, and it works: `TestDemoClientAK6` (10) plus
`TestQuickstartEndToEndT14` (6) drive it through the real app from create to all
three downloads with no credentials, no SDKs and no socket. The properties that
matter all hold —

- deterministic, and two separate instances answer identically (R46);
- **stateless across interleaved sessions**: two sessions advanced alternately
  each get their own turn sequence, because the turn number is derived from the
  transcript the engine replays rather than from client state;
- the disclosure reaches the transcript *and* the rendered `architecture.md`, so
  a demo artifact cannot be mistaken for a real design;
- the selection echoes the chosen candidate id read out of the prompt (R13), and
  a missing choice line degrades to the first candidate — a validation failure
  taking the R4 repair path, not a crash (A-k7);
- it reads no environment variable (checked over the class's executable text);
- an unknown tool raises `LLMResponseError` rather than crashing.

**Does R43's enum wording cover it? No — flagged as S30.** R43 says
`DRAFTSMITH_PROVIDER` ∈ `fixture` (default) | `bedrock` | `anthropic` and stops
there. It never says what `fixture` *selects*, and the value's name now
misdescribes it twice over: it does not select `FixtureLLMClient`, and it is not
a test fixture — it is a shipped demo model that end users of the quickstart will
run. The coder's reasoning for building it is sound (`FixtureLLMClient` with an
empty script raises `AssertionError` on the first turn, so wiring it would ship a
quickstart that 500s), and putting it in `web/provider.py` rather than `llm/`
keeps a demo prop out of the library. But a reader of R43 alone cannot tell that
`fixture` means "canned local model that ignores your answers".

## Coverage table

| Requirement | Tests | Result |
| --- | --- | --- |
| R40 protocol: `complete(request: LLMRequest) -> LLMResponse` on both clients, structurally accepted where an `LLMClient` is expected; R1's no-provider-type-in-a-signature rule re-checked over both new modules by AST | `test_r40_r41_adapters.py::TestProtocolAndLazinessR40` (4) | PASS |
| R40 laziness: importing `draftsmith`, `draftsmith.web`, `web.app`, `web.provider`, `web.__main__`, `adapters`, and **each adapter module itself** leaves `boto3`/`botocore`/`anthropic` out of `sys.modules` — one fresh interpreter per module so an earlier import cannot mask an eager one (AC12) | `TestProtocolAndLazinessR40` (8 params) | PASS |
| R40 laziness, structurally: no SDK import appears at module top level in either adapter; each SDK is imported by exactly one module in the package (R44's rule re-derived from the package side) | `TestProtocolAndLazinessR40` (3) | PASS |
| R40 the premise itself: neither SDK is installed here, so the laziness tests are not vacuous | `test_r40_neither_sdk_is_installed_in_this_environment` | PASS |
| R40 building a transport without the SDK raises `ProviderUnavailableError` naming the package **and** the extra, on one bounded line | `TestProtocolAndLazinessR40` (2) | PASS |
| R40 key hygiene: no adapter function takes a key/secret/token argument, and neither module passes `api_key=` to an SDK (checked over executable text, since both modules *document* refusing to) | `TestProtocolAndLazinessR40`, `TestApiKeyPresenceR40` (4) | PASS |
| R41 Bedrock `build_request` asserted **key by key** against the `converse` shape: exact top-level key set, `modelId`, `inferenceConfig.maxTokens`, content-block messages, `system` as a text-block list, `toolConfig.tools[].toolSpec` fields, and `toolChoice.tool.name` as the forced-tool encoding | `TestBedrockBuildRequestR41` (10) | PASS |
| R41 Anthropic `build_request` likewise: exact key set, `model`/`max_tokens`, plain-string message content, string `system`, `tools[].input_schema`, and `tool_choice = {"type": "tool", "name": …}` | `TestAnthropicBuildRequestR41` (8) | PASS |
| R41 both builders omit `system`/tools when empty, are total and deterministic (A-k8), produce JSON-serialisable dicts, and **do not alias the frozen request's `input_schema`** (mutating the built payload leaves the request untouched) | both classes | PASS |
| R41 parse round-trips: tool-use only (`text is None`), text + tool-use, an empty tool input preserved verbatim (R1/R3 — validation is `StructuredCaller`'s job), two tool calls both returned, unknown block types skipped (A-k5), and every documented stop reason accepted | `TestBedrockParseResponseR41`, `TestAnthropicParseResponseR41` (23) | PASS |
| R41 malformed payloads → `LLMResponseError`: 13 Bedrock shapes and 10 Anthropic shapes covering missing output, non-mapping output/message, empty and non-list content, only-unknown blocks, missing/empty tool name, missing and non-dict tool input, unknown and missing stop reason | both classes (23) | PASS |
| R41 Anthropic `response_payload`: a pydantic-like object is dumped first; an undumpable object and a `model_dump` that *raises* both become `LLMResponseError` without echoing the exception | `TestAnthropicParseResponseR41` (6) | PASS |
| R41 classification is table-driven and exhaustive: **every** code in `AUTH_ERROR_CODES` → `LLMAuthError`, every code in `TRANSPORT_ERROR_CODES` → `LLMTransportError`, every name in each exception table likewise, A-k10's region misconfiguration → non-retryable `LLMAuthError` naming `AWS_REGION`, and **the tables are proven disjoint** | `TestClassificationR41` (48) | PASS |
| R41 status mapping for both adapters: 401/403 → auth, 429/5xx → transport, other 4xx → response error; A-k3's unrecognized failure → retryable transport; only auth is non-retryable | `TestClassificationR41` (20) | PASS |
| R41 `failure_shape` duck-typing: reads a `ClientError`'s code and status, drops unexpected types, and rejects a `bool` masquerading as an HTTP status | `TestClassificationR41` (8) | PASS |
| R41 client shells via injected transports: the built payload is what reaches `converse`/`messages.create`; a non-mapping result is a response error; SDK exceptions map to the taxonomy; and R2 holds for `KeyError`/`ValueError`/`RuntimeError` alike | `TestClientShellsR41` (12) | PASS |
| **R42 message construction**: a message is only ever `label: summary (HTTP n)`; every `*_SUMMARY` constant is static text with no interpolation; the adapter cap (200) is below the HTTP cap (400) | `TestAdapterMessageConstruction` (12) | PASS |
| **R42 hostile payloads through every parse path**: 12 sentinels — an `AKIA…` key, a `wJalrXUtnFEMI/K7…` secret, a session token, an `sk-ant-api03-…` key, an `ANTHROPIC_API_KEY=…` assignment, an `Authorization: Bearer …` header, a prompt fragment, a user answer, a request id, a model id, an account id, an internal path — planted in bodies, block contents, tool names, stop reasons and nested detail, across 12 failure shapes | `TestHostilePayloadsThroughParse` (12) | PASS |
| R42 enormous payloads (200 KB) produce a message under 120 chars; unicode, RTL override, zero-width, U+2028/9 and NUL/BEL/ESC payloads never reach the message and never break single-line printability | `TestHostilePayloadsThroughParse` (7) | PASS |
| **R42 hostile exceptions through classification and through `complete`**: a `ClientError` with a secret in every field maps to a clean error that keeps the status but drops the provider's code and body; the request's own prompt is never echoed back; five exception types (incl. `UnicodeDecodeError` and `OSError`) all raise clean | `TestHostileExceptionsThroughClassification`, `TestHostileExceptionsThroughComplete` (33) | PASS |
| R42 the check itself: every raised error is swept on `str`, `repr`, `args`, `format_exception_only` **and** the full formatted chain, then asserted single-line, printable, stripped and ≤200 chars | `assert_clean`, used by every test above | PASS |
| **R42/A-k1 `__cause__` and `__context__` are both `None`** on everything the adapters raise — with a companion test demonstrating that `raise … from None` alone would *not* achieve this (it suppresses display but leaves the provider exception hanging off `__context__`, reachable by anything that walks the chain) | `TestNoTracebackChainAK1` (5) | PASS |
| R42 environment values never surface: five fake credentials planted in the real environment, then every startup and adapter failure path driven; variable *names* may appear, values never do | `TestEnvironmentValuesNeverSurface` (8) | PASS |
| R42 the class-name pattern must reject credential material | `test_r42_an_identifier_shaped_secret_is_also_rejected` | **XFAIL — BUG-9** |
| R42 `classify_failure` must sanitize its own `exception_name` | `test_r42_classify_failure_sanitizes_its_own_exception_name` | **XFAIL — BUG-10** |
| R43 resolution over an **injected** environ: 8 accepted forms (default, blank, whitespace-padded, all three names) and 9 rejected ones — each refused with a message listing the legal values, **not repeating the value supplied**, single-line and capped | `TestResolveProviderR43` (18) | PASS |
| R43 fail-fast at startup: a real provider with no `DRAFTSMITH_MODEL` (6 forms) names the variable; a missing SDK names the package and the extra; the failure carries no chained provider exception | `TestBuildLlmClientR43` (9) | PASS |
| R43 credential and region handling with a stubbed `boto3`: an empty credential chain fails naming credentials, a `NoRegionError` fails naming `AWS_REGION`, `AWS_REGION` is passed through to the session and the client carries it, and a blank region becomes `None` so the AWS chain decides | `TestBuildLlmClientR43` (7) | PASS |
| R43 Anthropic: a missing `ANTHROPIC_API_KEY` fails at startup naming the variable; a present one builds a client | `TestBuildLlmClientR43` (2) | PASS |
| R43 the default `environ` really is `os.environ`; and selecting `fixture` imports **no** adapter module and no SDK (checked in a subprocess) | `TestBuildLlmClientR43` (2) | PASS |
| **R43 entry point as a real subprocess**: a missing SDK, a missing model id and an unknown provider each exit **2**, print **exactly one** stderr line starting `draftsmith: `, print nothing on stdout, and show no traceback; a credential planted in the environment never appears in either stream; the unknown provider's value is not echoed | `TestEntryPointR43` (7) | PASS |
| R43 a startup failure binds no socket (the handler returns before `serve` is reached); A-k12's no-flags rule | `TestEntryPointR43` (2) | PASS |
| R43 `ProviderUnavailableError`/`ProviderConfigError` are **not** `LLMError` subclasses, so a construction failure cannot masquerade as a stage error and reach `complete`'s R2 contract | `TestProviderUnavailableIsNotAnLLMError` | PASS |
| **A-k6 demo client**: no credentials, deterministic, identical across instances, **stateless across interleaved sessions**, discloses itself in the first note and in `architecture.md`, echoes the chosen candidate from the prompt, degrades to the first candidate when the pinned line is missing (A-k7), offers an R12-legal candidate count, reads no environment, and raises `LLMResponseError` for an unknown tool | `TestDemoClientAK6` (10) | PASS |
| **T14 quickstart run end to end** through `create_app_from_env({})`: create → interview → SELECTION with both demo candidates → select → COMPLETE → generate → all three downloads; the demo disclosure reaches `architecture.md`; R46 byte-identity across two independent app+store instances; R39 headers survive the environment-built app | `TestQuickstartEndToEndT14` (6) | PASS |
| **R18 live replay, rewritten**: the stale increment-2 placeholder (which still `pytest.fail`ed "no live replay is wired") is replaced by a real replay of **all four scenarios** through `live_client_or_skip_reason()`, graded by `structural_failures` | `test_r18_live_replay_of_every_scenario` (4) | SKIP at the gate (by design) |
| R18 the gates, asserted in an ordinary run rather than only when open: the replay is `live_eval`-marked and covers four scenarios; `live_client_or_skip_reason` yields no client and a reason naming the flag; the **default provider is not treated as live** (so a "live" run cannot silently replay against the demo client); a misconfigured real provider skips with a reason naming `boto3` instead of erroring, and never echoes the supplied provider value; the flag is checked **before** provider resolution | `tests/evals/test_live_gate.py` (5 new) | PASS |
| R18 gate logic, marker registration, CI deselection, and the four subprocess checks (CI's filter selects zero live tests; unset flag and flag-without-credentials each skip with the documented reason; a hard-failing live test is invisible under the filter) | `TestGateLogic`, `TestMarkerAndCiPosture`, `TestGateThroughPytest` (19, unchanged) | PASS |
| **T14 IAM policy**: parses; is pure JSON with no comment keys (A-k13); `Version` current; every statement `Allow`; **grants exactly `["bedrock:InvokeModel"]`**; no wildcard action; the resource is a scoped `arn:aws:bedrock:…foundation-model/<id>` and specifically **not** `foundation-model/*`; the README documents scoping and inference profiles; the policy and the README name the same model | `TestIamPolicy` (9) | PASS |
| **T14 README quickstart, executed**: the block is exactly two commands needing no optional extra; the base dependencies contain neither SDK while the extras do; `python-hcl2` is in the `dev` extra (the S24 fix); `python -m draftsmith.web` really starts and announces `127.0.0.1:8000 (localhost only)`; the documented fail-fast line is reproduced **verbatim** with exit code 2; the uvicorn factory target exists and stays loopback; the configuration table matches the code | `TestReadmeQuickstart` (10) | PASS |
| T14 case study: the defect table has 12 rows matching "Twelve real defects" and the "12 pre-merge defects" figure; every row names a gate that found it; the two headline defects are traceable to my test reports; the AC count matches the spec's 15; the concurrency issue is recorded as a ruling, not padded into the defect count | `TestCaseStudyClaims` (6) | PASS |
| T14 case study's stated test count and "0 known bugs at release" | `TestCaseStudyClaims` (2) | **XFAIL — BUG-11** |
| R32/R43 the A-k9 replacement coverage: `web/provider.py` and `adapters/anthropic.py` are the **only** two modules in the whole package reading the environment; provider reads exactly the three documented variables; the adapter reads only its key variable; the entry point needs no exemption | `test_r32_r33_app_store.py::TestNoAmbientWiringR32` (4 new) | PASS |

## Bugs found

### BUG-9 — the R42 class-name guard accepts AWS credential material

**Where:** `draftsmith/adapters/__init__.py`, `safe_class_name` / `_CLASS_NAME`.
**Severity:** low — not reachable through any current path.

`safe_class_name` is the one place a provider-derived token is allowed into a
message, and it is guarded by `[A-Za-z_][A-Za-z0-9_]{0,47}\Z`. The module
docstring justifies that pattern like this:

> Credential material and payload fragments cannot satisfy it, which is the point.

That claim is false for exactly the shape AWS credentials take. An access key id
is 20 uppercase alphanumerics, which is a valid Python identifier:

```python
>>> safe_class_name(exc_named("AKIAIOSFODNN7EXAMPLE"))
'AKIAIOSFODNN7EXAMPLE'          # expected: 'ProviderError'
>>> safe_class_name(exc_named("ASIAY34FZKBOKMUTVV7A"))
'ASIAY34FZKBOKMUTVV7A'
>>> safe_class_name(exc_named("FwoGZXIvYXdzEBYaDEXAMPLESESSIONTOKEN"))
'FwoGZXIvYXdzEBYaDEXAMPLESESSIONTOKEN'
```

Nothing exploits this today: the input is `type(exc).__name__`, which comes from
the SDK's own class definitions rather than off the wire, and botocore models its
errors from a bundled service model. So this is a defence-in-depth defect, not a
live leak. It matters because A-k2 explicitly designed R42 so the property
"holds without anyone having to be careful", and increment 4's review (S25) made
R42 the sole guarantor of error-message content for the whole system. The one
belt-and-braces control in that design does not do what its docstring says.

Cheap fixes: require at least one lowercase character (no SDK exception class is
all-caps), cap the length nearer 40, or check the name against the SDK module's
actual attribute set.

Marked by
`TestAdapterMessageConstruction::test_r42_an_identifier_shaped_secret_is_also_rejected`
(strict xfail, 2 params). The complementary test for non-identifier secrets
passes, and a guard test asserts the identifier-shaped set is non-empty so the
split cannot go vacuous.

### BUG-10 — `classify_failure` interpolates its `exception_name` without sanitizing it

**Where:** `draftsmith/adapters/bedrock.py` and `draftsmith/adapters/anthropic.py`,
`classify_failure`.
**Severity:** low today; the reason to fix it is where the guarantee lives.

`classify_failure` is public, exported, documented as taking "only plain values
so it is testable without botocore" — and it passes `exception_name` straight
into `adapter_message` as the label. `safe_class_name` is applied **upstream**,
in `failure_shape`, so the sanitization protects the call site rather than the
function:

```python
>>> bedrock.classify_failure(
...     exception_name="Authorization: Bearer eyJ.secret.sig\nline2", status_code=500)
LLMTransportError('Authorization: Bearer eyJ.secret.sig line2: Bedrock throttled … (HTTP 500)')
```

The production path (`complete` → `failure_from_exception` → `failure_shape` →
`classify_failure`) is safe, and my tests confirm that. But R42's whole design
premise (A-k2) is that the property is structural rather than a matter of
discipline, and this is the one place it is a matter of discipline: any future
caller — a third adapter, a retry wrapper, a test helper — that hands
`classify_failure` a provider string gets it echoed verbatim into an `LLMError`
that R36 renders straight into an HTTP body. Applying the class-name guard inside
`classify_failure` is idempotent for the existing caller and makes the property
hold for every caller.

Marked by
`TestHostileExceptionsThroughClassification::test_r42_classify_failure_sanitizes_its_own_exception_name`
(strict xfail, both adapters). The production path has its own passing test.

### BUG-11 — the case study's "By the numbers" claims do not match the repository

**Where:** `docs/CASE-STUDY.md`, "By the numbers".
**Severity:** low, but it is a published artifact that invites verification.

Two verifiable claims are wrong as the branch stands:

| Claim | Repository |
| --- | --- |
| "**1,966 tests**, running offline and credential-free in under 20 seconds" | 2,375 collected; 2,359 pass in ~22 s |
| "65 commits across 5 increments and 5 PRs" | 70 commits before this report |
| "12 pre-merge defects, **0 known bugs at release**" | 12 defects is right; 0 known bugs is not — BUG-9 and BUG-10 are open |

The test-count drift is structural rather than careless: the case study was
written in `bbb118c`, before the final increment's test suite existed, so any
number it quotes is stale by construction the moment the tester finishes. The
"0 known bugs" line is the one that actually misleads — it is a release claim,
and it is false at the moment it would be published. The defect table itself is
accurate and I verified all twelve rows against my reports and the reviews.

Marked by `TestCaseStudyClaims::test_t14_the_stated_test_count_matches_the_repository`
and `::test_t14_the_zero_known_bugs_claim_holds` (strict xfails). The structural
claims — table row count, "Twelve", the 15 acceptance criteria, the
ruling-not-a-defect framing — all pass. See **S34** for the process fix.

## Spec ambiguities / notes for the pm-planner (continuing S1–S29)

**S30 — R43's enum lists `fixture` but never says what it selects, and the name
now misdescribes it (A-k6).** `fixture` used to mean "the offline test client";
it now selects `DemoLLMClient`, a shipped demo model that end users run from the
README's first command. Two consequences worth a ruling. (a) The *name*: a user
reading `DRAFTSMITH_PROVIDER=fixture` in the configuration table has no way to
know it means "canned local model that ignores your answers" — `demo` would say
it. (b) The *contract*: R43 should state what `fixture` provides, because the
demo client has product-visible behaviour (it discloses itself in the transcript
and in `architecture.md`, it always proposes the same two candidates, and it
force-completes after three questions). None of that is in the spec today, so
none of it is protected from a well-meaning simplification. The implementation
itself is good and I found no defect in it.

**S31 — the process has no rule for a coder needing to change a tester's test,
and increment 5 needed one (A-k9).** My verdict above is that the edit was
correct in direction, over-broad by one module, and properly disclosed. But it
worked out because the coder happened to explain itself well, not because the
process required anything. A rule costs one sentence and removes the ambiguity:
*a coder may not edit a tester's assertions; when a spec change makes a test's
premise false, the coder narrows the smallest possible scope, leaves the
assertions untouched, and flags it — and the tester re-derives the lost coverage
in the next increment.* That is exactly what happened here; writing it down makes
it repeatable rather than lucky. A second clause is worth adding: **a scan
implemented as a text grep should be narrowed by fixing the grep, not by
exempting files** — that is the specific trap this instance fell into, and it
cost coverage of the module most likely to grow the very thing being scanned for.

**S32 — R42 says "adapter exception messages are sanitized" without saying
*where* the sanitization is applied, and BUG-10 is what that ambiguity buys.**
The implementation sanitizes at one call site (`failure_shape`) rather than at
the boundary of the function that builds the message. Both readings satisfy R42
as written; only one of them survives a new caller. Since increment 4's review
made R42 load-bearing for the entire error surface (S25), the requirement should
say the guarantee is a property of the message-building boundary — i.e. every
function that can produce an adapter message sanitizes its own inputs — rather
than a property of the current call graph. That single clause would have made
BUG-10 unwritable.

**S33 — R18 is wired but has never been executed, and nothing in the spec says
so.** AC14 proves the *gate* (the marker, the flag, the credential check, the
provider check) and my tests now prove it five ways. What no test proves — and
what cannot be proven from this environment — is that `converse` and
`messages.create` actually accept the argument shapes `build_request` produces.
The coder is candid about this in the PR's "Seams" section: "no provider call has
ever been made from this repo". The spec presents R40/R41 as satisfied, which is
true of everything testable offline and untrue of the wire contract. Recommend
one line in R18 or the release notes: *the first live run is the first real
exercise of the provider request shapes; treat an initial live failure as
expected integration work, not a regression.* Without that, the first person to
set `DRAFTSMITH_LIVE_EVALS=1` will reasonably read a failure as a defect
introduced later.

**S34 — release documentation is finalized before the final test increment, so
its numbers are stale by construction (BUG-11's root cause).** `docs/CASE-STUDY.md`
was committed in the same increment whose test suite had not yet been written.
Any headline count it quotes is wrong the moment I finish, and "0 known bugs at
release" is a claim only the tester and reviewer can make. Two options, either
fine: derive the numbers at publish time from the repository (a small script, or
the coverage table's totals), or sequence the doc's "By the numbers" and
"known bugs" sections after the final test report. What should not survive is a
published document whose most checkable claims fail the check — a reader who
verifies one number and finds it wrong discounts the rest, including the parts
that are carefully true.

## Notes on things I deliberately did not assert

- **Any real provider call.** No credentials exist here and none should; the
  adapters are exercised entirely through injected transports and canned dicts.
  That is R41's design and AC13's method, and S33 records what it leaves unproven.
- **`pip install` in a fresh virtualenv.** The README's install line is checked
  by resolving the dependency metadata (base install pulls neither SDK; `dev`
  pulls `python-hcl2`) rather than by building a venv inside the suite, which
  would need the network. The *serving* half of the quickstart is genuinely run.
- **Golden error strings.** Adapter messages are asserted by structure (label,
  summary from a module constant, optional status) and by what they must *not*
  contain. Pinning them verbatim would make every wording improvement a test
  failure while catching nothing the sentinel sweep misses.

## How to run

```
pip install -e ".[dev]"                    # now includes python-hcl2 (S24 fix)
python3 -m pytest -q                       # 2,359 pass offline, no credentials, no SDKs
python3 -m pytest tests/test_r40_r41_adapters.py tests/test_r42_sanitization.py -q
python3 -m pytest tests/test_r43_provider_wiring.py tests/test_t14_docs.py -q
python3 -m pytest tests/evals/test_live_gate.py -q -rs   # the R18 gates, all closed
python3 -m pytest -q -rxs                  # BUG-9/10/11 reasons and the ten skips
```
