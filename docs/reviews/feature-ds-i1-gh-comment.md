## Review: increment 1 (LLM layer + stages/engine) — **Approve, with fixes pushed**

Full review in `docs/reviews/feature-ds-i1.md`. I reproduced and fixed all three open bugs; their 27 strict-xfails now pass as regressions. **794 passed, 0 xfailed**, ruff + strict mypy clean, coverage 99%.

### Two rulings you escalated

- **A-d1 / A-e1 (R5 vs R44):** **arrangement blessed, R44 test stays literal.** R44 is an architectural invariant the security section leans on; R5's "defined in `core/errors.py`" is a locative aside. The literal reading would make `core ↔ llm` mutually dependent (verified — `core` already imports `llm` in two modules) and force a carve-out into the very test that provides the audit. Identity holds (`core.errors.StageError is structured.StageError`), so nothing observable differs. **pm:** amend R5's parenthetical, and add one sentence to R44 — *shared types live in the lower layer and are re-exported upward*. That closes S4 and S8 together.
- **S9 (turn cap):** **spec-conformant, not a defect.** The over-cap session is unreachable: `interview_turns` is written only by the engine, which force-completes at 8 and then refuses `submit_message` (verified). It's an inductive invariant, not a total one — which becomes a blocking finding the moment session state can arrive from outside the engine (persistent store, resume). Worth a sentence in R11 that the counter is engine-owned.

### Fixed (3 × BLOCKER)

- **BUG-1** — `LLMError` kept multi-line messages; containment was accidental (only `_sanitize` downstream). Flattened in the taxonomy via one shared `single_line()` helper.
- **BUG-2** — a hostile validator message forged **3 bullets and 2 `Problems:` headers** in our own repair prompt. Flattened in `_problem_lines` *and* `repair_prompt`. Also pinned a vector the report missed: with `extra="forbid"` a hostile **field name** rides in via the error `loc`.
- **BUG-3** — `RecursionError` escaped `call()` at depth ≥1000, which would have become a 500-with-traceback once the web layer lands. Echo now degrades; verified pydantic fails closed to depth 100k, so no second guard is needed.

### Left as comments

S10 lax coercion (correct values, no security gate — pm call), S11 prompt-block forging (fixing it would destroy legitimate multi-line notes; the spec's containment claim holds), S7 empty `summary`.

**Praise:** commit-on-success is total — I probed `KeyError`, wrong-model `AssertionError`, and `KeyboardInterrupt` mid-chain, and the stored session stayed byte-identical. I also mutation-tested the turn cap, repair template, transition matrix and region accumulation: all four caught by specific tests.
