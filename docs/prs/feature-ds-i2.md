# PR: draftsmith increment 2 — eval harness + pricing & cost (R17–R24)

Branch: `feature/ds-i2` → `main` (built on `feature/ds-i1` with the reviewer's
BUG-1/2/3 fixes and both R44 rulings)
Spec: `docs/specs/draftsmith-v1.md` (APPROVED, with the 2026-08-28 amendment)

## Summary

Part A — the eval harness and the four R17 golden scenarios as **scenario data
+ runner + structural-check helpers** (the tester writes the assertions), with
R18's live-replay gate. Part B — spend-sentinel's pricing protocol and snapshot
vendored with provenance, the snapshot extended with the ten R20 serverless
pairs in all three regions, the R21–R24 cost mapper, and the increment-3
vocabulary seam wired so prompts enumerate the real snapshot. No Markdown
renderers (R25/R26 are next), no Terraform, no web.

## Requirements coverage

| Req | Where | Notes |
| --- | --- | --- |
| R17 | `tests/evals/harness.py` (`Scenario`, `load_scenario`, `build_script`, `run_scenario`, `EvalRun`, `check_*`, `structural_failures`); `tests/evals/scenarios/{three_tier_web_app,serverless_api,vague_user_forced_complete,repair_retry}.json` | Scenarios (a)–(d) exactly as listed; each is an ordered `FixtureLLMClient` script expressed as stage payloads + user answers. All four run end-to-end offline through `Engine` with zero structural failures. Checks are structural only: stage sequence + pinned tool order, candidate count 2–3, kinds in the closed enum, region in the snapshot, all five pillars, every component priced-or-unpriced-with-reason (via the R21 mapper), and the R11 forced-complete path for (c). "All three deliverables render" waits for R25–R31. |
| R18 | `harness.py::live_evals_enabled`, `live_skip_reason`, `run_scenario_live`; `pyproject.toml` marker; CI `-m "not live_eval"` | Gate opens only when `DRAFTSMITH_LIVE_EVALS=1` **and** a provider credential var is set; `live_skip_reason()` names the gate for `pytest.skip`. `run_scenario_live` replays a scenario's user answers against any `LLMClient` and selects the first proposed candidate; it needs an increment-5 adapter to actually run. CI already deselects the marker. |
| R19 | `draftsmith/pricing/source.py` (verbatim copy, diff-verified), `pricing/snapshot.py` (vendored), `NOTICE` | `NOTICE` records source project, commit `f75e519` (2026-08-28) / last-touch `355c846` (2026-08-27), vendoring date, and exactly what changed. spend-sentinel is not a dependency. |
| R20 | `draftsmith/pricing/data/pricing_snapshot.json` | Every spend-sentinel table/key kept verbatim (asserted table-by-table when generating); exactly the ten pairs added in `us-east-1`, `us-west-2`, `eu-west-1`; `meta.version` 2026.09.0, `snapshot_date` 2026-09-02, five pricing-page URLs appended to `meta.sources`, notes record the extension and the "free tiers ignored" rule; emitted with sorted keys (byte-stable). **Owner sanity-checks the rates at the checkpoint.** |
| R21 | `draftsmith/deliverables/cost.py::_price_component` | The nine formulas verbatim (730 h, M = 1e6), including `multi_az` ×2 and Lambda `(memory_mb/1024)·(ms/1000)·invocations·gb_second + invocations/M·requests_per_million`. Smoke-verified to the cent for every priced kind. |
| R22 | `cost.py::_cents`, `estimate` | Decimal end to end (ints converted via `Decimal(int)`, never float); each component quantized `ROUND_HALF_UP` to cents; total = sum of rounded components (A4). |
| R23 | `cost.py::UnpricedReason`, `_price_component`, `_usage`, `_Rates` | Closed four-reason enum; priority region → other → usage_dependent → rate (usage checked before any rate lookup). Verified: region beats both usage and rate; `other` keeps `service_not_in_snapshot` even in an unsupported region (AC8). Nothing dropped. |
| R24 | `cost.py::estimate` (`region_supported`) | Region checked against `supported_regions` at estimate time; unsupported → everything priceable becomes `region_not_in_snapshot`, `total 0.00`, no exception. |
| R8 seam | `stages/vocabulary.py::VocabularySource`, `vocabulary_from_source`; `pricing/snapshot.py::price_keys` | The DESIGN/INTERVIEW prompts now enumerate the real snapshot (12 EC2 types, 6 EBS, 12 `engine:class`, 2 LB types, 3 regions). Byte-stability kept: the snapshot-derived vocabulary equals the stand-in exactly today (asserted). |

## Assumptions (flagged)

- **A-f1 (R23 vs the assignment note)**: the assignment's example "`other`
  kind in an unsupported region → region wins" contradicts the spec — R23 rule
  1 applies to "every *otherwise-priceable* component" and AC8 pins that
  `other` "still gets `service_not_in_snapshot`" in `ap-southeast-2`. Built to
  the spec; flagged so nobody is surprised by the AC8 assertion.
- **A-f2 (one method added to the vendored loader)**: R19 says `snapshot.py` is
  adjusted "only for package paths". It also gained `price_keys(region,
  service_key)`, because R8 needs the snapshot's keys enumerated and no other
  subpackage may reach into its private tables (R44: `stages` cannot import
  `pricing`; `pricing` cannot import `core.models` to build a
  `DesignVocabulary`). The addition is recorded in `NOTICE`; no copied member's
  behavior changed. If the reviewer prefers a strictly verbatim loader, the
  alternative is a separate `pricing/keys.py` reading the same tables — same
  deviation, one more file.
