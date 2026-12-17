# Test report — feature/ds-i1, increment 1b (stages & engine, R7–R16)

Tester: tester-agent
Date: 2026-08-28
Scope: R7–R16 plus the 2026-08-28 spec amendment (`InterviewTurn.region`,
amended R8/R9/R10, extended AC3/AC4). R17+ (evals, pricing, deliverables, web,
adapters) do not exist on this branch and were not tested. The increment-1a
LLM-layer suite is unchanged, and its three open bugs remain xfailed for the
reviewer.

## Result summary

- **791 tests — 763 passed, 0 failed, 1 skipped, 27 xfailed.** The xfails are
  all increment-1a bug markers (24 × BUG-1, 1 × BUG-2, 2 × BUG-3); the skip is
  the offline wheel build, which needs `hatchling` importable and skips
  cleanly when it is not (keeping the suite network-free).
- ruff clean; `python3 -m mypy` clean (17 source files).
- Statement coverage of `draftsmith/`: **99%** (534 statements, 1 uncovered —
  the deliberately unreachable post-loop `AssertionError` in
  `llm/structured.py`).
- **No new bugs found in increment 1b.** Every pinned behavior I probed —
  transitions, the turn cap, accumulation, commit-on-success rollback, the
  component matrix, the region amendment — matched the spec exactly, including
  the hard cases (mid-chain rollback, forced-completion bookkeeping, both
  "no region this turn" encodings).
- Five spec/design observations are flagged as S7–S11 below; none is a
  requirement violation.

## Coverage table

