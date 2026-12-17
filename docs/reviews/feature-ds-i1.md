# PR review — feature/ds-i1 (increment 1: LLM layer R1–R6, stages & engine R7–R16)

Reviewer: pr-reviewer-agent
Date: 2026-08-28
Scope: `git diff main...feature/ds-i1` — the T1 scaffold, the `llm` subpackage,
the core domain models, the four stages with their prompt templates, and the
engine. Judged against R1–R16 plus the cross-cutting requirements (R44–R46) and
the Security considerations. R17+ (evals, pricing, deliverables, web, real
adapters) are later increments; their absence is not a finding. The spec is not
modified by this review — where a requirement needs changing I say exactly what
the pm should amend.

**Verdict: APPROVE WITH FIXES MADE.** All three open bugs reproduced and fixed
on this branch, with their 27 strict-xfails converted to passing regression
tests. No new defects found: the engine, the state machine, and the component
union survived every probe I ran beyond the tester's. Both escalated rulings
are decided below in favour of the current implementation.

## Verification (before / after review fixes)

| Check | Reported | Verified before fixes | After fixes |
| --- | --- | --- | --- |
| pytest | 763 passed, 1 skipped, 27 xfailed | matches exactly | **794 passed, 1 skipped, 0 xfailed** |
| ruff | clean | clean | clean |
| mypy (strict, 17 files) | clean | clean | clean |
| coverage | 99% | 99% | 99% (1 uncovered: the deliberately unreachable post-loop `AssertionError`) |

The 1 skip is the offline wheel build, which skips cleanly without `hatchling`.

## The two escalated rulings

### Ruling 1 — A-d1 / A-e1 / S4 + S8: **bless the arrangement; the R44 test stays as written**

The conflict is real: R5 says `StageError` is "defined in `core/errors.py`",
R44 pins that `llm` "imports no other draftsmith subpackage", and
`llm/structured.py` must raise the class. A-e1 is the same shape one layer up
(`core.engine` needs the `Stage` type; `core` may not import `stages`).

**Ruling: the implementation is correct as built.** `StageError` is defined in
`llm/structured.py` and re-exported from `core/errors.py`; `Stage` is defined
in `core/models.py` and re-exported from `stages/base.py`; stages reach the
engine through the injected `StageProvider`. The R44 test keeps its literal
`ALLOWED_IMPORTS` table with no carve-out, and the tests the tester named as
flipping under the other ruling stay exactly as they are.

Reasoning:

1. **The two requirements are not of equal weight.** R44 is an architectural
   invariant with a test attached and a stated purpose — the spec's Security
   section leans on it ("R44 import boundaries make this auditable"). R5's
   "defined in `core/errors.py`" is a locative aside inside a requirement whose
   substance is fail-closed behavior. When a structural rule and a file-location
   detail collide, the structural rule wins.
2. **The literal R5 reading creates a genuine package cycle.** I verified the
   current graph: `core/errors.py` and `core/models.py` both import
   `draftsmith.llm.*`. Making `llm/structured.py` import `core.errors` would
   make `core ↔ llm` mutually dependent at package level. That is strictly
   worse architecture, and it would force the R44 test to encode an exception
   that weakens exactly the audit it exists to provide.
3. **Nothing observable differs.** Verified directly:
   `core.errors.StageError is llm.structured.StageError` and
   `stages.base.Stage is core.models.Stage`; an exception raised through one
   path is caught by `except` on the other. The re-export keeps the spec's and
   the package's import path (`core.errors`) intact for every consumer.
4. **Two independent forces pushing the same way is a signal, not a smell.**
   Both `StageError` and `Stage` are types shared across a layer boundary; the
   standard resolution is that the shared type lives in the layer with no
   dependencies and the higher layer re-exports it for ergonomics. That is what
   was built, in both cases, consistently.

