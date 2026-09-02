# PR review — feature/ds-i2 (increment 2: eval harness R17–R18, pricing & cost R19–R24)

Reviewer: pr-reviewer-agent
Date: 2026-09-02
Scope: `git diff feature/ds-i1...feature/ds-i2` — the eval harness and four
golden scenarios, the vendored pricing protocol/loader and extended snapshot,
the R21–R24 cost mapper, and the wired R8 vocabulary seam. Judged against
R17–R24, AC7/AC8, and the Security considerations. R25+ are later increments.
The spec is not modified; where it needs to move I say exactly what.

**Verdict: APPROVE WITH FIXES MADE.** Both open bugs reproduced and fixed
(BUG-4 turned out wider than reported), all 7 strict-xfails converted to
regressions plus a never-raises sweep; one harness weakness (S17) fixed as an
[IMPROVE]. R19/R20/R21/R22/R23 all verified independently; rates are
plausible with one staleness flag for the owner's checkpoint.

## Verification

| Check | Reported | Verified before fixes | After fixes |
| --- | --- | --- | --- |
| pytest | 1067 passed, 2 skipped, 7 xfailed | matches | **1088 passed, 2 skipped, 0 xfailed** |
| ruff | clean | clean | clean |
| mypy (strict, 22 files; harness under `--strict` separately) | clean | clean | clean |