| Requirement | Tests | Result |
| --- | --- | --- |
| R7 closed `StageId` enum; session default | `test_r7_transitions.py::TestStageEnum` (3) | PASS |
| R7 legal-transition set is exactly the four pinned pairs; exhaustive 5×5 matrix (25 params); self- and backwards-transitions illegal; COMPLETE terminal; refused transitions leave the stage unchanged | `TestTransitionSet` (33) | PASS |
| R7 **type distinction**: `IllegalTransitionError` is a `RuntimeError`, not a `StageError`, carries no `retryable`, is not caught by `except StageError`, and its message names both stages on one line | `TestErrorTypeDistinction` (7) | PASS |
| R7 engine-level wrong-stage refusals for every stage, with zero LLM calls | `TestTransitionsThroughTheEngine` (4) | PASS |
| R8 templates ship as package data; loadable via `importlib.resources`; wheel-target config; present in a built wheel (offline build, skipped without hatchling); no timestamp/random tokens | `test_r8_prompts.py::TestPackageData` (14) | PASS (1 skip) |
| R8 determinism: byte-identical across repeated renders and across `PYTHONHASHSEED` 0/1/42/12345 (subprocess); missing values raise; `$` in model text is not re-substituted; every template placeholder is supplied by its stage | `TestRenderDeterminism` (8) | PASS |
| R8 DESIGN enumerations: closed kind list (10, sorted), all five vocabulary lists sorted and present; `DesignVocabulary` sorts/de-dups and requires ≥1 region; INTERVIEW prompt enumerates regions | `TestDesignEnumerations` (10) | PASS |
| R8 (amended) intended-region line present when established, `NO_INTENDED_REGION` when unset; both branches fixed strings | `TestRegionAmendmentInPrompt` (3) | PASS |
| R8 increment-3 seam: injected vocabulary reaches DESIGN and INTERVIEW prompts, default provider uses the placeholder, module marked temporary, `stages` imports no `pricing` | `TestVocabularySeam` (6) | PASS |
| R9 field set exactly as pinned; defaults; required fields; tool name; order/duplicates | `test_r9_interview_turn.py::TestFieldShape` (5) | PASS |
| R9/AC3 XOR matrix (7 cases incl. empty and whitespace-only question); violation messages name fields not values; violations take the R4 repair path; repeated violation fails closed | `TestXorMatrix` (11) | PASS |
| R9/AC3 (amended) `region`: default null, omission always valid, settable on questioning **and** completing turns, free-string (8 hostile/unsupported values), explicit null, type rejection, no XOR rescue | `TestRegionField` (16) | PASS |
| R10 `RequirementsSpec` shape/defaults; no shared mutable defaults between sessions | `test_r10_accumulation.py::TestRequirementsSpecShape` (3) | PASS |
| R10 notes/assumptions appended in turn order, duplicates preserved, intra-turn order kept, empty turns add nothing | `TestNotesAndAssumptions` (4) | PASS |
| R10 full transcript replayed on every interview call (asserted against `FixtureLLMClient.calls`); stored transcript matches; system prompt stable; A-e2 synthetic opening turn never stored; A-e8 post-interview stages send one fixed turn | `TestTranscriptReplay` (5) | PASS |
| R10/AC4 (amended) region last-non-null-wins: first value recorded, explicit-null between, **omitted-field** form, correcting turn, completing-turn-only, never-set stays `None`, unsupported string accumulated | `TestRegionAccumulation` (8) | PASS |
| R10/AC4 accumulated region feeds the DESIGN prompt; unset yields `NO_INTENDED_REGION` and still reaches COMPLETE; notes/assumptions reach the CANDIDATES prompt | `TestRegionReachesTheDesignPrompt` (4) | PASS |
| R11 constants pinned (`MAX_INTERVIEW_TURNS == 8`, exact assumption string) | `test_r11_turn_cap.py::TestConstants` (2) | PASS |
| R11/AC4 eight turns then **no ninth interview call**; opening turn counts (A8: ≤7 user answers); `forced_complete`; assumption appended last and exactly once; all eight turns' notes in order; pending question discarded; transition to CANDIDATES; **no confirmation call**; 7th turn still questions | `TestForcedCompletion` (8) | PASS |
| R11 boundary: 8th turn completing naturally is *not* forced; early completion never forces; the forced turn keeps its own notes/assumptions | `TestNaturalCompletionBoundary` (3) | PASS |
| R11 edge: region from the forced turn still accumulates; hand-built over-cap session; below-cap sessions stay in INTERVIEW | `TestCapEdgeCases` (5) | PASS (see S9) |
| R12 counts 0/1/2/3/4; options required; tool name | `test_r12_candidates.py::TestCounts` (7) | PASS |
| R12 id regex: 7 valid, 12 invalid (case, leading char, length, non-ASCII, embedded newline); trailing control characters rejected; duplicates rejected (incl. among three); uniqueness message leaks no value | `TestIds` (26) | PASS |
| R12 option fields required; zero tradeoffs rejected, one accepted, order kept; free-text title verbatim | `TestOptionFields` (9) | PASS |
| R12 every invalid shape driven through the repair path; invalid-then-valid repairs; repair message names the field, not the value | `TestRepairPath` (8) | PASS |
| R13 unknown id rejected **before any LLM call** (7 ids, zero calls), session untouched, error carries the id but does not print it, not a `StageError`; no stored set ⇒ any id rejected | `test_r13_selection.py::TestPreCheckBeforeAnyLlmCall` (12) | PASS |
| R13 wrong-stage refusals (4 stages, zero calls); stage checked before the id | `TestWrongStage` (5) | PASS |
| R13 echo binding: match accepted, 5 mismatches rejected, message names the rule not the value, tool name preserved, subclass identity, independent bindings, rationale required | `TestEchoValidation` (12) | PASS |
| R13 mismatch repairs to success; repeated mismatch fails closed; selection prompt names the chosen id and all options; SELECTION+DESIGN chain in one request | `TestEchoMismatchThroughTheEngine` (4) | PASS |
| R14 closed kind enum (exactly 10), unknown/missing kind rejected | `test_r14_components.py::TestKindEnum` (9) | PASS |
| R14 a valid instance per kind; `count` defaults to 1; A-e5 usage fields required-but-nullable (explicit null accepted, omission rejected) | `TestValidInstances` (21) | PASS |
| R14 missing required sizing field per kind (19 params); extra field rejected per kind; foreign sizing field rejected | `TestMissingSizingFields`, `TestExtraFields` (33) | PASS |
| R14 bounds and literals: `memory_mb` 128–10240 boundaries, counts <1, `size_gb`/`allocated_storage_gb` <1, all EBS/RDS-engine/RDS-storage/LB/queue literal sets, non-integer rejection | `TestBoundsAndLiterals` (44) | PASS (see S10) |
| R14 `other` requires a non-empty description; free text accepted | `TestOtherKind` (3) | PASS |
| R14 name non-empty, ≤100 (boundary 100 accepted / 101 rejected), summary required and may be empty; hostile, unicode, newline-bearing names kept **verbatim** at model time | `TestNameAndSummary` (30) | PASS |
| R14 discriminated union dispatch; the failing kind is named in the problem line; round-trip preserves every sizing field | `TestDiscriminatedUnion` (3) | PASS |
| R15 five pillars exactly, missing pillar rejected, extra ignored, notes/risks rules, field order matches the R25 render order | `test_r15_final_design.py::TestPillars` (11) | PASS |
| R15 `FinalDesign` required fields, ≥1 component, many components in order, invalid component rejects the design, free-string region, region type rejection, tool name | `TestFinalDesignFields` (17) | PASS |
| R15 invalid designs repair then fail closed; missing pillar named in the repair prompt; invalid-then-valid repairs | `TestRepairPath` (6) | PASS |
| R16 no mutation on success (both entry points return new sessions; nested models and transcripts deep-copied) | `test_r16_commit.py::TestNoMutationOnSuccess` (4) | PASS |
| R16 rollback: transport/auth/validation failure at INTERVIEW, mid-chain CANDIDATES failure (interview completion rolled back too), SELECTION and DESIGN failures — each asserted **byte-identical** via `model_dump_json()`; no partial selection, no partial accumulation, failed region update rolled back; failed `start_session` stores nothing | `TestRollbackOnFailure` (13) | PASS |
| R16/AC2 (engine half) identical request replays successfully after a failure, incl. after a SELECTION failure and after repeated failures | `TestRetryAfterFailure` (3) | PASS |
| R16 guard: `model_dump_json()` really changes when any field changes | `TestSessionEquality` (1) | PASS |
| R44 import boundaries with the A-e1 injection arrangement; `stages` imports no `pricing`; SDK confinement | `test_boundaries_and_posture.py` (unchanged, extended rules already covered `stages`), `TestVocabularySeam::test_r44_stages_do_not_import_pricing` | PASS (see S8) |
| R45 offline/credential-free posture holds with the new modules | `test_boundaries_and_posture.py::TestOfflinePosture` (unchanged) | PASS |
| Adversarial: hostile strings in notes/assumptions/region/titles into later prompts; enormous transcripts (1000 messages), 2000 notes, 500 KB note; hostile region values; `StageError` detail hygiene; fixture-call discipline | `test_stages_security.py` (37) | PASS (see S11) |

