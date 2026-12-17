# Test report — feature/ds-i2, increment 2 (eval harness + pricing & cost, R17–R24)

Tester: tester-agent
Date: 2026-09-02
Scope: R17–R24, AC7, AC8, AC14's offline half, the vendoring (NOTICE/R19), the
harness (`tests/evals/harness.py`, treated as app code for reporting), and the
R8 snapshot-vocabulary seam wired this increment. R25+ (deliverable renderers,
web, adapters) do not exist yet and were not tested. The increment-1 suites
pass unchanged.

## Result summary

- **1,076 tests — 1,067 passed, 0 failed, 2 skipped, 7 xfailed.** Xfails:
  the three open increment-1a bug markers (BUG-1/2/3, untouched for the
  reviewer) plus **7 new strict markers for two new bugs** (BUG-4 × 3 params,
  BUG-5 × 4 params). Skips: the offline wheel build (hatchling absent) and the
  R18 live-replay placeholder skipping at the gate — both by design.
- ruff clean; `python3 -m mypy` clean (22 source files).
- Suite remains fully offline and credential-free; the R18 gate tests prove it
  in subprocesses with the environment scrubbed, and nothing in this suite can
  reach a provider (no adapter exists to call).
- **Two new bugs, both in `deliverables/cost.py`'s handling of model-valid but
  extreme usage values** — the same family as spend-sentinel's BUG-2/BUG-3,
  reproduced here because R14 puts no bounds on the `est_*` fields.

## Coverage table

| Requirement | Tests | Result |
| --- | --- | --- |
| R17 four scenarios: no structural failures; stage sequence INTERVIEW→SELECTION→COMPLETE; 2–3 candidates; kinds in the closed enum; region in snapshot; five pillars; priced-or-unpriced-with-reason; byte-identical trace/session/calls across two runs; script fully consumed; selection echoes the choice; one forced tool per request | `tests/evals/test_scenarios.py::TestEveryScenario` (11 × 4 scenarios = 44) | PASS |
| R17 (a) LB + EC2 + RDS mix, no repair/forced path, priced components exist | `TestThreeTierWebApp` (3) | PASS |
| R17 (b) Lambda + DynamoDB + S3 + SQS mix exercising the serverless tables | `TestServerlessApi` (2) | PASS |
| R17 (c) exactly 8 interview calls, no 9th, exact forced-complete string once and last, question discarded, string reaches the CANDIDATES prompt | `TestVagueUserForcedComplete` (6) | PASS |
| R17 (d) exactly two `candidate_set` calls; the second carries the R4 template verbatim after the assistant echo, otherwise identical; problem line names the count rule; final set is the repaired one | `TestRepairRetry` (4) | PASS |
| R17 harness: schema strictness (required fields ×8, extra keys at both levels, empty interview, frozen, unvalidated payload slots, malformed JSON, missing name, flag defaults) | `tests/evals/test_harness.py::TestSchema` (19) | PASS |
| R17 harness: `build_script` ordering, list-slot expansion in order, length == calls made, fresh objects, accepts `LLMError` entries | `TestBuildScript` (5) | PASS |
| R17 harness: error splicing at the opening turn / mid-interview (auth, not retryable) / before CANDIDATES (interview rolled back) / before DESIGN (selection rolled back) | `TestErrorSplicing` (4) | PASS |
| R17 harness: trace shape, monotonic call counter, missing `user_message` is a test bug, scenario/name/path inputs agree, default source | `TestRunner` (5) | PASS |
| R17 harness: each structural checker reports the failure it claims to catch (count, kind, region, sequence, forced-complete, aggregate) | `TestStructuralCheckersReportFailures` (6) | PASS |
| R18 gate logic: closed without the flag; only the literal `"1"` opens it; flag without creds skips naming all three vars; any one credential opens; empty values don't count; the documented three vars; gate closed for this process | `tests/evals/test_live_gate.py::TestGateLogic` (13) | PASS |
| R18 marker registered; CI deselects | `TestMarkerAndCiPosture` (2) | PASS |
| R18/AC14 through pytest subprocesses: CI's filter selects zero live tests; unset flag skips naming the gate; flag without creds skips naming credentials; a hard-failing live-marked test is invisible under the filter and visible without it | `TestGateThroughPytest` (4) | PASS |
| R18 the live-replay slot itself (skips at the gate; can never reach a provider) | `test_r18_live_replay_placeholder_skips_at_the_gate` | SKIP (by design) |
| R19 `source.py` sha256-pinned to spend-sentinel's; protocol-only; NOTICE present with source/commit/date/files/extension fields incl. the A-f2 addition; no spend_sentinel import or dependency; loader paths point at draftsmith | `test_r19_r20_pricing_snapshot.py::TestVendoringR19` (6) | PASS |
| R20 exactly three regions; original tables/keys per region against a frozen manifest; exactly the ten new pairs in every region; no unexpected tables; every rate a positive finite Decimal; meta version/date/≥11 sources; free tiers documented; sorted-key byte stability (A-f7); value-level spot checks | `TestSnapshotShapeR20` (13) | PASS |
| R20/R24 loader: `supported_regions` sorted and equal to the file; meta matches; every new pair resolves as Decimal (30 params); unknown levels → None; `price_keys` (A-f2); malformed data fails closed; rates never floats | `TestLoader` (37) | PASS |
| R8 seam: snapshot-derived vocabulary equals the tables and the stand-in (A-f3) | `TestVocabularyFromSnapshot` | PASS |
| R21 EC2 ×730×count (3), EBS size×count (3), RDS single/multi-AZ + storage (2) with per-term breakdown, NAT (2), LB (2), Lambda GB-s + requests (4), DynamoDB three terms, S3 (3), SQS standard vs fifo (2 + differ), regional rates (2), `get_rate`-only dependency | `test_r21_r24_cost.py::TestFormulasR21` (26) | PASS |
| AC7 (EC2 count 2 + full Lambda + Lambda with null invocations → usage_dependent; total = sum of rounded) | `TestAc7` | PASS |
| R22 Decimal types on every money value; no `float(` in the mapper; Decimal constants; cent quantization; **half-up discriminated from banker's** at a precondition-guarded real .005 case; **total = sum of rounded components** on a case where raw summing differs; determinism; `-0.00` normalization; provenance | `TestDecimalR22` (9) | PASS |
| R23 closed enum; `other`; usage `None` per field per kind (7); rate misses for instance/volume/class/RDS-storage; region for every priceable kind (4); priority region>usage, region>rate, usage>rate; AC8 `other` keeps `service_not_in_snapshot`; nothing dropped in a mixed design; name+kind carried; duplicate names both listed; order preserved | `TestUnpricedTaxonomyR23` (24) | PASS |
| AC8 unsupported region: never raises, every priceable component `region_not_in_snapshot`, `other` keeps `service_not_in_snapshot`, total 0.00 | `TestAc8` | PASS |
| R24 twelve garbage/hostile/unicode regions never raise and mark honestly; exact matching; `supported_regions` honored from the source | `TestRegionR24` (14) | PASS |
| Adversarial: hostile names pass through untouched; large-but-sane magnitudes exact; DynamoDB at 10^20 stays finite; zero usage prices to 0.00; 500 components exact | `TestAdversarial` (5) | PASS |
| Adversarial: absurd magnitudes must not raise | `test_absurd_magnitudes_never_raise` (3 params) | **XFAIL — BUG-4** |
| Adversarial: negative usage must not price negative | `test_negative_usage_never_prices_negative` (4 params) | **XFAIL — BUG-5** |
| R44 boundaries for the new `pricing`/`deliverables` subpackages; R45 posture | `test_boundaries_and_posture.py` (unchanged; its per-module parametrization picked up the new files) | PASS |

