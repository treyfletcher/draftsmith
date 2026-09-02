# PR: draftsmith increment 1a — scaffold + LLM layer (R1–R6)

Branch: `feature/ds-i1` → `main`
Spec: `docs/specs/draftsmith-v1.md` (APPROVED); plan: `docs/PLAN.md`

## Summary

First half of increment 1 per the owner's split: the T1 scaffold plus the whole
LLM layer (T2, T3) — the provider-agnostic contract, the error taxonomy, the
structured caller with its pinned repair retry and fail-closed `StageError`,
and the deterministic offline fixture client. Handed to the tester before
R7–R16 (core models, stages, engine), which is the next assignment. **No**
stages, engine, pricing, deliverables, web, or real Bedrock/Anthropic adapters
are built here.

## Requirements coverage

| Req | Where | Notes |
| --- | --- | --- |
| R1 | `draftsmith/llm/client.py` — `LLMClient` Protocol, `Message`, `ToolSpec`, `LLMRequest`, `ToolCall`, `LLMResponse` | Single method `complete(request: LLMRequest) -> LLMResponse`; all models frozen pydantic; no provider SDK type in any signature. `ToolCall.input` is deliberately raw/unvalidated so a bad payload becomes a repairable validation failure rather than an adapter crash. |
| R2 | `llm/client.py` — `LLMError`, `LLMTransportError`, `LLMAuthError`, `LLMResponseError` | Single-line messages; `retryable` True/False/True respectively, carried into `StageError` and (later) the HTTP layer. |
| R3 | `llm/structured.py` — `tool_name_for`, `tool_spec_for`, `StructuredCaller.call` | Tool spec built from `output_model.model_json_schema()`, forced via `tool_choice`; accepts only exactly one tool call of that name whose input validates. Missing / extra / wrong-name / schema-invalid all count as validation failure. |
| R4 | `llm/structured.py` — `repair_prompt`, `_problem_lines`, `_assistant_echo` | Exactly one repair attempt per `call()`: the failing assistant turn is appended, then the pinned user template. Problem lines are `<dotted.loc>: <msg>` per pydantic error, or the single `expected exactly one <tool_name> tool call`. The repair request is otherwise identical (same system prompt, tool spec, `tool_choice`) — asserted in the smoke run. |
| R5 | `llm/structured.py` — `StageError`, `StructuredCaller._complete`; re-export in `draftsmith/core/errors.py` | Second validation failure → `StageError(stage, detail, retryable=True)`. `LLMTransportError`/`LLMResponseError` → `retryable=True`; `LLMAuthError` → `retryable=False`; both abort immediately without spending the repair budget (A9). Details are sanitized single lines with no payload echo (R36). The caller holds no session state and does not mutate its `RequestParts`. |
| R6 | `draftsmith/llm/fixture.py` — `FixtureLLMClient`, `tool_response` | Ordered script of `LLMResponse | LLMError`, sequential returns, exception entries raised, `self.calls` recording, optional `on_call`, `AssertionError` on exhaustion; `tool_response(Model, {...})` builds a valid response in one line (also accepts a model instance) and never validates the payload, so scenarios can script invalid ones. |
| T1 | `pyproject.toml`, `.gitignore`, `.github/workflows/ci.yml` | hatchling; pinned `pydantic`/`fastapi`/`uvicorn` (the latter two declared, unused until the web increment); `[aws]`/`[anthropic]` extras declared and imported nowhere; dev deps pytest/pytest-cov/ruff/mypy/httpx; ruff + strict mypy matching spend-sentinel; `live_eval` marker registered; CI runs ruff, mypy, and pytest+coverage on 3.11/3.12 with every `AWS_*` var **and** `ANTHROPIC_API_KEY` unset and `live_eval` deselected (R45/R18), plus a `continue-on-error` placeholder for the terraform job (R30). |

## Assumptions (flagged)