## Bugs found

**None in increment 1b.** Notable near-misses I probed and cleared:

- The candidate-id regex is *not* vulnerable to the Python `$`-before-newline
  trap that produced BUG-5 in spend-sentinel: pydantic's rust engine rejects
  `"alpha\n"`. Pinned by `test_r12_ids_with_trailing_control_characters_rejected`
  so a future switch to Python `re` cannot regress it silently.
- Pydantic's per-instance copying of mutable model defaults means two
  `Session()` objects do not share `transcript`/`requirements`. Pinned.
- The mid-chain rollback genuinely restores byte-identical state, including the
  interview turn that had already succeeded inside the same request.

The three increment-1a bugs remain open and xfailed for the reviewer (BUG-1
multi-line `LLMError` messages, BUG-2 unsanitized repair-prompt problem lines,
BUG-3 `RecursionError` escaping on deeply nested payloads). BUG-2 is now
adjacent to more code: every R9/R12/R13/R15 validator message is written to
name fields and rules only — I verified each one leaks no model-supplied value
into the repair prompt — so none of them widens the hole, but a future
validator that interpolates a value would.

## Spec ambiguities / notes for the pm-planner (continuing S1–S6)

- **S7 (R14 `summary` unconstrained)**: R14 pins `name` as non-empty and
  ≤100 chars but says only `summary: str`, so an empty summary validates.
  Probably fine (summaries are prose, and R26 escapes them at render time), but
  the asymmetry is worth a deliberate word — the architecture doc will happily
  render a blank cell.
