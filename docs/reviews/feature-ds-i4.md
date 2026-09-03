# PR review — feature/ds-i4 (increment 4: the web app, R32–R39)

Reviewer: pr-reviewer-agent
Date: 2026-09-03
Scope: `git diff feature/ds-i3...feature/ds-i4` — the session store, the app
factory, the JSON API with its error mapping and commit discipline, the
deliverable downloads, the vanilla-JS chat page, and the security-header
middleware. Judged against R32–R39, R44/R45/R46, AC5/AC6 and the Security
considerations. R40–R43 are increment 5. The spec is not modified; where it
needs to move I say exactly what.

**Verdict: APPROVE WITH FIXES MADE.** One CI-integrity defect (S24) fixed at
its root, BUG-8 fixed, and S26 ruled on and fixed with a test that actually
races. The web layer itself is well built: I could not find a route where a
failure leaves the store mutated or an orphan slot, and every header,
traversal and DOM-sink probe I ran came back clean.

## Verification

| Check | Reported | Verified before fixes | After fixes |
| --- | --- | --- | --- |
| pytest | 1947 passed, 3 skipped, 1 xfailed | matches exactly | **1961 passed, 3 skipped, 0 xfailed** |
| ruff | clean | clean | clean |
| mypy (strict, 30 files) | clean | clean | clean |

## S24 — the CI blind spot, fixed at the root (754ab2c)

**This is the same family as increment 3's count-1 fixture hole, and it is the
second occurrence: a CI check reporting success while structurally unable to
see a class of defect.** Increment 3's was a fixture set that never exercised
`count == 1`; this one is a dependency that CI never installs.

Reproduced precisely. With the parser unimportable the suite goes **1947 → 1798
passed and still exits green**; `tests/test_r27_r30_terraform.py` collects
*zero* and emits one anonymous `SKIPPED [1]` line that `addopts = "-q"` does not
print. The lost coverage is not peripheral — it is every R27 registry
assertion, the whole R28 slug/dedup matrix, and the R29 containment property
that is the only mechanised check behind the Security section's "Terraform
injection fails closed" claim. Since `pyproject.toml`'s `dev` extra is exactly
what CI installs, **every CI run of this repo since increment 3 has been green
on a suite silently missing 148 tests.**

The tester's canaries were the right instinct but could not close it: in an
environment without the dependency they *skip*, and a skip is still green. So I
fixed the cause rather than the symptom —

- `python-hcl2` is now a declared `dev` dependency (pure Python, no native
  build, test-only);
- the module-level `importorskip` is gone: the module imports the parser
  outright, so a missing parser is a **loud collection error**. Verified: with
  the parser blocked the run now errors at collection instead of quietly
  subtracting.
- the integrity canaries are re-pointed: the gated-module registry is empty *by
  design* (a module-level gate is what made this possible), three suites carry
  collection floors, and a new test pins that the parser stays in the extra CI
  installs.

**For the PM:** the spec's Dependencies list should name `python-hcl2` among
the dev deps, and A-h9's "dev-only local install, deliberately not in
pyproject" should be retired — it is what produced this.

## The S26 ruling: fix it (2f1f6e7)

**Severity is genuinely low under the spec's posture** — localhost-only, no
auth, single user, `serve()` refuses non-loopback, and R38's page disables
input while a request is in flight, so the intended client cannot overlap
requests on one session. That is why the tester filed a flag rather than a bug,
and I agree with that call.

**I fixed it anyway, for three reasons.** First, I was able to build the race
the tester could only model — two threads with a barrier inside the engine —
and it reproduces a *silently lost update*: both callers receive 200, only one
answer reaches the store. A client being told its message was accepted while
the stored state drops it is a correctness wart, not just a concurrency
nicety. Second, the fix is contained entirely in the web layer: a per-session
lock around the read-modify-write, no core-model version field that R37's
byte-comparison tests would then have to accommodate, and no observable change
for the single-user case (zero contention). Third, having a real racing test
makes the fix verifiable rather than speculative — I confirmed by mutation that
the test fails without the lock.

Applied to all three engine/cache-mutating routes. Different sessions never
contend; the lock registry is pruned on a failed create and bounded by the
store cap regardless. The tester's modelling test is kept (renamed) to document
why the lock exists.

**For the PM:** R33/R37 should state the concurrency posture. It is now "one
session's requests serialize", which deserves a sentence rather than being an
implementation accident.

## Findings

### [BLOCKER] S24 — CI silently skipped 148 tests — ✅ fixed (754ab2c)

Above. Filed as a blocker rather than an improvement because the missing
coverage includes a security property, and because a green CI that cannot fail
is worse than a red one.

### [BLOCKER] BUG-8 — a 422 reflected a client-supplied field name — ✅ fixed (62b04b0)

Reproduced with a 500-char key and with `<script>alert(1)</script>`. With
`extra="forbid"` (A-j7) the *location* pydantic reports for an unexpected field
is the key the caller chose, so the handler echoed it verbatim, contradicting
its own docstring. Bounded and not XSS (`textContent` under `default-src
'self'`), but R36's no-echo posture should be uniform.

Unexpected fields are now reported by count (`body: 2 unexpected fields (not
permitted)`); declared, model-derived locations are still reported, so the
message stays useful for real mistakes. Hardened one step past the report: any
location component that is neither an identifier nor a list index becomes
`<field>`, so a future model with dict-keyed fields cannot reopen it.
De-xfailed and parametrized over five hostile key shapes plus three companions.

### [IMPROVE] S26 — lost update on overlapping requests — ✅ fixed (2f1f6e7)

Above.

### S25 — 502 sanitization is shape-only: **acceptable staging**