## Bugs found

### BUG-4 — absurd-but-model-valid usage magnitudes make `estimate()` raise `decimal.InvalidOperation`

- Severity: medium. Breaks R24 ("the cost deliverable always renders") and
  R23 ("no component is ever silently dropped… fail closed") for input the
  model layer accepts; an LLM emitting an enormous integer (or a hostile
  provider) turns a cost estimate into an unhandled exception, which the web
  layer (R36) has no mapping for.
- Where: `draftsmith/deliverables/cost.py::_cents` —
  `value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)` under the default
  `decimal` context (`prec=28`). When the unrounded product needs more than
  28 significant digits (≈ 1e26 USD and up), `quantize` raises
  `InvalidOperation` rather than rounding. Nothing catches it.
- Repro (offline):
  ```python
  component = {"kind": "lambda_function", "name": "f", "summary": "s",
               "memory_mb": 10240, "est_invocations_per_month": 10**18,
               "avg_duration_ms": 10**18}
  estimate(design_with(component), SnapshotPricingSource())
  # -> decimal.InvalidOperation escapes; 10**18 x 1000 ms still prices fine
  ```
  Measured: `10**18 × 1000 ms` prices (1.67e14 USD); `10**18 × 10**18 ms`,
  `10**30`, and `2**63` all raise. DynamoDB at `10**20` stays finite (fewer
  multiplied terms).
