# PR review — feature/ds-i3 (increment 3: deliverables, R25–R31)

Reviewer: pr-reviewer-agent
Date: 2026-09-03
Scope: `git diff feature/ds-i2...feature/ds-i3` — the shared escaper, the
architecture-doc and cost-doc renderers, the Terraform skeleton registry with
its slugging and comment sanitization, the deterministic bundle, the skeleton
renderer for CI, and the now-live terraform job. Judged against R25–R31, R46,
AC6/AC9 and the Security considerations. R32+ are later increments. The spec is
not modified; where it needs to move I say exactly what.

**Verdict: APPROVE WITH FIXES MADE.** Both reported bugs reproduced — BUG-6
against a real Terraform-language engine — and fixed, with all 4 strict-xfails
converted to regressions. I also found and closed two **vacuous pins** by
mutation testing, and ruled on S18 with an implemented change. R26/R29's
containment properties hold under my own injection vectors.

## Verification

| Check | Reported | Verified before fixes | After fixes |
| --- | --- | --- | --- |
| pytest | 1599 passed, 2 skipped, 4 xfailed | 1598 passed, 3 skipped, 4 xfailed¹ | **1624 passed, 3 skipped, 0 xfailed** (1625/2 with a formatter on PATH) |
| ruff | clean | clean | clean |
| mypy (strict, 26 files) | clean | clean | clean |

¹ The one-test difference is environmental, not a discrepancy: the real
`fmt -check` test skips without a binary on `PATH` and passes with one. I
installed OpenTofu 1.8.5 and confirmed it passes.

## Terraform: what I got running, and the CI verdict

**I got a real Terraform-language engine running** — OpenTofu 1.8.5 from GitHub
releases (`releases.hashicorp.com` is 403 here, as the coder and tester found).

- **`fmt -check -recursive`: passes** on all five rendered skeletons, before
  and after my changes.
- **`validate`: reachable for this bug class.** `registry.opentofu.org` is
  blocked so no AWS provider can install, and validate then stops at "Missing
  required provider" before checking anything else. The way through is a
  provider-free config using the built-in `terraform_data` resource, which
  exercises the same core-language checks. On that:
  - before the fix — `Error: Reference to "count" in non-counted context`,
    exit **1**;
  - after — `Success! The configuration is valid.`, exit **0**.

**CI-job verdict: the job's mechanics are correct; its *inputs* were the
defect.** `continue-on-error` makes it non-blocking per R30, the loop runs
`init -backend=false` then `validate` per skeleton, and `set -e` plus the
default `bash -e` mean a failure fails the (non-blocking) step. In CI the
registry is reachable, so the provider installs and validate genuinely runs.
The gap was that R30 scopes validate to "the fixture-rendered skeletons" and
every one of the four narrative scenarios uses `count: 2` — so the job could
not have caught BUG-6. Fixed by rendering a synthetic `coverage` skeleton
alongside them (below). No change to the job's YAML was needed.

## The S18 ruling

**Ruling: improve it — keep the security behaviour, add R24's honesty.**
Implemented in 364c111.

The refusal itself is not negotiable: `FinalDesign.region` is a free string
(R15) and R29 forbids engine-derived text in an HCL *value*, so a region that
is not a plain token must not become a default. That half was right.

But "safe" should not mean "unexplained", and the product already has a policy
for this exact situation one layer down: R24 does not silently drop a component
whose region the snapshot lacks — it lists it, *named, with the reason*.
`variables.tf` now does the same, naming the requested region inside a
sanitized `# ` comment (R29's sanctioned door, the one `main.tf` already uses
for every component name and summary), so an operator who hits the missing
variable can see what the design asked for without opening `architecture.md`.

I strengthened the A-h2 tests rather than relaxing them: they previously
asserted the payload was *absent* from the file; they now assert the
containment property directly — no fragment may appear outside a `#` comment
line, the file still parses, and no `resource` block materialises — verified
over the hostile-region set (quote-brace breakout, uppercase, empty, over-long,
`${var.evil}`, emoji).