`handle_stage_error` flattens to one line and caps at 400 chars; *what* the
detail says is bound by R42 at the adapter, which lands in increment 5. I rule
this acceptable, and deliberately so rather than by default: the split is the
same one this codebase already uses successfully — R2 flattens at the taxonomy
(my increment-1 BUG-1 fix put that invariant in the base class, so no adapter
can produce a multi-line message), and R42 binds content. Layering shape at the
boundary and content at the source is correct design, not a gap.

What makes it acceptable *now* is that the only client of that path today is
`FixtureLLMClient`, and I verified the fixture path cannot produce a multi-line
or over-long message. **The caveat the PM should record (S25): R42 is
load-bearing, not belt-and-braces.** The increment-5 review must treat "adapter
messages never echo payloads, headers or credentials" as a blocking property,
because the web layer will not catch it.

### S27 — cache beside the session: **acceptable as built**

A-j3's reasoning is sound and I would have made the same call: ~5 KB of bytes
on the pydantic `Session` would bloat every deep copy R37 makes per request and
pull deliverable bytes into the very byte-comparison R37/AC2 asserts on. I
verified the eviction story the tester worried about: the cache prunes on each
generation, an expired session's downloads 404 rather than serving stale bytes,
and residency is bounded by the store cap (below). **PM:** R34 says "cached on
the session"; it should say "cached for the session", which is what every
observable behaviour already matches.

### S28 — empty messages accepted: **acceptable as built**

R36 pins a maximum and says nothing about a minimum. The engine is the layer
that decides what an empty answer means, the page refuses blank input
client-side, and inventing a server-side minimum would be unrequested
behaviour. Pinned as current behaviour by the tester, which is the right
treatment for an unstated rule. **PM:** one clause in R36 either way.

### S29 — TTL sweeps only on request: **not a real risk; the cap is the bound**

I checked this rather than reasoning about it. Churning 200 sessions through a
store with `max_sessions=5` leaves **1** resident entry: `put` purges before it
checks the cap, so memory between requests is bounded by the *cap*, never by
how long the process idles. A store full of dead sessions also still admits a
new one. So the guarantee is stronger than the tester's reading of it — TTL is
a liveness rule, the cap is the resource bound. **PM:** worth saying so in R33,
since the doc currently reads as though TTL were the bound.

### [NIT] `..` in a deliverable path appears to 200

`GET /api/sessions/{id}/deliverables/..` returns a session view — but that is
httpx normalizing the URL before it is sent (I confirmed the request line
carries the session path, with no `deliverables` segment at all). No server
behaviour is involved. Noting it because it looks alarming in a probe log and
someone will re-find it.

### [PRAISE] R38's textContent guarantee holds by construction

I audited `app.js` line by line rather than trusting the grep. Every dynamic
string goes through one `make()` helper that only ever assigns `textContent`,
or through an explicit `.textContent`. The three paths worth naming: error
rendering is `textContent` (and, after BUG-8, no longer carries a
caller-chosen substring); candidate cards and design components build
element-by-element with `createTextNode`/`textContent`; and the only `href`
construction is `sessionPath("/deliverables/" + encodeURIComponent(name))`
where `name` comes from the server constant `DELIVERABLE_NAMES` and the session
id is itself encoded — so the URL is always a relative `/api/...` path and can
never become `javascript:`. There is no sink to reach.

### [PRAISE] R39 has no gaps, including the ones middleware usually misses

Verified CSP + `nosniff` on `GET /`, static assets, a static 404, JSON 2xx,
404, 405, an unknown path, 422, 409 — and a **forced 500** from an unhandled
exception, which is exactly what A-j11's stack-wrapping exists for and what
`add_middleware` alone would have missed. The 500 body carried no exception
text.

### [PRAISE] Failure paths leave nothing behind

I went looking for orphan state on paths the tester did not cover, including
non-`StageError` crashes: a create that fails with `LLMTransportError`, a
create that raises `RuntimeError` mid-flight, and a deliverables generation
that crashes inside `build_bundle`. In every case the store was empty or
byte-identical, no cache entry was orphaned, and a subsequent download
correctly answered 409. A-j4's reserve-then-delete holds for `BaseException`,
not just the modelled error.

### [PRAISE] The tests would catch a one-character regression

Mutation-tested the pins the coordinator named, plus two more. All caught by
specific, well-named tests: CSP `frame-ancestors 'none'` → `'self'`; dropping
`nosniff`; the TTL comparison `<=` → `<`; handing the engine the stored object
instead of a deep copy; and the session-cap `>=` → `>`.

## Overall increment-4 assessment

The web layer is the most security-exposed surface in the project and it holds
up: one error body shape everywhere, headers with no exceptions, a page with no
unsafe sink to reach, downloads whose filenames are server constants, and
commit discipline that survived every failure path I could construct. The two
defects worth the name were both *outside* the feature code — a packaging gap
that blinded CI, and a concurrency assumption nobody had written down — which
is a good sign for the increment itself and a reminder that this project's
recurring risk is checks that cannot fail rather than code that is wrong.

Ready to merge. The five PM notes (dev-deps list, R33/R37 concurrency posture,
R34 cache wording, R36 minimum-length clause, R33 TTL-vs-cap wording) do not
block the code, but the S25 caveat should be carried into the increment-5
review, where R42 becomes load-bearing.

## Review commits on this branch

| Commit | What |
| --- | --- |
| 754ab2c | review: declare python-hcl2 so CI stops silently skipping 148 tests (S24) |
| 62b04b0 | review: stop reflecting client-supplied field names in a 422 (BUG-8) |
| 2f1f6e7 | review: serialize a session's read-modify-write commit (S26 ruling) |

Post-fix status: `python3 -m pytest` → 1961 passed, 3 skipped, 0 xfailed;
`ruff check .` clean; `python3 -m mypy` (strict, 30 files) clean.