**For the pm (spec amendment I am not making):** R5's parenthetical should read
"(defined in `llm/structured.py`, re-exported from `core/errors.py`, which is
the import path the rest of the package uses)". R44 / the Modularity notes
should gain one sentence: *"Types shared across a boundary are defined in the
lower layer and re-exported by the upper one; the upper layer receives
implementations by injection."* That closes S4 and S8 together and pre-empts
the third occurrence when the web layer lands.

### Ruling 2 — S9: the turn cap is **spec-conformant, not a defect**

R11 pins "at most 8 LLM interview turns … If the 8th turn's `InterviewTurn`
still has `complete=False`, the engine force-completes." The engine implements
exactly that: from a fresh session, turns 1–7 ask questions, turn 8 either
completes naturally or is force-completed. I drove the full path and confirmed
8 interview calls + 1 candidates call, `forced_complete=True`,
`interview_turns == 8`, and stage SELECTION.

S9's scenario — a session handed in with `interview_turns` already ≥ 8 runs one
more turn — is **unreachable**, and I verified why rather than assuming it:
`interview_turns` is written only by `_advance_interview`; the engine
force-completes and transitions out of INTERVIEW at 8; and `submit_message`
refuses any session not in INTERVIEW (`WrongStageError`, verified). No
engine-driven path can produce such a session, and R33/R34 sessions are
server-generated and engine-written.

So the cap is an **inductive** invariant (it holds because the engine is the
only writer) rather than a **total** one (a guard that re-checks on entry). For
increment 1 that is a distinction without a difference, and adding the guard
would change behavior the tester has already pinned, for a state that cannot
occur. Left as-is deliberately.

**For the pm:** worth one sentence in R11 that `interview_turns` is
engine-owned. **For increment 4+:** the moment session state can arrive from
outside the engine — a persistent store, a resume/import feature, anything that
reconstructs a `Session` from untrusted bytes (all currently out of scope) —
this must become a total guard. I would treat that as a blocking finding in the
increment that introduces it.

## Findings

### [BLOCKER] BUG-1: `LLMError` did not enforce R2's single-line contract — ✅ fixed (c7a794a)

- Where: `draftsmith/llm/client.py::LLMError.__init__`.
- Reproduced: `LLMTransportError("upstream said:\nHTTP 500\nbody").message`
  keeps both newlines. R2 pins "all single-line-message exceptions" and R42
  pins the same for adapter messages.
- Why it mattered more than it looked: containment was *accidental* — only
  `StructuredCaller._sanitize` flattened the text downstream. R2 binds the
  taxonomy, and the real adapters (increment 5) are precisely where multi-line
  provider text is interpolated; a per-adapter discipline problem is exactly
  what a base-class invariant should prevent.
- Fix: flatten in `LLMError.__init__` through a new shared `single_line()`
  helper that `_sanitize` also reuses, so there is one definition of "single
  line" — mirroring the spec's single-`_escape` discipline for the renderers.
  NEL and the Unicode separators are covered because `isprintable()` rejects
  them. De-xfailed the 24-param test and extended it to pin `str(exc)`, the
  form that actually reaches a `StageError` detail.

### [BLOCKER] BUG-2: repair-template problem lines were unsanitized — ✅ fixed (3ad47d9)

- Where: `draftsmith/llm/structured.py::_problem_lines` → `repair_prompt`.
- Reproduced: one hostile validator message produced **3 `- ` bullets and 2
  `Problems:` headers** — prompt injection into the very prompt asking the
  model to correct itself, and a break of R4's pinned shape.
