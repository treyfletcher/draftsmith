## Review: increment 1 (LLM layer + stages/engine) — **Approve, with fixes pushed**

Full review in `docs/reviews/feature-ds-i1.md`. All three open bugs reproduced and fixed; their 27 strict-xfails now pass as regressions. **794 passed, 0 xfailed**, ruff + strict mypy clean, 99% coverage.

### Your two rulings

- **A-d1/A-e1 (R5 vs R44): arrangement blessed, R44 test stays literal.** R44 is an architectural invariant the security section leans on; R5's "defined in `core/errors.py`" is a locative aside. The literal reading makes `core ↔ llm` mutually dependent (verified — `core` already imports `llm` twice) and forces a carve-out into the very test providing the audit. Identity holds, so nothing observable differs. *pm:* amend R5's parenthetical and add one sentence to R44 — shared types live in the lower layer, re-exported upward. Closes S4 + S8.
- **S9 (turn cap): spec-conformant.** The over-cap session is unreachable — the engine is the only writer of `interview_turns`, force-completes at 8, then refuses `submit_message` (verified). Inductive, not total; becomes blocking if session state ever arrives from outside the engine.

### Fixed (3 × BLOCKER)

- **BUG-1** — multi-line `LLMError` messages; containment was accidental (only `_sanitize` downstream). Flattened in the taxonomy via one shared helper.
- **BUG-2** — a hostile validator forged **3 bullets and 2 `Problems:` headers** in our own repair prompt. Also pinned a vector the report missed: with `extra="forbid"`, a hostile **field name** rides in via the error `loc`.
- **BUG-3** — `RecursionError` escaped `call()` at depth ≥1000 (a future 500-with-traceback). Verified pydantic fails closed to depth 100k, so the echo guard suffices.

### Comments

S10 lax coercion (correct values, no security gate), S11 prompt forging (a fix would destroy legitimate multi-line notes), S7 empty `summary`.

**Praise:** commit-on-success is total — `KeyError`, wrong-model `AssertionError` and `KeyboardInterrupt` mid-chain all left the session byte-identical. Mutation-tested the turn cap, repair template, transitions and region accumulation: all caught.
