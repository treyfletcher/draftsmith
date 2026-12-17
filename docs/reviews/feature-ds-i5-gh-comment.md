## Review: increment 5 — R40–R43, R18, T14 ✅ Approve

Full review: [`docs/reviews/feature-ds-i5.md`](docs/reviews/feature-ds-i5.md)

**5 [BLOCKER] · 2 [IMPROVE] · 2 [NIT] · 4 [PRAISE]** in 7 pinned `review:` commits. **2,450 passed, 0 xfailed**, ruff + mypy strict clean.

### Blockers

- **BUG-9** — the class-name guard accepted an AWS access key id. The `Error` suffix wasn't enough: a probe found `AKIAIOSFODNN7EXAMPLEError` rendered verbatim into a 502. It now bounds uniform-case runs, checked against 60 real exception names.
- **BUG-10** — public `classify_failure` interpolated its input unsanitized. **My first fix regressed classification**: that name is both matched against our tables *and* printed, so sanitizing before the match demoted `ProfileNotFound` from auth to retryable. Caught by the pin, not by reasoning.
- **BUG-11** — the case study claimed 1,966 tests against 2,460, and "0 known bugs" against two open `xfail`s. **Three defects were credited to the reviewer that the tester found.** All 20 now listed right.
- **R18's live replay could never have passed** — it graded every run against a call log nothing wrote to, unnoticed because the test skips without credentials. Now recorded, fairly graded, exercised offline each CI run.

### Rulings

- **A-k9** — coder's edit **ratified as an acceptable exception**, as is the tester's fix.
- **S31** — adopt the tester's rule, plus a clause covering *reviewers* editing tester tests.
- **S30/A-k6** — rename `fixture` → `demo`; R43 must say what it selects. That client's self-disclosure is a safety property.
- **S32** — amend R42, but *not* as "sanitize your inputs": sanitize where a value enters a message, never before it is matched.
- **S33/S34** — release notes must say the wire contract is unverified; no doc may claim what no test checks.

### Whole-project

No dead code, no drift; layering held. **Three times in five increments a check reported green while structurally unable to fail** — v1's characteristic defect, and the top v2 fix.

**Ship it.**
