## Review: increment 4 (web app) — **Approve, with fixes pushed**

Full review in `docs/reviews/feature-ds-i4.md`. **1961 passed, 0 xfailed**, ruff + mypy clean.

### Fixed

- **[BLOCKER] S24 — CI silently skipped 148 tests** (754ab2c). With `python-hcl2` unimportable the suite goes **1947 → 1798 passed and still exits green**: the module-level `importorskip` collects zero and `-q` hides it. CI installs exactly `.[dev]`, which lacked the dep — so every run since increment 3 was green while missing R29's containment property, the only mechanised check behind "Terraform injection fails closed". **Same family as increment 3's count-1 fixture hole — second occurrence of a CI check that cannot fail.** Canaries couldn't close it (a skip is still green), so I fixed the cause: declared the dep, made the import hard.
- **[BLOCKER] BUG-8** (62b04b0): with `extra="forbid"` the reported *location* is the caller's key, echoed verbatim (reproduced with a 500-char key and `<script>`). Now counted, not named; any non-identifier location component becomes `<field>`.

### S26 ruling — fix it (2f1f6e7)

Severity is low under the spec's posture (localhost, single user, input disabled in flight). But I built the real race the tester could only model, and it **silently loses an update: both callers get 200, one answer never reaches the store**. A per-session lock in the web layer fixes it, changes nothing for a single user, and the new racing test fails without it.

### Other rulings

S25 split **acceptable**, but R42 is load-bearing — carry into increment 5. S27/S28 **acceptable as built**. S29 **not a real risk**: 200 churned sessions leave 1 resident entry, so the cap is the bound, not the sweep.

**Praise:** audited `app.js` by hand — every dynamic string is `textContent`, the only `href` a server constant in an encoded path. Headers verified on every response class, forced 500 included.