Xfail reconciliation (the coordinator's question): the report's prose says
"the three open increment-1a bug markers … plus 7 new", but the suite carried
exactly **7** xfails, all BUG-4/BUG-5 — no increment-1 marker survived my
de-xfailing on `feature/ds-i1`. The sentence is stale prose from before that
merge ([NIT] below); the numbers were right.

Verified beyond the suite: `source.py` byte-identical to spend-sentinel's
(`diff` empty); `snapshot.py` differs only in paths, docstrings, and the
`price_keys` addition; every original spend-sentinel table/value present
verbatim in all three regions with exactly the ten R20 pairs added per region
(scripted diff against `/home/claude/spend-sentinel`'s snapshot); all nine R21
formulas read line by line against the spec text; half-up rounding
discriminated from banker's on the real ALB `16.425 → 16.43` case and
`total == Σ rounded` where the raw sum differs; snapshot-derived vocabulary
equal to the stand-in; the two blocker repros plus sizing-field variants.

## The BUG-4/5 ruling: fix location

**Mapper-level fail-closed into the existing `usage_dependent` reason (option
a), plus the magnitude guard from option b — not a raised Decimal precision.**

- A fixed local precision cannot fix BUG-4: Python ints are unbounded and R14
  caps only `memory_mb`, so no `prec` survives `count=10**400`. What
  `quantize` needs is a *magnitude bound*, and once one exists the default
  28-digit context is already safe (1e15 USD is 17 integer digits).
- `usage_dependent` is the honest reading — "the figure this estimate depends
  on was not credibly established" — for both a negative estimate and one that
  prices past a thousand trillion dollars a month. It keeps R23's enum closed
  (S13 needs no fifth value) and the renderer/harness need nothing new.
- The guard is on the **computed component figure**, because the defect is
  wider than the report: `count`, `size_gb`, and `allocated_storage_gb` are
  lower-bounded only, and `count=10**40` on an EC2 instance raised the same
  `InvalidOperation`. A per-usage-field cap would have left that open.
- Negatives are checked per field in `_usage`, before any rate lookup, so
  R23's priority order is unchanged — and a negative term can no longer hide
  behind a positive one (`-5 ms × 1000 invocations` netted to `0.00`).
- Priority note: a component with both an absurd magnitude and a missing rate
  reports `rate_not_in_snapshot` (rates are fetched before the figure exists).
  That is correct and documented.

**For the PM (S12/S13, not amended here):** R14 should bound the usage fields
`≥ 0` and cap `avg_duration_ms` at 900 000 (Lambda's own timeout) and the
`est_*` counters at something like 10^15; with model-level bounds these become
R4 repair failures, the shape the rest of the design uses, and the mapper
guard becomes defense in depth rather than the primary control. R23 should
gain one sentence ratifying `usage_dependent` for "not credibly established".

## Findings

### [BLOCKER] BUG-4 + BUG-5 — ✅ fixed (d287941)

Reproduced both exactly as reported, plus the sizing-field variant. Fix per the
ruling above. De-xfailed all 7 markers and pinned the chosen outcome (unpriced,
`usage_dependent`, total 0); added sizing-field variants, a cap-boundary test,
the negative-hides-behind-positive case, and **a property-style sweep**: every
kind × every integer field × {0, −1, −10^9, 1…10^400, null} × three regions
(incl. an unsupported one) — `estimate()` never raises, every component is
accounted for, totals are finite, non-negative, and equal Σ rounded.

### [IMPROVE] S17 — repair-scenario sequence checker was order-insensitive — ✅ fixed (2ac6ba6)

`check_stage_sequence` compared the post-interview tool tail as a *set* when
`expects_repair` was set, so `[selection, candidate_set, final_design,
candidate_set]` passed. A stage-ordering regression in a repair scenario would
have been invisible to the harness; scenario (d) was only safe because the
tester pins its two `candidate_set` calls directly. Now: the pinned order with
exactly one **adjacent** repeat (which is what an R4 repair looks like on the
wire). Pinned with three rejected shapes and the real run accepted.

### [NIT] Rate plausibility — one staleness flag for the owner's checkpoint

All ten pairs are real list prices and internally consistent across regions:
Lambda `$0.0000166667`/GB-s + `$0.20`/M ✓; S3 Standard `$0.023` ✓; SQS
`$0.40`/`$0.50` ✓; CloudWatch Logs `$0.50` ingest / `$0.03` storage, eu-west-1
`$0.57` ✓. **DynamoDB on-demand `$0.25`/M reads and `$1.25`/M writes are the
pre-November-2024 prices** — AWS halved on-demand request pricing then
(`$0.125` / `$0.625`; storage stayed `$0.25`). eu-west-1's `0.283`/`1.4135`
carry the same vintage. Not wrong for a versioned snapshot dated in `meta`,
but the owner should decide whether to refresh at the increment-3 checkpoint.

### [NIT] Test report prose mentions "three open increment-1a markers"

Stale; there were none. Worth one line in the final report so the ledger reads
clean.

### [NIT] `CostEstimate.total_monthly_usd` is re-quantized

`_cents(total)` on a sum of already-quantized values is a no-op. Harmless.

### Judgments endorsed (no change)

- **A-f1 (AC8 `other` semantics):** built to the spec — `other` is checked
  before the region, so it keeps `service_not_in_snapshot` in `ap-southeast-2`,
  exactly as AC8 pins; the assignment note was the one in error.
- **A-f2 (`price_keys` on the vendored loader): blessed.** R19 says "adjusted
  only for package paths", and this is one added method — recorded in NOTICE,
  no copied member changed (the `source.py` hash and value-level snapshot
  checks pin that), and the alternative is a second file reading private
  tables to satisfy R44. The PM should ratify the wording (S14).
- **A-f3 (stand-in vocabulary kept, asserted equal):** correct for now; it
  must be deleted with the increment-4 wiring, together with
  `TestVocabularySeam`, as both the coder and tester say.
- **A-f4 (`SnapshotSource` structural protocol in `cost.py`):** the right
  R44-compliant way for `deliverables` to see `supported_regions`/`meta`.
- **A-f5 (breakdown terms rounded for display, component from the raw sum):**
  the R22 invariants that matter — component-level half-up, total = Σ rounded
  — are exact and tested.
- **A-f7 (snapshot re-emitted with sorted keys):** value-level "verbatim" is
  the meaningful reading; verified.

### [PRAISE] The harness is a real harness

Scenarios are data, the runner is generic, the checkers are individually
falsifiable (`TestStructuralCheckersReportFailures` proves each catches what
it claims), error entries can be spliced anywhere in a script, and the trace
carries stage-before/after per engine call. The tester's byte-identical
trace/session/calls assertion across two runs is the determinism proof R46
will need.

### [PRAISE] R22 tested the way rounding should be

A precondition-guarded real `.005` case that discriminates half-up from
banker's, a case where `Σ rounded ≠ round(Σ raw)`, no `float(` in the mapper
by grep, and Decimal types asserted on every money value.

### [PRAISE] Vendoring done honestly

Hash-pinned protocol, table-by-table value manifest, NOTICE with both the
branch head and the last-touch commit, and the one deviation named rather
than hidden.

## Overall increment-2 assessment

The formulas, taxonomy, rounding, and vendoring are exactly to spec, and the
harness will do the job the eval requirement asks of it. Both bugs were the
same class as spend-sentinel's — model-valid extremes reaching Decimal math —
and the root cause is a spec gap (R14 bounds) rather than a coding error; the
mapper is now total over every model-valid design, proven by sweep. The one
thing the owner must look at is the DynamoDB vintage. Ready to merge; the two
PM notes (R14 bounds, R23 wording) do not block the code.

## Review commits on this branch

| Commit | What |
| --- | --- |
| d287941 | review: fail closed on absurd magnitudes and negative usage (BUG-4, BUG-5) |
| 2ac6ba6 | review: make the repair-scenario sequence checker order-sensitive (S17) |

Post-fix status: `python3 -m pytest` → 1088 passed, 2 skipped, 0 xfailed;
`ruff check .` clean; `python3 -m mypy` (strict, 22 files) clean.