- **S8 (A-e1, the second structural R44 workaround — reviewer's call, not
  mine)**: exactly like A-d1's `StageError`, the engine needs the `Stage` type
  while `core` may not import `stages`, so `Stage` is defined in
  `core/models.py` and re-exported by `stages/base.py`, with stage objects
  injected through `core.engine.StageProvider`. My R44 test asserts the rule as
  written and the arrangement as built; I take no position on the ruling. If
  the reviewer accepts A-d1's shape, A-e1 is the same shape and should be
  accepted with it; if either is rejected, the fix is a documented carve-out in
  the test's `ALLOWED_IMPORTS` table, not new test logic. Two structural
  workarounds for one rule suggests R44's wording could name the intended
  direction of the `core`↔`llm`/`stages` type dependencies explicitly.
- **S9 (R11 cap semantics for an out-of-range session)**: `MAX_INTERVIEW_TURNS`
  is enforced as "the 8th turn is the last", so a session handed to the engine
  with `interview_turns` already ≥ 8 (only constructible by a caller building
  one by hand) runs one more turn and then force-completes rather than
  refusing. Harmless today — the engine never produces such a session — but the
  web layer (R33/R34) will accept stored sessions, so it is worth stating that
  the counter is engine-owned. Pinned as implemented.
- **S10 (model strictness unspecified — extends S1)**: the stage models run in
  pydantic's default *lax* mode, so `"true"`/`1` coerce to `multi_az: true` and
  `"1000"` coerces to `size_gb: 1000`. Tolerant of provider quirks and
  consistent with S1's `extra="ignore"` posture, but nothing in R14 says
  whether coercion is intended. One sentence (here or in R14) would settle it
  for the adapters increment too.
- **S11 (prompt-block structure forging — same family as BUG-2, filed as a
  note, not a bug)**: model-supplied strings (notes, assumptions, region,
  candidate titles, rationale) are interpolated into the next stage's prompt
  without escaping, so a note containing `"\n- forged bullet"` adds a bullet to
  the requirements block, and a region containing a newline adds a line to the
  DESIGN prompt. I did **not** file this as a bug because the spec's
  containment claim still holds exactly as written ("a hostile model response
  can at worst produce ugly escaped text or a `StageError`"): I verified that a
  forged instruction cannot widen the closed component enum, corrupt session
  state, or escape `StageError`, and that R26's render-time escaping is the
  designed mitigation for the deliverables. If the pm-planner wants the prompt
  layer hardened too, the cheapest fix is to flatten newlines in `bullet_list`
  and `intended_region_line` — and that is the same one-line change BUG-2 needs
  in `_problem_lines`, so ruling on them together would be sensible.

## Untestable in this increment

- AC1 with the real `InterviewTurn`: the increment-1a tests still use the
  `TurnLike` stand-in by design (they test the LLM layer independently of the
  domain models); AC1's mechanics are now *also* covered against the real model
  in `test_r9_interview_turn.py::TestXorMatrix::test_ac3_violations_take_the_repair_path`.
- AC2's HTTP half, AC5–AC15: they need the web layer, pricing, or deliverables
  (R17+). AC2's engine half is covered in `test_r16_commit.py::TestRetryAfterFailure`.
- R8's requirement that DESIGN enumerations come *from the pricing snapshot*:
  the snapshot lands in increment 3. What is testable today — that the
  enumerations are sorted, byte-stable, and injected through a typed seam — is
  covered, and `TestVocabularySeam` is written so that swapping
  `placeholder_vocabulary()` for a snapshot-derived vocabulary needs no test
  changes beyond the stand-in's values.

## How to run

```bash
cd /home/claude/draftsmith
python3 -m pytest                    # 763 passed, 1 skipped, 27 xfailed
python3 -m pytest --cov=draftsmith   # 99% statement coverage
ruff check .                         # clean
python3 -m mypy                      # clean
```
