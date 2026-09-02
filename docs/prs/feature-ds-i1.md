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