- **A-d1 (R5 vs R44 — the one real spec conflict, please review)**: R5 says
  `StageError` is "defined in `core/errors.py`", while R44 pins that the `llm`
  subpackage "imports no other draftsmith subpackage" — and
  `llm/structured.py` must *raise* `StageError`. Resolution: the class is
  defined in `llm/structured.py` (the only module that raises it) and
  **re-exported** from `draftsmith/core/errors.py`, which stays the import
  path the spec and the rest of the package use. Both paths yield the same
  class object, so `isinstance`/`except` are unaffected, and the AST
  import-boundary test can assert R44 literally. If the reviewer prefers the
  literal R5 reading instead, the R44 test needs an `llm → core.errors`
  carve-out — that is the trade, and I took the one that keeps the pinned
  *test* honest.
- **A-d2 (repair template whitespace)**: R4 wraps "…that satisfies its / input
  schema." across two lines and says whitespace may vary. Emitted as one
  unwrapped sentence. **Tester: normalize whitespace when asserting AC1's
  "literal instruction sentence"** — a substring check against the
  document's wrapped form would fail.
- **A-d3 (whole-model validator loc)**: a pydantic *model* validator (e.g. R9's
  XOR) reports an empty `loc`, which has no dotted path; it renders as
  `<root>: Value error, <message>`, keeping R4's `<dotted.loc>: <msg>` shape.
- **A-d4 (`StructuredCaller` construction)**: R3 pins `call(client,
  request_parts, output_model)` — three parameters — while R5's `StageError`
  needs a stage, so the stage is a constructor argument
  (`StructuredCaller("INTERVIEW")`), one instance per stage, reused across
  turns. It is typed `str` so next increment's `StageId` string enum passes
  directly without `llm` importing `core`.
- **A-d5 (`request_parts` type)**: the spec names the parameter but not a type;
  defined as a frozen `RequestParts(system, messages, max_tokens)` in
  `structured.py` — the caller-supplied half of an `LLMRequest`, with the
  tool spec and `tool_choice` supplied by `StructuredCaller`.
- **A-d6 (tool naming)**: the tool name is the output model's class name in
  snake_case (`InterviewTurn` → `interview_turn`), derived by the single
  shared `tool_name_for` used by both the caller and the fixture helper, so
  prompts, scripts, and assertions never disagree. Tool description comes from
  the model docstring (via the JSON schema), falling back to
  `Return the <name> payload.`
- **A-d7 (`max_tokens`)**: R1 lists the field but no value; `DEFAULT_MAX_TOKENS
  = 4096` in `llm/client.py`, overridable per call through `RequestParts`.
- **A-d8 (failing assistant turn content)**: R4 says the failing assistant turn
  is appended but not what it contains; it is the response text when non-empty,
  else a `sort_keys=True` JSON rendering of the tool calls the model made
  (deterministic), else `(no content)`. This text goes back to the provider
  only — it never reaches an HTTP response or a deliverable.
- **A-d9 (list vs tuple fields)**: R1 pins `list[...]` for messages/tools/tool
  calls, so the frozen models use lists (attribute rebinding is blocked;
  list *contents* remain technically mutable). Deviating to tuples would
  contradict the pinned text.

## What the tester should know

- Public surface: `draftsmith.llm.client` (`LLMClient`, `LLMRequest`,
  `LLMResponse`, `Message`, `ToolSpec`, `ToolCall`, the four error classes,
  `DEFAULT_MAX_TOKENS`); `draftsmith.llm.structured` (`StructuredCaller`,
  `RequestParts`, `StageError`, `repair_prompt`, `tool_spec_for`,
  `tool_name_for`, `MAX_DETAIL_CHARS`); `draftsmith.llm.fixture`
  (`FixtureLLMClient`, `tool_response`); `draftsmith.core.errors.StageError`.
- There is no `InterviewTurn` yet (R9 lands with the next increment) — the
  smoke run used a local stand-in. AC1/AC3 become assertable then; AC1's
  *mechanics* (2 requests, repair content) are already exercisable with any
  pydantic model.
- `pytest` currently collects nothing (exit code 5) because tests are the
  tester's; CI's test step goes green as soon as the suite lands.