- **A-f3 (the stand-in stays)**: the assignment asked to *replace* the
  placeholder module, but the tester's suite (which must stay green) imports
  `placeholder_vocabulary` and pins its wording, and `DefaultStageProvider()`
  with no argument must keep working. So `vocabulary_from_source` is added
  alongside it and the stand-in is asserted equal to the snapshot-derived
  vocabulary today. It should be deleted when the web wiring (increment 4)
  builds the vocabulary for every production caller; the tester's
  `TestVocabularySeam` tests go with it.
- **A-f4 (deliverables' pricing view)**: `deliverables` may import only the
  pricing *protocol*, yet R24 needs `supported_regions` and the estimate needs
  snapshot provenance. `cost.py` defines a structural `SnapshotSource`
  protocol (`get_rate` + `supported_regions` + `meta`) that the vendored
  `SnapshotPricingSource` satisfies; callers hand in the concrete object.
- **A-f5 (breakdown rounding)**: each formula term in `PricedComponent.breakdown`
  is rounded to cents for display, while the component's `monthly_usd` is the
  rounded *unrounded* sum — so terms can differ from the component by a cent.
  The totals R22/A4 pin (component-level rounding, total = sum of rounded
  components) are exact.
- **A-f6 (harness home and typing)**: the harness lives in `tests/evals/`
  (R17's location); it is not in `mypy`'s `files`, but it type-checks clean
  under `mypy --strict` and is ruff-linted with everything else. I did not add
  it to the mypy config to avoid type-checking the tester's future
  `tests/evals/test_*.py`.
- **A-f7 (snapshot key order)**: R20's "verbatim" is honored at the table/key/
  value level; the file is re-emitted with sorted keys (a byte-level change) so
  regeneration is stable.
- **Owner rate decision (increment-2 checkpoint)**: DynamoDB on-demand request
  rates updated to the post-November-2024 list prices (50% cut) —
  `read_per_million` 0.125 / `write_per_million` 0.625 in us-east-1 and
  us-west-2, 0.1415 / 0.70675 in eu-west-1 (the 1.132× uplift preserved);
  `storage_gb_month` unchanged; source added to `meta.sources`. The suite
  computes expected cents from the snapshot, so no test changed (1088 passed).
- **A-f8 (regional serverless rates)**: eu-west-1 DynamoDB and CloudWatch
  Logs rates are set ~13% above us-east-1 per the public pages; Lambda, S3
  Standard first tier, and SQS are the same across the three regions.

## What the tester needs

- **Harness API** (`tests.evals.harness`): `run_scenario(name | Scenario |
  path, source=None) -> EvalRun` (offline, one line per scenario;
  `SCENARIO_NAMES` lists the four); `EvalRun.session / .design / .candidates /
  .client.calls / .trace / .stage_sequence / .tool_sequence`;
  `structural_failures(run, source=None) -> list[str]` plus the individual
  `check_stage_sequence`, `check_candidate_count`, `check_kinds_closed`,
  `check_region_in_snapshot`, `check_five_pillars`,
  `check_every_component_priced_or_unpriced`, `check_forced_complete`;
  `build_script(scenario)` returns a `list[LLMResponse | LLMError]` so a test
  can splice in an `LLMError`; `load_scenario`, `load_all_scenarios`,
  `default_source()`; R18: `live_evals_enabled()`, `live_skip_reason()`,
  `run_scenario_live(scenario, client)`.
- **Cost API** (`draftsmith.deliverables.cost`): `estimate(design, source) ->
  CostEstimate` (`region`, `region_supported`, `priced: PricedComponent[]` with
  `breakdown: CostLineItem[]`, `unpriced: UnpricedComponent[]`,
  `total_monthly_usd`, `snapshot_version`, `snapshot_date`); `UnpricedReason`;
  constants `HOURS_PER_MONTH`, `MILLION`.
- **Pricing API**: `draftsmith.pricing.snapshot.SnapshotPricingSource()` —
  `get_rate`, `supported_regions`, `price_keys`, `meta` (`.version`,
  `.snapshot_date`, `.sources`); `draftsmith.stages.vocabulary.
  vocabulary_from_source(source)`.
- AC7 and AC8 are assertable now (expected cents should be computed **from the
  snapshot**, per T8); AC14's offline half is assertable; its live half and
  the "deliverables render" clause of R17 wait for later increments.

## How to run

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check .            # clean
.venv/bin/python -m mypy          # clean (strict, 22 files)
.venv/bin/python -m pytest        # 799 passed, 1 skipped (existing suite unchanged)
```

Verified by hand: every R21 formula against hand-computed cents from the
snapshot (EC2 60.74, EBS 24.00, RDS Multi-AZ 116.62 with breakdown
105.12 + 11.50, NAT 65.70, ALB 16.43, Lambda 18.67, DynamoDB 7.50, S3 11.50,
SQS 1.50; total 322.66 = sum of rounded); all four unpriced reasons and the
priority conflicts (region beats usage and rate; `other` keeps
`service_not_in_snapshot`); eu-west-1 regional rate; unsupported region never
raises; snapshot-derived vocabulary equals the stand-in; the four scenarios
end-to-end with zero structural failures, the forced-complete path taking 8
interview calls, and the repair scenario issuing exactly two `candidate_set`
calls with the R4 template in the second; R44 boundaries (incl. the new
subpackages) by AST walk; the existing 794-test suite green (now 799 with the
tester's parametrized boundary tests seeing the new packages).

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01B5czSz3uY2q2uiiJiCC3iT
