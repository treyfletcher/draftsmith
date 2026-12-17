# Test report — feature/ds-i1, increment 1a (LLM layer, R1–R6)

Tester: tester-agent
Date: 2026-08-28
Scope: R1–R6 (the `llm` subpackage) and the T1 scaffold. R7+ (core models,
engine, stages, pricing, deliverables, web, adapters) do not exist yet on this
branch and were not tested; their absence is not reported as a failure. This is
the repo's first test suite, so it also establishes the `tests/` conventions.

## Result summary

- **253 tests — 226 passed, 0 failed, 27 xfailed** (all `strict=True` bug
  markers: 24 × BUG-1, 1 × BUG-2, 2 × BUG-3). ruff clean; `python3 -m mypy`
  clean (7 source files).
- Statement coverage of `draftsmith/`: **99%** (the single uncovered line is
  `structured.py`'s deliberately unreachable post-loop `AssertionError`).
- Suite runs fully offline with `boto3` and `anthropic` absent and every
  credential variable scrubbed (session-scoped `conftest` fixture mirroring
  CI's `env -u`), verified in-suite plus a subprocess import-purity check.
- Three bugs found, all in fail-closed/sanitization contracts rather than the
  happy path; each has a strict-xfail repro so it flips to a failure the moment
  it is fixed.

## Coverage table

| Requirement | Tests | Result |
| --- | --- | --- |
| R1 frozen models; rebinding blocked; caller lists copied at validation | `test_r1_contract.py::TestFrozenModels` (4 tests) | PASS |
| R1 required vs optional fields (`LLMRequest`, `ToolSpec`, `ToolCall`, `LLMResponse`, `Message`); `DEFAULT_MAX_TOKENS` (A-d7) | `TestRequiredAndOptionalFields` (8 tests) | PASS |
| R1 role literal accepts exactly `user`/`assistant`, rejects 7 others | `TestRoleLiteral` (9 tests) | PASS |
| R1 `tool_choice` names a tool; is a plain string, not a provider encoding | `TestToolChoice` (3 tests) | PASS (see S2) |
| R1 unknown/extra fields — the models' actual policy (`extra='ignore'`) | `TestExtraFieldPolicy` (4 tests) | PASS (see S1) |
| R1 protocol: exactly one method, `complete(LLMRequest) -> LLMResponse`, fixture satisfies it | `TestProtocol` (3 tests) | PASS |
| R1 no provider SDK type/import in `llm/client.py` (AST over imports **and** every annotation); module imports nothing from draftsmith | `TestNoProviderSdkTypes` (3 tests) | PASS |
| R2 subclass relationships, sibling independence, exactly four classes, message storage, generic catch | `test_r2_errors.py::TestTaxonomyShape` (7 tests) | PASS |
| R2 retryable flags pinned Transport=True / Auth=False / Response=True, on class and instance; base defaults False; real bools | `TestRetryableFlags` (6 tests) | PASS |
| R2 single-line messages from multi-line input (`\n`, `\r`, `\f`, `\v`, NEL, U+2029 × 4 classes) | `TestSingleLineMessages` | **XFAIL — BUG-1** |
| R2 downstream mitigation: `_sanitize` flattens a multi-line client message before it reaches a `StageError` | `test_r2_multiline_message_is_contained_downstream` | PASS |
| R3 built `ToolSpec.input_schema == output_model.model_json_schema()`; snake_case naming matrix (A-d6); docstring description + fallback; spec stability | `test_r3_structured.py::TestToolSpecConstruction` (9 tests) | PASS |
| R3 request forces the tool (`tools=[spec]`, `tool_choice=spec.name`) and carries the caller's parts | `TestRequestShape` (2 tests) | PASS |
| R3 happy path: valid single call returns the model; defaults applied; text alongside allowed | `TestHappyPath` (4 tests) | PASS |
| R3 validation failures: missing call, wrong name, >1 call, right+wrong mix, schema-invalid payload, model-validator failure, empty list | `TestValidationFailures` (8 tests) | PASS |
| R3 repair success path; AC1 mechanics with an XOR stand-in for R9 | `TestRecoveryAfterOneFailure` (2 tests) | PASS |
| R4 exactly one repair attempt; no third even when more script is available | `test_r4_repair.py::TestExactlyOneRepairAttempt` (3 tests) | PASS |
| R4 repair request identical in system prompt, tool spec, `tool_choice`, `max_tokens`; original messages preserved then assistant+user appended | `TestRepairRequestIsOtherwiseIdentical` (5 tests) | PASS |
| R4/A-d8 failing assistant turn echoed: text, sorted-JSON tool calls, `(no content)`, whitespace-only fallthrough | `TestAssistantEcho` (4 tests) | PASS |
| R4 template shape: header, `Problems:` block position, instruction sentence with whitespace normalized (A-d2), full ordered template, `repair_prompt` helper | `TestTemplateShape` (5 tests) | PASS |
| R4 problem lines: `<dotted.loc>: <msg>`, nested dotted loc, multiple errors in order, A-d3 `<root>` rendering, the single pinned tool-call-shape line (3 shapes), no payload echo, empty-error fallback | `TestProblemLines` (9 tests) | PASS |
| R5 repair-also-fails → `StageError(stage, detail, retryable=True)`, single-line detail, names tool and problem, never a partial object, stage label carried | `test_r5_fail_closed.py::TestRepairAlsoFails` (6 tests) | PASS |
| R5 client-error wrapping: Transport/Response → retryable True, Auth → False; error on the repair attempt; capped single-line detail; base `LLMError` → False; non-`LLMError` propagates | `TestClientErrorWrapping` (9 tests) | PASS |
| R5/A9 client errors do not consume the repair budget (exactly one provider call, script entry unspent) | `test_a9_client_error_does_not_consume_the_repair_budget` (3 params) | PASS |
| R5/A9 per-call independent repair budgets; a failed call does not poison the next; repair turns do not leak forward | `TestIndependentRepairBudgets` (3 tests) | PASS |
| R5 mutates nothing: `RequestParts`, the caller's message list, the caller instance, the output model | `TestNoMutation` (4 tests) | PASS |
| R5/A-d1 `core.errors.StageError` is the same class object; `except`/`isinstance` work via either path | `TestStageErrorReExport` (3 tests) | PASS (see S4) |
| R6 sequencing, empty/default construction, `add`, `remaining`, script copy, protocol satisfaction | `test_r6_fixture_client.py::TestSequencing` (7 tests) | PASS |
| R6 exception entries raised, call still recorded, script continues afterwards | `TestErrorEntries` (4 tests) | PASS |
| R6 recording fidelity (full request incl. system/tools/tool_choice/max_tokens/messages), ordering, immutable snapshots | `TestCallRecording` (3 tests) | PASS |
| R6 `on_call` hook: per-request, before an error entry, before exhaustion, exceptions propagate | `TestOnCallHook` (4 tests) | PASS |
| R6 exhaustion → `AssertionError` naming the call index; not an `LLMError` | `TestExhaustion` (3 tests) | PASS (see S5) |
| R6 `tool_response`: valid single-call response, name matches `tool_name_for`, model instances, payload override, name override, text/stop_reason, unvalidated payloads, defaults, mapping copied | `TestToolResponseHelper` (9 tests) | PASS |
| R44 import boundaries (per-subpackage rules covering future packages), `llm` isolation, nothing imports `web`/`adapters`, SDK confinement, `llm` depends only on stdlib+pydantic | `test_boundaries_and_posture.py::TestImportBoundariesR44` (11 tests) | PASS (see S4) |
| R45 offline posture: credentials unset in-suite, optional SDKs absent, subprocess import pulls in no SDK/HTTP client, no socket/http imports | `TestOfflinePosture` (5 tests) | PASS |
| R45/R18/T1 CI posture: `env -u` for all six AWS vars **and** `ANTHROPIC_API_KEY`, scrub wraps pytest, `live_eval` deselected, ruff+mypy+coverage on 3.11/3.12, marker registered, extras declared | `TestCiPosture` (11 tests) | PASS |
| Security: sanitizer matrix (8 control chars), length cap, hostile tool names / payload values / response text / transport text never reaching a detail | `test_security_probes.py` (11 tests) | PASS |
| Security: repair-template forging via a validator message | `test_validator_message_newlines_cannot_forge_template_structure` | **XFAIL — BUG-2** |
| Security: large payloads (500 KB value, 200-error model, 1 MB blob) stay capped and single-line | `TestLargePayloads` (3 tests) | PASS |
| Security: deep nesting ≤500 fails closed; ≥2000 fails closed | `TestDeeplyNestedPayloads` | PASS / **XFAIL — BUG-3** |

## Bugs found

### BUG-1 — `LLMError` does not enforce R2's single-line message contract

- Severity: low-medium (contract violation; contained downstream today, but
  R2 is pinned and adapters land in increment 5).
- Where: `draftsmith/llm/client.py::LLMError.__init__` stores `message`
  verbatim; no flattening.
- Repro:
  ```python
  from draftsmith.llm.client import LLMTransportError
  e = LLMTransportError("upstream said:\nHTTP 500\nbody")
  assert "\n" not in e.message   # fails
  ```
- Expected (R2): "the error taxonomy, all single-line-message exceptions".
  R42 additionally pins that adapter messages are sanitized single lines — with
  no enforcement in the base class, that becomes a per-adapter discipline
  problem exactly where provider text is most likely to be multi-line.
- Mitigation in place (tested, passing): `StructuredCaller._sanitize` flattens
  and caps the text before it becomes a `StageError.detail`, so nothing
  multi-line reaches the HTTP layer through the current path.
- Suggested fix (coder's call): flatten in `LLMError.__init__` (replace
  non-printables with spaces, as `_sanitize` already does), or state in R2 that
  the contract binds adapters only and assert it in the adapter tests.
- Test: `tests/test_r2_errors.py::TestSingleLineMessages::test_r2_multiline_input_is_flattened`
  (`xfail(strict=True)`, 24 params = 4 classes × 6 separators).

### BUG-2 — repair-template problem lines are inserted unsanitized, so a validator message can forge template structure

- Severity: low-medium (R4 pins the template; the forged text reaches the
  provider only, not an HTTP response or deliverable).
- Where: `draftsmith/llm/structured.py::_problem_lines` → `repair_prompt`.
  Problem lines come from pydantic `msg` values and are interpolated straight
  into the `- ` bullet block with no flattening.
- Repro (offline):
  ```python
  class Hostile(BaseModel):
      x: int = 0
      @model_validator(mode="after")
      def _boom(self):
          raise ValueError("bad\n- forged problem\nProblems:\n- another forged")
  # the repair turn then contains three "- " bullets and two "Problems:" sections
  ```
- Why it matters: `include_input=False` keeps *payload values* out, but a
  custom validator message is free text, and stage models are about to grow
  several (R9's XOR, R12's id rules, R13's echo check). Any validator that
  interpolates a model-supplied value into its message — e.g.
  `raise ValueError(f"unknown candidate {value}")` — hands the model a channel
  to inject bullets and a second `Problems:` header into the very prompt asking
  it to correct itself. That is prompt injection into our own repair loop and
  it breaks R4's pinned shape.
- Suggested fix: run each problem line through the existing `_sanitize` (or a
  newline-only flattener) inside `_problem_lines`; one line of code, and the
  `StageError` path already proves the technique.
- Test: `tests/test_security_probes.py::TestRepairTemplateIntegrity::test_validator_message_newlines_cannot_forge_template_structure`
  (`xfail(strict=True)`). Related passing tests confirm hostile *tool names*
  and *payload values* cannot forge lines today.

### BUG-3 — a deeply nested tool-call payload escapes as `RecursionError` instead of failing closed

- Severity: medium (R5 fail-closed violation on untrusted provider input; same
  class as spend-sentinel's BUG-1/BUG-2).
- Where: `draftsmith/llm/structured.py::_assistant_echo` line 228 —
  `json.dumps(...)` over the model's raw tool-call input. At ~1000+ nesting
  levels CPython's encoder raises `RecursionError`, which nothing catches, so
  it escapes `StructuredCaller.call()`.
- Repro (offline):
  ```python
  deep = cur = {}
  for _ in range(2000):
      cur["n"] = {}; cur = cur["n"]
  entry = LLMResponse(tool_calls=[ToolCall(name="echo", input={"deep": deep})])
  StructuredCaller("INTERVIEW").call(FixtureLLMClient([entry, entry]),
                                     RequestParts(system="s"), Echo)
  # -> RecursionError propagates; no StageError, no fail-closed guarantee
  ```
  Threshold measured: depth 500 fails closed correctly; depth 1000+ escapes.
- Expected (R5): "`StructuredCaller` never returns a partially valid object"
  and every failure becomes a `StageError`; R36 then maps it to a 502 with a
  sanitized message. An escaping `RecursionError` would surface as an
  unhandled 500 with a traceback once the web layer lands (R35 forbids stack
  traces in responses), and the engine's commit-on-success rollback (R16/R37)
  is written around `StageError`, not arbitrary exceptions.
- Note: pydantic's own validation of the deep payload fails closed correctly —
  only the echo step crashes, i.e. the failure is in the *repair* path, which
  is exactly where hostile payloads land.
- Suggested fix: guard `_assistant_echo`'s `json.dumps` (catch
  `(RecursionError, TypeError, ValueError)` → fall back to `"(no content)"` or
  a truncated placeholder), and/or catch `RecursionError` around the validation
  step in `call()` and convert it to a validation failure.
- Test: `tests/test_security_probes.py::TestDeeplyNestedPayloads::test_deep_nesting_fails_closed_not_with_recursionerror`
  (`xfail(strict=True)`, depths 2000 and 20 000). A companion passing test pins
  that no partial object is ever produced regardless of exception type.

## Spec ambiguities / notes for the pm-planner

- **S1 (R1 extra-field policy unspecified)**: the models set only
  `frozen=True`, so pydantic's default `extra="ignore"` applies — a provider
  payload with unknown keys is silently accepted and the keys dropped. The
  spec never states whether the wire models should be strict. Ignoring is the
  tolerant choice for provider drift and matches spend-sentinel's plan-parsing
  posture, but it is a decision worth writing down, especially since `ToolCall.input`
  is deliberately raw anyway. Tested as implemented.
- **S2 (R1 `tool_choice` cross-validation)**: R1 says `tool_choice` names "one
  required tool", but `LLMRequest` does not validate that the name appears in
  `tools`. `StructuredCaller` always builds both together so the invariant
  holds in practice; a future adapter or hand-built request could violate it
  silently. Either a model validator or a sentence saying the invariant is the
  caller's responsibility would close it.
- **S3 (R1 vs A-d9 immutability depth)**: the models are frozen, but because
  R1 pins `list[...]`, list *contents* stay mutable
  (`request.messages.append(...)` succeeds). "Frozen" therefore means
  "attributes cannot be rebound", not "value is immutable". If deep
  immutability was intended, R1 needs `tuple[...]`; the coder correctly took
  the pinned text over the stronger guarantee.
- **S4 (R5 vs R44 — A-d1, awaiting the reviewer's ruling)**: R5 says
  `StageError` is "defined in `core/errors.py`" while R44 pins that `llm`
  imports no other draftsmith subpackage; `llm/structured.py` must raise it.
  The coder defines the class in `llm/structured.py` and re-exports it from
  `core/errors.py`. My tests assert what is implemented **and** what both
  requirements care about: `core.errors.StageError is structured.StageError`
  (identity, so `except`/`isinstance` are path-independent) and the literal
  R44 rule for `llm`. If the reviewer rules for the literal R5 reading instead,
  exactly two tests change — `test_a_d1_core_errors_reexports_the_same_class_object`
  keeps passing (identity still holds if `llm` imports the class), and
  `test_r44_llm_imports_no_other_draftsmith_subpackage` needs a documented
  `llm → core.errors` carve-out in `ALLOWED_IMPORTS`. Whichever way it goes,
  the spec text should be amended so the two requirements stop contradicting.
- **S5 (R6 `remaining` after overrun)**: `FixtureLLMClient.remaining` is
  `len(script) - len(calls)`, so a call past the end (which raises
  `AssertionError` as R6 requires) leaves it at `-1`. Harmless test-only
  cosmetics; pinned as implemented so a future change is deliberate.
- **S6 (R4 problem-line provenance)**: R4 specifies the format of problem
  lines but not their *trust level*. Given BUG-2, a sentence stating that
  problem lines are sanitized single lines (like `StageError.detail`) would
  make the requirement self-enforcing.

## Untestable in this increment

- AC1 and AC3 in full: they name `InterviewTurn`, which arrives with R9 in the
  next increment. AC1's *mechanics* (two requests, repair content, XOR-style
  `<root>` problem line) are covered today via a stand-in model in
  `tests/conftest.py::TurnLike`, so wiring the real model in later is a
  one-line substitution.
- AC2, AC4–AC15: they depend on the engine, stages, pricing, deliverables, or
  web layers (R7+), none of which exist on this branch.
- R40–R43 adapter behavior and R42 message sanitization at the adapter level:
  increment 5. BUG-1 is the piece of that surface already visible today.

## Test-suite conventions established

- `tests/` is a package (`__init__.py`) so modules can share helpers via
  `from .conftest import ...`.
- `tests/conftest.py` holds: the session-scoped credential scrub (R45), sample
  output models (`Echo`, `TurnLike`, `Multi`) standing in for stage models
  until R9 lands, and helpers (`raw_response`, `last_user_message`,
  `normalize_ws` for A-d2 whitespace tolerance).
- One module per requirement (`test_r1_contract.py` … `test_r6_fixture_client.py`),
  plus `test_boundaries_and_posture.py` (R44/R45/CI) and
  `test_security_probes.py`. Test names carry the requirement id so the mapping
  is greppable.
- Bugs are strict xfails naming this report, never weakened assertions.

## How to run

```bash
cd /home/claude/draftsmith
python3 -m pytest                    # 226 passed, 27 xfailed
python3 -m pytest --cov=draftsmith   # 99% statement coverage
ruff check .                         # clean
python3 -m mypy                      # clean
```
