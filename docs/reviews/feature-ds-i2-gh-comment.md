## Review: increment 2 (eval harness + pricing & cost) — **Approve, with fixes pushed**

Full review in `docs/reviews/feature-ds-i2.md`. Both open bugs reproduced and fixed; all 7 strict-xfails now pass as regressions. **1088 passed, 0 xfailed**, ruff + strict mypy clean.

### Fixed

- **[BLOCKER] BUG-4 + BUG-5** (d287941). BUG-4 is **wider than reported**: `count`/`size_gb`/`allocated_storage_gb` are lower-bounded only, so `count=10**40` on an EC2 instance raised the same `InvalidOperation`. **Ruling on location:** mapper-level fail-closed into the existing `usage_dependent` reason ("not credibly established"), with the guard on the *computed component figure* (cap 1e15 USD) — a raised Decimal precision cannot help against unbounded ints. Negatives are rejected per field before rate lookups, so R23's priority order holds and a negative term can no longer net against a positive one. Added a property-style sweep: every kind × every integer field × {0, negatives, 1…10^400, null} × 3 regions — `estimate()` never raises, every component accounted for. *PM:* R14 needs `≥ 0` and upper bounds on the usage fields (S12); R23 should ratify the `usage_dependent` reading (S13).
- **[IMPROVE] S17** (2ac6ba6): the repair-scenario sequence checker compared the tool tail as a *set*, so a stage-ordering regression was invisible to the harness. Now requires the pinned order with exactly one adjacent repeat; three wrong shapes pinned as rejected.

### Verified independently

`source.py` byte-identical to spend-sentinel's; every original snapshot table/value verbatim in all three regions with exactly the ten R20 pairs added; all nine R21 formulas line by line; half-up vs banker's on the real `16.425` case; `total == Σ rounded`; vocabulary seam byte-stable. **A-f2 (`price_keys`) blessed** — one recorded method, no copied member changed; PM should ratify the R19 wording.

### Rates

All plausible list prices — except **DynamoDB on-demand `$0.25`/`$1.25` per M are the pre-Nov-2024 figures** (AWS halved them). Not wrong for a dated snapshot; owner's call at the checkpoint.

### Comments

Stale "three increment-1a markers" sentence in the test report (there were none — reconciled); redundant re-quantize of the total.
