## Review: increment 6 — hosted mode, DynamoDB store, Lambda entry point (R47–R69) ✅ Approve with fixes made

Full review: [`docs/reviews/feature-ds-i6.md`](docs/reviews/feature-ds-i6.md)

**0 [BLOCKER] · 3 [IMPROVE] (all fixed) · 4 [NIT] · 5 [PRAISE]** in 3 `review:` commits. **4,090 passed, 0 failed** on 3.11/3.12/3.13 · browser 74 · `tests_dynamodb/` 51 (stand-in) · ruff + mypy strict clean.

**No defect found in the application code.** I could not make a hosted app reach a real model, cache anything session-specific, log anything a visitor typed, or leak AWS text. `python -m draftsmith.web` is byte-for-byte v1.

### Fixed

- **The `dynamodb` job guard passed on a job that could not fail.** It accepted *any* line ending `pytest tests_dynamodb` — including a YAML comment beside `run: python -m pytest tests_dynamodb || true`. Shown by editing `ci.yml`: every check in `tests/` stayed green. Now every pytest line must be exactly the whole-tree run; six samples as controls.
- **…and could not see `PYTEST_ADDOPTS`.** The tree exempts `-k` from its floor; `PYTEST_ADDOPTS: -k contract` in the job ran **42 of 51 tests, green**, with every guard passing. Now refused, with five samples.
- **The PR description still reported 6 failures** and a `dynamodb` job that "fails until that tree exists". A dated status paragraph now says what holds at the head.

> ⚠️ **Disclosure:** the two guard fixes edit the tester's `tests/test_dynamodb_suite_wiring.py`. Assertions added only; every original one kept.

### Does a green `dynamodb` job mean the double agrees with DynamoDB?

**Yes, now.** Pinned image, loopback-only endpoint, a floor that counts *selected* tests, every skip turned into a failure, contract cases that assert exact error codes. The two holes above were the remaining ways to make the job green without that being true. **Owner:** read the job log's last line once — it names the server that answered.

### For the PM

- **S43** — S37 allows red intermediate commits only on the zero-known-bugs test; Ordering's "count updated as the last step" makes them red on the count test too (verified at `d69aff4`). One of the two rules needs a word.
- **S42** (tester's, open) — one word in AC38 for the empty id.

### Out of scope

`tests/test_browser_suite_wiring.py` (v1) has both guard holes. Same fix, follow-up PR.

**CI has not run on the review commits — push and confirm the five jobs. Then ship it.**