- Root cause is upstream of the arithmetic: R14 gives `est_*` and
  `avg_duration_ms` **no upper bound**, so the model layer forwards any
  integer. Suggested fix (coder's call, ideally both): (a) catch
  `InvalidOperation`/`Overflow` in `estimate()` and record the component as
  unpriced — the taxonomy has no fitting reason today (see S13), `usage_dependent`
  is the least-wrong; and/or (b) bound the usage fields at the model (R14
  change — see S13).
- Test: `tests/test_r21_r24_cost.py::TestAdversarial::test_absurd_magnitudes_never_raise`
  (`xfail(strict=True)`, 3 params).

### BUG-5 — negative usage values price to negative dollars and offset the total

- Severity: medium (cost-masking vector; the same class as spend-sentinel's
  BUG-3, which was fixed there by failing closed).
- Where: `draftsmith/deliverables/cost.py` — every usage-driven formula
  multiplies `Decimal(value)` straight through; `_usage` rejects only `None`.
  R14's table pins lower bounds for `count`, `size_gb`, `allocated_storage_gb`
  and a range for `memory_mb`, but **none for `est_*`/`avg_duration_ms`**, so
  the models accept negatives and the mapper prices them.
- Repro (offline):
  ```python
  {"kind": "s3_bucket", "name": "neg", "summary": "s", "est_storage_gb": -1000}
  # -> priced at -23.00 USD; an SQS queue with -10**9 requests -> -400.00;
  #    a Lambda with -10**9 invocations -> -16,866.70; all reduce the total
  ```
- Expected: an honest estimate never carries a negative monthly figure. Two
  spec-consistent fixes: reject negatives at the model (`ge=0` on the usage
  fields — an R14 amendment) or treat them as unpriced in the mapper
  (needs a reason; see S13). The test asserts the invariant only
  (`monthly_usd >= 0` and `total >= 0`), so either fix turns it green.
- Test: `tests/test_r21_r24_cost.py::TestAdversarial::test_negative_usage_never_prices_negative`
  (`xfail(strict=True)`, 4 params).

No bugs in the harness, the vendoring, the snapshot, or the formulas: every
R21 formula matched snapshot-computed cents on every parametrization, the
priority order held in all conflict cases, and AC8's `other` semantics are
exactly what the spec says (A-f1 was the right call).

## Spec ambiguities / notes for the pm-planner (continuing S1–S11)

- **S12 (R14 usage-field bounds — root cause of BUG-4 and BUG-5)**: R14 bounds
  every sizing field except the usage estimates. Recommend `≥ 0` on all
  `est_*` fields and `avg_duration_ms`, plus an upper bound (AWS's own
  Lambda timeout caps `avg_duration_ms` at 900 000; a per-month invocation
  count above ~10^15 is not a real estimate). With bounds at the model, BUG-4
  and BUG-5 both become validation failures that take the R4 repair path —
  exactly the fail-closed shape the rest of the design uses.
- **S13 (R23 taxonomy has no reason for invalid usage)**: if the pm-planner
  prefers a mapper-level fix, the closed four-reason enum needs a fifth value
  (or a documented decision to reuse `usage_dependent` for "unusable
  estimate"). The renderer (R26) and the harness checkers would need nothing
  else.
- **S14 (A-f2, R19 "adjusted only for package paths")**: the vendored loader
  gained `price_keys()`. It is recorded in NOTICE, the copied members are
  unchanged (pinned by the hash on `source.py` and the value-level snapshot
  checks), and the alternative is a second file reading private tables. I
  tested it; the reviewer should ratify the deviation in the spec text.
- **S15 (A-f3, the stand-in vocabulary)**: `placeholder_vocabulary()` now
  duplicates snapshot-derived data and is asserted equal to it. That equality
  test will fail the day the snapshot changes and the stand-in doesn't —
  which is the point, but it means the increment-4 wiring must delete the
  stand-in and my `TestVocabularySeam` tests together, as the coder notes.
- **S16 (R17 "all three deliverables render without error")**: not assertable
  until increment 3; the harness's `check_every_component_priced_or_unpriced`
  covers the cost half today. The other two checks should be added to
  `structural_failures` when `archdoc.py`/`bundle.py` land.
- **S17 (harness `check_stage_sequence` and the "one repair" rule)**: the
  checker accepts *any* one repeated stage when `expects_repair` is set, not
  specifically the stage the scenario repairs. Fine for scenario (d), which I
  pin directly (exactly two `candidate_set` calls), but a future repair
  scenario for DESIGN would want the checker to name the stage.

## Untestable in this increment

- R17's "all three deliverables render" and AC8's "`cost-estimate.md` renders
  with the unpriced list": renderers are increment 3.
- R18's live replay itself: no adapter exists; the gate semantics are fully
  covered, and the placeholder cannot call anything.
- AC14's live half (`live_eval` tests executing under the flag with creds):
  needs increment 5.

## How to run

```bash
cd /home/claude/ds-i2
python3 -m pytest                    # 1067 passed, 2 skipped, 7 xfailed
ruff check .                         # clean
python3 -m mypy                      # clean
```