- `include_input=False` keeps payload *values* out, but a validator `msg` is
  free text and the stage models now carry several (R9's XOR, R12's id rules,
  R13's echo check). The tester verified none of today's validators leak a
  model-supplied value; the hole is that nothing *prevents* the next one from
  doing so.
- Fix: flattened at both ends — `_problem_lines` cleans the loc and msg (so the
  same text is clean when it flows into a `StageError` detail), and
  `repair_prompt` flattens whatever it is handed, guaranteeing the template's
  shape for any future caller.
- **A second vector the report did not cover, now pinned:** with
  `extra="forbid"` (which R14's components use) a hostile *field name* reaches
  the problem line through the pydantic error `loc`, not the `msg`. Fixed by
  the same change; regression test added.
- Test note: I rewrote the de-xfailed assertions to check **line structure**
  rather than substring counts. Flattening cannot stop the literal text
  `Problems:` appearing *inside* a bullet, and it should not try to — the
  property R4 pins is structural. Structure is ours, content is theirs,
  confined to one line. The new helper asserts exactly one `Problems:` header
  line, exactly N bullet lines, and an exact total line count, which is
  strictly stronger than the original substring check.

### [BLOCKER] BUG-3: `RecursionError` escaped `call()` on deep payloads — ✅ fixed (60f1a78)

- Where: `draftsmith/llm/structured.py::_assistant_echo`'s `json.dumps`.
- Reproduced at depths 2000 and 20 000 (500 already failed closed). Note the
  repro needs an output model with a *required* field — a model that validates
  the deep payload never reaches the echo. Worth stating because it is why this
  lives specifically on the **repair** path, where hostile payloads land.
- Why it is a blocker rather than a curiosity: R5 requires every failure here to
  become a `StageError`; R36 maps that to a sanitized 502; and the engine's
  commit-on-success rollback (R16/R37) is written around that type. An escaping
  `RecursionError` would have become a 500 with a traceback once the web layer
  lands — which R35 forbids.
- Fix: `json.dumps` degrades to `"(unrenderable tool call)"` on
  `(RecursionError, TypeError, ValueError)`. I verified the echo guard is
  sufficient on its own — pydantic's validation of the same payloads fails
  closed at depths up to 100 000 across permissive, `extra="forbid"`, and
  dict-typed models — so no second guard is needed in `call()`.
- Tests: de-xfailed, added depth 100 000, tightened
  `test_deep_nesting_never_returns_a_partial_object` from
  `raises((StageError, RecursionError))` to `raises(StageError)` (the whole
  point), and added a test that the repair attempt still happens — a guard that
  swallowed the retry would satisfy the old assertions and violate R4.

### [NIT] S10 — lax coercion into typed sizing fields (comment, pm decision)

Probed: `size_gb="1000"` → `1000`, `multi_az="true"` → `True`,
`memory_mb="512"` → `512`, `count=True` → `1`, `size_gb=10.0` → `10`, while
`size_gb=10.7` is rejected. Notably **not** the spend-sentinel trap:
`multi_az="false"` correctly yields `False`. Every coerced value is a *correct*
value landing in a bounded, closed-literal field, and nothing here gates a
security decision, so I am not treating it as a defect. It is a genuine pm
question (S10, and S1 for `extra="ignore"` on the wire models) — worth one
sentence in R14 before the adapters increment, since strict mode would also
change how provider quirks surface. Tested as implemented.

### [NIT] S11 — prompt-block forging from model-supplied notes/region (comment, pm decision)

The same one-line flatten that BUG-2 needed would also stop a note containing
`"\n- forged bullet"` adding a bullet to a later stage's requirements block. I
deliberately did **not** apply it there, and the reasoning is not symmetry:

- The repair prompt is a fixed-shape *control* message whose structure R4 pins
  — forging it is a requirement violation. Stage prompts embed free prose by
  design; a forged bullet is text the model could have written anyway.
- The spec's containment claim holds exactly as written: I re-verified that
  forged prompt text cannot widen the closed component enum, corrupt session
  state, or escape `StageError`.
- Flattening would silently destroy legitimate multi-line notes. That is a
  product trade-off, not a reviewer's unilateral call.

Recommendation for the pm: if you want the prompt layer hardened, do it in
`bullet_list` and `intended_region_line` together and say so in R8; otherwise
close S11 as accepted-by-design. Either way it should be one decision, not two.

### [NIT] S7 — `summary` unconstrained

Confirmed: `summary=""` validates while `name` is `min_length=1`. Spec-
conformant (R14 says only `summary: str`), and R26 escapes it at render time.
The architecture doc will render a blank cell; one word in R14 would settle it.

### [PRAISE] Commit-on-success is total, not per-exception

R16 is implemented as "deep-copy, mutate the copy, return it; the caller swaps
on success", which makes the guarantee independent of *which* exception fires.
I probed four paths beyond the tester's — a stage whose `request_parts()`
raises `KeyError`, a stage returning the wrong output model (`AssertionError`),
a `KeyboardInterrupt` (a `BaseException`, which a `try/except Exception`
rollback would have missed), and the wrong-stage guard — and the input
session's `model_dump_json()` was byte-identical in all four. This is the right
shape for the requirement, and it is why R37's HTTP contract will fall out for
free.

### [PRAISE] The suite would catch a one-character regression

I mutation-tested the pins the coordinator asked about rather than trusting the
coverage number. All four mutations were caught by *specific, well-named*
tests: turn cap `<` → `<=` (`TestNaturalCompletionBoundary`), one letter in the
repair template (`TestTemplateShape`), an extra legal transition
(`test_r7_exhaustive_transition_matrix[SELECTION-COMPLETE]`), and region
accumulation last-non-null → always-assign
(`test_ac4_explicit_null_does_not_reset_the_region`). The xfails were also
pinning real behavior — every one flipped to green only when the actual defect
was fixed, and none passed for an incidental reason.

### [PRAISE] The component union is genuinely closed

Probed the discriminated union directly: extra sizing fields, foreign sizing
fields, unknown kinds, a list-valued discriminator, and underscore-prefixed
extras are all rejected; `name` bounds hold at 100/101 and empty. Combined with
`extra="forbid"`, R14's "unknown kinds or missing/extra sizing fields fail
validation" is enforced rather than documented.

### [PRAISE] Determinism and CI posture verified independently

Prompt bytes are identical across separate processes under `PYTHONHASHSEED`
0/1/12345 (I hashed all four stage prompts end-to-end, not just one). Mutable
model defaults are per-instance, so two sessions never share `transcript` or
`requirements` — a class of cross-session leak that would be invisible until
production. CI scrubs all six `AWS_*` variables **and** `ANTHROPIC_API_KEY`
around the pytest step, deselects `live_eval`, and runs ruff + strict mypy +
coverage on 3.11/3.12, exactly per R45/R18.

### [PRAISE] Judgment calls documented where they belong

A-d1…A-d9 and A-e1…A-e10 are the most useful PR-description assumptions I have
reviewed on this team: each names the requirement it is in tension with, the
alternative rejected, and the test consequence. A-e2 (the synthetic opening
user turn never entering the stored transcript) and A-d8 (the assistant echo
never reaching an HTTP response) are the kind of detail that silently becomes a
bug two increments later.

## Overall increment-1 assessment

Strong foundation, and the right things were made hard to get wrong: one
definition of the flattening table, one definition of the tool name shared by
caller/fixture/assertions, a discriminated union that rejects rather than
coerces structure, a state machine with an exhaustively tested transition
matrix, and rollback semantics that hold for exceptions nobody has thought of
yet. All three bugs were in fail-closed and sanitization contracts on untrusted
provider input — the same class spend-sentinel's BUG-1/2/3 occupied — which
says the happy path is solid and the hostile-input surface is where this
project's attention needs to keep going. The two structural R44 workarounds are
correct engineering, and the spec (not the code) is what should move.

Increment 1 is ready to merge once the pm records the two spec amendments named
above; neither blocks the code. Merging is the owner's decision.

## Review commits on this branch

| Commit | What |
| --- | --- |
| c7a794a | review: enforce R2's single-line message contract in LLMError (BUG-1) |
| 3ad47d9 | review: flatten repair-template problem lines (BUG-2) |
| 60f1a78 | review: fail closed on unrenderable tool-call payloads (BUG-3) |

Post-fix status: `python3 -m pytest` → 794 passed, 1 skipped, 0 xfailed;
`ruff check .` clean; `python3 -m mypy` (strict, 17 files) clean; coverage 99%.