**For the PM:** R30's "`region` with the design's region as default" and R29's
containment rule genuinely collide for a free-string region. R30 should say the
default is emitted only for a valid region token, and that a rejected region is
reported in a comment. (This is S18; it does not block the code.)

## Findings

### [BLOCKER] BUG-6 — `count.index` without `count` — ✅ fixed (7c34a60)

Reproduced, then verified fixed, against OpenTofu as above. `count` is now
emitted unconditionally rather than dropping the `element()` wrapper: one code
path instead of two, a uniform rendered shape, and `count` is a typed `ge=1`
model field so there is no injection surface. The invariant is documented at
the registry.

**The second half of the bug is the fixture set**, and it is the more
interesting half: R30 makes that set load-bearing, so "validate passes" only
ever meant "validate passes on the four designs we happened to write".
`render_skeletons` now also emits a `coverage` skeleton with one component of
**every** kind and both the `count == 1` and `count > 1` branches. De-xfailed
the 3 markers, added a 9-case count/count.index sweep, and replaced the "the
fixtures do not cover count=1" test with two asserting the CI set now covers
both branches and every kind — so this class of regression fails the job.

### [BLOCKER] BUG-7 — `re.match` accepts a trailing newline — ✅ fixed (6dc585d)

Reproduced. Fixed at **both** call sites, not just the reported one:
`REGION_TOKEN` gates whether an engine-derived region may reach an HCL value
(A-h2), so `match()` would have passed `"us-east-1\n}"`. That one is the live
vulnerability of the pair; `assert_identifier` is defence in depth, because
`slug()` maps every non-`[a-z0-9]` character to `_`. De-xfailed and
parametrized over four newline shapes, plus a companion class pinning that a
newline-bearing region is not a valid token and never reaches `variables.tf`.

### [IMPROVE] Two vacuous pins — ✅ fixed (b8a706b)

Found by mutating the behaviour each test claims to protect:

- **R29's truncation test** asserted `len(result) == MAX_COMMENT_CHARS + 2`,
  importing the same constant the code uses. Changing the spec-pinned 200 to
  400 **passed**. Now asserts the literal 200 (what R29 pins), then the
  constant, plus a 199/200/201/500 boundary sweep.
- **R31's `create_system` test** asserted `== 3`, but `zipfile.ZipInfo` already
  defaults to 3 on Linux — so deleting the code's explicit pin **passed** on
  the platform CI runs, and AC6's cross-platform byte identity would have gone
  with it. This is precisely S22. Two new tests simulate a non-Unix interpreter
  default and require both the pinned value and the archive bytes to survive.

Test-only; no behaviour change. Both mutations now fail as they should.

### [NIT] "Not included" wording and order are not pinned (S21)

Mutation-tested: rewording an item ("CloudWatch usage" → "…CHANGED") and
reordering two items both pass; **deleting** one is caught. That is the
tester's deliberate, documented S21 choice pending a PM decision on whether the
six strings are canonical — I agree with it and have not pinned beyond the
spec. One correction for the record: the test report says the items are
asserted "in order", but the assertion is per-item presence via `any(...)`, so
order is not actually covered. If the PM declares the strings canonical, pin
them verbatim **and** in order.

### [NIT] Deflate output is not guaranteed identical across zlib builds

R31 fixes entry order, timestamps, external attrs, `create_system` and
compression *settings*, and I verified byte-identity across processes and hash
seeds. The compressed stream itself is still produced by the platform's zlib;
different zlib builds could in principle emit different deflate bytes for the
same input. AC6's scope ("across runs and processes") is met, and `ZIP_STORED`
would be a worse deliverable, so this is a note rather than a change — worth a
sentence if the spec ever claims cross-*platform* byte identity.

### [NIT] `_bullets` empty-phrase asymmetry

Notes/assumptions render the bare phrase `None recorded`; pillar risks render
`- None identified` (with the bullet baked into the argument). Cosmetic, and
both are pinned, but the asymmetry will read oddly to the next editor.

### Judgments endorsed (no change)

- **A-h1 (`DeliverableError` in `core/errors.py`): blessed.** The enforced R44
  table allows `deliverables → core`; only the spec's *prose* is narrower
  ("core.models + pricing"), and unlike `StageError` there is no cycle. Same
  shape as my increment-1 ruling: the enforced rule and the layout diagram win
  over a narrower prose gloss. **PM:** widen R44's prose to `core`.