## How to run

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check .            # clean
.venv/bin/python -m mypy          # clean (strict, 7 files)
```

Verified by hand against a scripted `FixtureLLMClient`: happy path (one call,
forced `tool_choice`, schema and description derived from the model);
validation failure → repair → success (exactly 2 requests, assistant echo then
the pinned template, repair request otherwise identical); missing / wrong-name
/ extra tool call each producing the pinned `expected exactly one
interview_turn tool call` line; repair-also-fails → `StageError(retryable=True)`
after exactly 2 calls with a single-line detail; `LLMTransportError` and
`LLMResponseError` → `StageError(retryable=True)` and `LLMAuthError` →
`retryable=False`, each after exactly 1 call (repair budget unspent);
independent repair budgets across two `call()` invocations; fixture recording,
`on_call`, instance payloads, and script-exhaustion `AssertionError`; no
mutation of the supplied `RequestParts`; and an AST walk confirming the R44
boundaries (`llm` → `llm` only, `core` → `llm`).

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01B5czSz3uY2q2uiiJiCC3iT

---

# Increment 1b — stages & engine (R7–R16)

Built on branch `ds-stages` (worktree) off `feature/ds-i1`, to merge into it.

## Summary

The rest of increment 1: the domain models for every stage output, the four
prompt-building stages with their templates as package data, and the engine
that drives the state machine with commit-on-success semantics. Pricing,
deliverables, web, and the real adapters remain untouched. The prompt
vocabulary the DESIGN stage enumerates is wired to a temporary constant module
behind a typed seam, because the pricing snapshot lands in increment 3.

## Requirements coverage

| Req | Where | Notes |
| --- | --- | --- |
| R7 | `core/models.py::StageId`; `core/engine.py::LEGAL_TRANSITIONS`, `Engine._transition`, `IllegalTransitionError` | Closed enum; exactly the four legal transitions; anything else raises `IllegalTransitionError(RuntimeError)` — a programming error, explicitly **not** a `StageError`, so it can never be mapped to a retryable 502. |
| R8 | `stages/prompts/*.md` (package data), `stages/base.py::load_template`/`render_prompt`, `stages/design.py`, `stages/interview.py` | `string.Template` substitution only — no timestamps, randomness, or dict-order dependence. The DESIGN prompt enumerates the closed kind list plus instance types, EBS volume types, RDS `engine:class` pairs, LB types and regions, all sorted by `DesignVocabulary`; the INTERVIEW prompt instructs the model to establish exactly one region from that list. Verified byte-identical across two runs, and the four `.md` files ship in the built wheel. |
| R9 | `core/models.py::InterviewTurn` | Fields exactly as pinned; the XOR validator rejects both violation directions (including a whitespace-only question), so they take the R4 repair path. |
| R10 | `core/models.py::RequirementsSpec`; `core/engine.py::_advance_interview`; `stages/interview.py::request_parts` | Notes and assumptions extend in turn order with duplicates preserved; the full transcript (user + assistant) is replayed on every interview call. |
| R11 | `core/engine.py::MAX_INTERVIEW_TURNS`, `FORCED_COMPLETE_ASSUMPTION`, `_advance_interview` | Cap of 8 turns counting the opening turn (A8). On the 8th incomplete turn the question is discarded, notes/assumptions kept, `forced_complete` set, the exact assumption string appended, and the session moves to CANDIDATES — with no confirmation call to the model. |
| R12 | `core/models.py::CandidateOption`, `CandidateSet` | 2–3 options (`min_length`/`max_length`), the pinned id regex, ≥1 tradeoff each, and a validator rejecting duplicate ids. |
| R13 | `core/engine.py::select_candidate`, `UnknownCandidateError`; `stages/selection.py::selection_model_for` | The id is checked against the stored set **before** any LLM call (verified: zero calls on the unknown-id path). The echo check is bound into a per-call `Selection` subclass, so a mismatch is a validation failure that repairs like any other. |
| R14 | `core/models.py::ComponentKind` + the ten component models + `ArchitectureComponent` | Discriminated union on `kind`; each kind carries exactly the pinned sizing fields with their bounds/literals/defaults; `extra="forbid"` makes stray sizing fields fail; `name` is non-empty ≤100 chars of free text kept verbatim (sanitization is a render-time concern, R26/R28). |
| R15 | `core/models.py::PillarReview`, `WellArchitectedReview`, `FinalDesign` | All five pillars required, declared in the R25 render order; ≥1 component; `region` free-form at model time (R24 handles it at cost time). |
| R16 | `core/engine.py` — every entry point | Each entry point deep-copies the session, mutates only the copy, and returns it; the caller swaps on success. Verified structurally: a mid-chain CANDIDATES failure leaves the passed session's `model_dump_json()` byte-identical (interview completion rolled back too), and the identical request replays successfully afterwards. |

## The increment-3 snapshot seam (please read before increment 3)

R8's DESIGN enumerations must come from the pricing snapshot, which does not
exist yet. The seam:

- **Type**: `core.models.DesignVocabulary` — `regions`, `ec2_instance_types`,
  `ebs_volume_types`, `rds_engine_classes` (`"postgres:db.t3.medium"` form),
  `lb_types`. It sorts and de-duplicates on construction, so prompt bytes are
  stable no matter how a source assembles the lists.
- **Today's source**: `stages/vocabulary.py::placeholder_vocabulary()` —
  clearly marked temporary, values mirroring spend-sentinel's snapshot tables.
- **Increment-3 change**: build a `DesignVocabulary` from
  `SnapshotPricingSource` and pass it to `DefaultStageProvider(vocabulary=...)`.
  No stage changes. Note R44 forbids `stages` importing `pricing`, so the
  vocabulary must be built by the layer that owns both (the web wiring, R32) —
  not inside a stage.

## Assumptions (flagged)

- **A-e1 (R44 vs core→stages — structural, like A-d1)**: the engine must run
  stages, but R44 pins `core → llm` only. So the `Stage` protocol is defined
  in `core/models.py` (re-exported by `stages/base.py`, the import path stages
  use) and the engine receives stages through its own `StageProvider`
  protocol, implemented by `stages/provider.py::DefaultStageProvider`. Neither
  subpackage imports the other; verified by an AST walk.
- **A-e2 (opening turn has no user message)**: `POST /api/sessions` runs an
  interview turn before any user input (A3), but providers require ≥1 message.
  The interview stage sends a fixed synthetic user turn
  (`"Begin the interview."`) **only** when the transcript is empty, and it is
  never stored in the session, so the transcript the user sees and R35 returns
  stays exactly the real exchange.
- **A-e3 (`RequirementsSpec.region` was unpopulatable) — RESOLVED by owner**:
  the spec was amended (2026-08-28, commit `ca11598`): `InterviewTurn` gains
  `region: str | None = None`, and the engine accumulates last-non-null-wins.
  Implemented — see "Region amendment" below.
- **A-e4 (an opening turn that reports `complete`)**: nothing forbids the first
  turn returning `complete=true`. The engine treats it like any completion and
  chains CANDIDATES, so `start_session` can return a session in SELECTION.
  The alternative — rejecting a schema-valid response — seemed worse. R34's
  "the response carries the first question" holds for every realistic script.
- **A-e5 (required-nullable usage fields)**: R14 gives defaults only for the
  `count` fields, so `est_*`/`avg_duration_ms` are required-but-nullable —
  the model must emit an explicit `null`, matching A5's "instructed to emit
  null" and keeping "missing sizing fields fail validation" true.
- **A-e6 (extra-field policy)**: `extra="forbid"` is applied to the component
  models, where R14 pins it. The other stage models keep pydantic's default
  `extra="ignore"` (the S1 policy the tester already pinned for the wire
  models) — no requirement asks for more.
- **A-e7 (two added modules)**: `stages/vocabulary.py` and
  `stages/provider.py` are not in the spec's file list. Both exist to satisfy
  R44 (the snapshot seam and the engine injection point respectively); neither
  adds behavior beyond wiring.
- **A-e8 (post-interview stages don't replay the transcript)**: R10 pins
  replay for interview calls only, so CANDIDATES/SELECTION/DESIGN carry the
  accumulated requirements in the system prompt plus one fixed user turn —
  deterministic and much cheaper than replaying the interview.
- **A-e9 (`Session.session_id` required)**: no default, so `core` stays free of
  randomness; the web layer generates the UUID4 (R33).
- **A-e10 (`WrongStageError` in the engine)**: the engine refuses operations
  its stage does not allow rather than leaving the check to the web layer, so
  the guarantee holds for any caller. It anticipates R36's 409 mapping; no web
  code was written.

## What the tester needs

- Public API: `core.models` (`StageId`, `Session`, `InterviewTurn`,
  `RequirementsSpec`, `CandidateOption`, `CandidateSet`, `Selection`,
  `ComponentKind`, the ten component models, `ArchitectureComponent`,
  `PillarReview`, `WellArchitectedReview`, `FinalDesign`, `DesignVocabulary`,
  `Stage`); `core.engine` (`Engine(client, stages)` with `start_session`,
  `submit_message`, `select_candidate`; `LEGAL_TRANSITIONS`,
  `MAX_INTERVIEW_TURNS`, `FORCED_COMPLETE_ASSUMPTION`, `IllegalTransitionError`,
  `WrongStageError`, `UnknownCandidateError`, `StageProvider`);
  `stages.provider.DefaultStageProvider`; `stages.base`
  (`render_prompt`, `load_template`, `bullet_list`, `inline_list`);
  `stages.vocabulary.placeholder_vocabulary`; the per-stage classes and their
  fixed user-turn constants.
- AC3 and AC4 are now assertable in full; AC1 can swap its stand-in for the
  real `InterviewTurn`. AC2's engine half (session unchanged after a
  `StageError`) is assertable via `Engine`; its HTTP half waits for increment 4.
- The three open bugs from increment 1a are untouched (reviewer's call). BUG-2
  matters more now that R9/R12/R13 validators exist — all their messages are
  written to name fields and rules only, never model-supplied values, so none
  of them widens the hole.

## How to run

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check .            # clean
.venv/bin/python -m mypy          # clean (strict, 17 files)
```

Verified by hand with `FixtureLLMClient`: full happy path
INTERVIEW→CANDIDATES→SELECTION→DESIGN→COMPLETE in 5 LLM calls with the input
session left untouched at every step; transcript replay and sorted region
enumeration; DESIGN prompt enumerations sorted and prompts byte-identical
across two runs; the 8-turn cap (8 interview calls, no 9th, `forced_complete`,
the exact assumption string, all 8 turns' notes in order, 8th question
discarded); unknown candidate id and both wrong-stage directions rejected with
zero LLM calls; a `Selection` echo mismatch repairing to success; a mid-chain
CANDIDATES failure leaving the stored session byte-identical and replaying
successfully; an illegal transition raising `IllegalTransitionError` rather
than `StageError`; every R14 kind validating and every pinned constraint
rejecting; all five pillars required; and the four prompt templates present in
the built wheel.


## Region amendment (2026-08-28, resolves A-e3)

Implemented per the amended R8/R9/R10 and the new A11; surgical, no refactors.

- `core/models.py::InterviewTurn.region: str | None = None` — outside the
  question/complete XOR, settable on any turn including the completing one,
  free-string at model time (snapshot validation stays at cost time, R24).
  `RequirementsSpec.region`'s docstring records the accumulation rule.
- `core/engine.py::_advance_interview` — last non-null region wins; a turn
  with `region=None`, or omitting the field, leaves the accumulated value
  untouched and never resets it.
- `stages/prompts/interview.md` — now tells the model to report the region in
  the `region` field as soon as it is known and to set it again on a later
  turn that corrects it, leaving it null while unknown.
- `stages/prompts/design.md` + `stages/design.py::intended_region_line` — the
  accumulated region is supplied to the DESIGN prompt; when it was never
  established the prompt carries the neutral `NO_INTENDED_REGION` line
  instead, so an unset region is not an error (A11). Both branches are fixed
  strings, so prompts stay byte-stable.

**Tester**: AC3's and AC4's new clauses are now assertable — a completing turn
carrying `region`, a questioning turn carrying an unsupported region string
(both valid), the `"us-west-2"` → `null` → `"eu-west-1"` accumulation ending
at `eu-west-1`, and a region-free interview leaving it `None` through to a
successful DESIGN. Worth covering both the explicit-`null` and
omitted-field forms of "no region this turn", plus
`stages.design.NO_INTENDED_REGION` appearing in the DESIGN prompt exactly when
the region is unset. The tester's existing 236 tests pass unchanged.