- **A-h3 (dedup trims the base to stay within 63): blessed.** R28 lists
  "truncate to 63" *then* "append `_2`", which for a 63-char collision would
  produce a 65-char identifier and trip the very assertion the spec calls
  "unreachable by construction". Trimming is the only reading that keeps R28
  self-consistent. I read the rest of the pipeline line by line against the
  spec text — lowercase, non-`[a-z0-9]` → `_`, collapse, strip, `c_` prefixing,
  `c_<index>` for empty, truncate, dedup in component order — and it matches
  exactly. **PM:** R28 should say the suffix is applied within the 63-char cap.
- **A-h2, A-h4** (no bucket name; RDS `identifier` with `-`), **A-h5**
  (`escape` public because shared), **A-h6** (renderer takes plain strings, no
  pricing dependency), **A-h7** (`MissingDesignError`), **A-h8** (newlines in
  the rationale become spaces): all sound.

### [PRAISE] R26's containment is structural, and it holds

I swept my own vectors — heading spoofing, setext headings, table-row and
separator forging, thematic breaks, list and blockquote injection, HTML
comments, reference definitions, pre-escaped entities, RTL override, zero-width
— through **every** engine-derived slot of both documents. Nothing forges
structure, because newlines become spaces and a payload can therefore never
leave its line; every table row kept exactly its declared column count; the
only raw `>` in the output is the renderer's own blockquote marker. The
documented residuals (bare-URL autolinking, `*`/`_` emphasis) match
spend-sentinel's accepted set and cannot alter structure or mislabel a link.

### [PRAISE] R29's containment proved by parse, not by grep

With `x"\n}\nresource "aws_iam_role" "pwned" {…}` in name, summary and
description, the rendered `main.tf` parses to exactly the declared resources;
the payload survives only as `_`-mapped characters inside the R28 identifier
(the sanctioned door) and inside `#` comments. On the truncation question the
coordinator raised: slicing is by code point, so a multi-byte character can
never be split — I checked 2-, 3- and 4-byte cases and ZWJ sequences, and every
result is valid UTF-8 on a single line. A grapheme cluster *can* be split
(a dangling combining mark) and a trailing backslash can land at the boundary;
both are cosmetic and inert inside a `#` comment.

### [PRAISE] Test quality is high where it counts

Beyond the two vacuous pins, mutation testing caught what it should: slug
`strip` → `lstrip`, the 63-char cap, and a section-order swap all fail loudly.
The R29 containment tests assert on the HCL *parse* rather than on strings, and
the determinism tests compare bytes across processes with a guard proving hash
randomization actually varied — so the pass is not vacuous.

## Overall increment-3 assessment

The deliverables layer is well built: one escaper with one definition, a
registry that covers the closed enum exactly, engine text confined to two
audited doors, and a bundle that is byte-stable across processes and hash
seeds. Both bugs were in the same place the previous increments' were — the
boundary where model-supplied data meets a stricter downstream grammar — and
BUG-6 is a useful reminder that a CI check is only as strong as its fixtures,
which is now fixed at the fixture level rather than papered over. Ready to
merge; the four PM notes (R30 region wording, R44 prose, R28 suffix-within-cap,
S21 canonical strings) do not block the code.

## Review commits on this branch

| Commit | What |
| --- | --- |
| 7c34a60 | review: always emit count alongside count.index (BUG-6) and close the CI fixture hole |
| 6dc585d | review: anchor the identifier and region guards with fullmatch (BUG-7) |
| 364c111 | review: name the rejected region in the skeleton's note (S18 ruling) |
| b8a706b | review: make two vacuous pins actually pin (found by mutation testing) |

Post-fix status: `python3 -m pytest` → 1624 passed, 3 skipped, 0 xfailed
(1625/2 with a formatter on `PATH`); `ruff check .` clean; `python3 -m mypy`
(strict, 26 files) clean; OpenTofu `fmt -check` passes on all five rendered
skeletons.
