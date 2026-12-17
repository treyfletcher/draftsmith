# Review: `feature/ds-i5` — R40–R43, R18, T14 (final increment)

Reviewer: pr-reviewer-agent
Date: 2026-09-03
Base: `feature/ds-i4` · 21 files, +5,793 / −41
Final state: **2,460 collected, 2,450 passed, 10 skipped, 0 xfailed** · `ruff check .` clean · `mypy` strict clean (35 source files)

This is the last increment, so this document carries two things beyond the usual:
the five rulings the tester asked for, and a whole-project assessment of v1
across all five increments.

## Verdict

**Approve after the fixes committed here.** The increment as delivered was good
work with three known defects and two I found; all five are fixed with pinning
tests, and one of my own fixes introduced a regression that a pinning test
caught before it left the branch. Nothing outstanding blocks the merge.

## Summary by tag

| Tag | Count | Items |
| --- | --- | --- |
| [BLOCKER] | 5 | BUG-9 (two parts), BUG-10, BUG-11, R18's live replay could never pass |
| [IMPROVE] | 2 | `from None` docstrings describe a mechanism the code does not use; "all 15 acceptance criteria" was an unverifiable claim |
| [NIT] | 2 | `expects_repair`/`expects_forced_complete` naming; `snapshot.py` interpolates a bare `type(exc).__name__` |
| [PRAISE] | 4 | R42 by construction; A-k1's mechanism; the R43 fail-fast matrix; the tester's document-checking suite |

Seven `review:` commits, every one carrying its own pins:

```
12db8b1 require an exception class name, not just an identifier (BUG-9)
112b9e7 sanitize the exception name where it enters the message (BUG-10)
90ae624 make the case study true about itself (BUG-11)
b670b1a document the traceback mechanism the adapters actually use
3082296 make R18's live replay able to pass, and run its path offline (S33)
783d468 make "covering all 15 acceptance criteria" a checkable claim
8c21b66 close the class-name guard against a suffixed credential (BUG-9, part 2)
```

---

## [BLOCKER] BUG-9 — the class-name guard accepted credential material — ✅ fixed (12db8b1, 8c21b66)

Reproduced. `_CLASS_NAME` was `[A-Za-z_][A-Za-z0-9_]{0,47}\Z` — "is an
identifier" — and an AWS access key id is 20 uppercase alphanumerics, which is
an identifier. The tester's report is right that this is the one provider-derived
token in the whole message surface, so the guard is the whole control.

**The fix took two rounds, and the second is the instructive one.**

Round one required the `Error`/`Exception` suffix. I rejected the tester's two
suggested weakenings on the way — "require a lowercase" is defeated by
`wJalrXUtnFEMI`, "cap length nearer 40" by every fragment of a session token —
and validated the suffix rule against 32 real SDK exception names and 12
credential shapes.

Round two exists because I then wrote an end-to-end probe: a poisoned adapter
failure driven through the real adapter, the engine and the HTTP layer, asserting
on the **rendered 502 body** rather than on the raised exception. It produced:

```json
{"error":{"code":"stage_error","message":"INTERVIEW stage failed: LLMTransportError:
 AKIAIOSFODNN7EXAMPLEError: Bedrock throttled the request or was unavailable (HTTP 500)"}}
```

A credential with the suffix appended satisfies a suffix test. I had noted during
round one that "`AKIAIOSFODNN7EXAMPLEError` is not a credential format" and moved
on — which was true and beside the point, because the guard's job is to be a
property of the *string*, not of my confidence about what strings arrive.

The second condition is a bound on runs of uppercase-or-digit characters:
credentials are long uniform-case runs, CamelCase class names are not. Eight is
the threshold, checked against 60 real exception names across botocore, the
Anthropic SDK and the standard library — the longest run among them is six
(`SSLEOFError`), and all 60 still pass. The lookahead is linear: 2,000 adversarial
64-character inputs match in 1.3 ms.

**What is left through, stated plainly**, because a guard whose limits are not
written down gets over-trusted: a short mixed-case token like `AQoDYXdzEJrError`
passes, and no regex can separate that from a legitimate class name by shape.
It is a fragment, not a credential. And this is defence in depth rather than the
primary control — botocore builds modeled error classes from a bundled service
model and falls back to plain `ClientError` for an unmodeled code, so a provider
*response* cannot choose this string. The docstring now says all of that.

Pins: seven hostile class names × both adapters asserted against the rendered
JSON body (verified to fail against the round-one pattern); the 60 real names, so
a future tightening cannot quietly start eating them; the suffixed credential
shapes in the rejection set; and a leading-lowercase case, added after a mutation
test showed the first character class could be widened to `[A-Za-z]` with every
other test still green.

**One test-quality note.** The round-one fix broke two adapter tests that
asserted `name == "Boom"` on a stand-in exception class. I renamed the fixture
class to `BoomError` rather than loosening the guard: those tests are about
`failure_shape`'s duck-typing, so the fixture's name should not be the thing
under test, and real SDK exception classes carry the suffix.

## [BLOCKER] BUG-10 — `classify_failure` interpolated its own input unsanitized — ✅ fixed (112b9e7)

Reproduced. The guard sat upstream in `failure_shape`, so the R42 guarantee was a
property of one call path rather than of the public function that builds the
message. Fixed at the function, per the brief, so it holds for any future caller.

**The fix as first written was wrong, and the pinning test caught it.** Applying
`safe_label` to the whole parameter at the top of the function looked like defence
in depth. It is a silent behaviour change: `exception_name` does *two* jobs — it
is matched against this module's own frozensets, and it is interpolated into a
message — and only the second can leak. Set membership returns a bool; it cannot
echo anything. Sanitizing before the match collapses every table entry without an
`Error`/`Exception` suffix to the fallback label. botocore has one:
`ProfileNotFound`. A dead AWS profile started classifying as
`LLMTransportError` — retryable — instead of `LLMAuthError`.

Worse, that regression was already live in `failure_shape` from the BUG-9 commit,
in the production path, and no test saw it: the classification tests call
`classify_failure` directly, so they never crossed the sanitizing boundary.

Final shape: the shape readers return the raw class name, `classify_failure`
matches on it and passes it through `safe_label` only into `adapter_message`.
`EvalRun`-style aliasing aside, that is the whole of it.

Pins: every entry of every name table (bedrock auth/config/transport, anthropic
auth/transport) classified through `failure_from_exception` — the path production
takes; every sentinel secret handed straight to the public function across five
status codes; and a real SDK name still surviving.

## [BLOCKER] BUG-11 — the case study was wrong about itself — ✅ fixed (90ae624, and updated by later commits)

Reproduced, and larger than reported.

- **1,966 tests** against a repository that collected 2,349 at the tester's
  measurement and 2,460 now — about 19% low.
- **65 commits** against 76 at the time.
- **"0 known bugs at release"** published while two strict `xfail` markers named
  two open defects.
- **Three attributions were wrong, all in the same direction.** BUG-1 (the
  taxonomy's single-line contract), BUG-6 (`count.index` without `count`) and
  BUG-8 (the 422 echoing a field name) are in the *tester's* reports. The
  reviewer fixed them. The column header is "Found by". Fixing a defect is not
  finding it, and a public artifact that systematically over-credits the
  reviewer is a defect in the artifact.

The document now carries all twenty defects across five increments with correct
attributions, states the commit it was measured at, and its figures are
reproducible from that commit. I also added the entries this increment produced,
including the two regressions my own fixes introduced — a defect list that omits
the reviewer's own mistakes is not a defect list.

**Two test changes, both making a check do what it claimed.** Flagged explicitly
because I am the reviewer editing the tester's assertions, which is the very
thing S31 is about:

1. The row-count assertion hard-coded `12` and `"Twelve real defects"`. So the
   count moving forced an edit to the assertion protecting it — the test pinned a
   number rather than the property. It now reads the figure out of the prose and
   requires the table, the prose and "By the numbers" to agree. That survives the
   count changing four more times, which it did.
2. The open-bug scan text-searched any file containing `"xfail"` for `BUG-\d+`.
   A de-xfailed test whose docstring says "BUG-4 (fixed)" counted as an open bug,
   and those docstrings are exactly what a fix leaves behind — so the check
   reported every fixed bug as open forever. It reported three. The ids now come
   out of the `xfail` calls themselves via the AST. Mutation-tested: it still
   catches a planted marker and goes quiet when the marker is removed.

Both changes make the checks stricter and more durable. Neither relaxes anything.

## [BLOCKER] R18's live replay could never have passed — ✅ fixed (3082296)

This is my own finding, from S33, and it is the increment's most serious defect.

`run_scenario_live` handed `EvalRun` a fresh `FixtureLLMClient` — the code comment
said "only used for its call log shape; not driven" — and passed the *real* client
straight to `Engine`. `EvalRun.tool_sequence` reads that log. So the log was
always empty, `check_stage_sequence` always reported `tool tail []` and
`0 interview calls`, and the live test's assertion `structural_failures(run) == []`
could not be satisfied by any provider returning anything. Confirmed by driving
all four scenarios through the function with a stand-in client.

Nobody noticed because the only caller skips unless you hold credentials. This is
the third instance in five increments of the same pathology — a check that reports
success or failure without ever being able to run — after increment 3's fixture
gap and increment 4's silent 148-test skip. The case study's own headline lesson,
found a third time in the increment that publishes it.

`EvalRun.client` being typed `FixtureLLMClient` is what made the wrong object look
acceptable in that slot; it is now a `CallLog` protocol.

**A second defect surfaced once the first was fixed.** The live run was graded
with the *scripted* expectations: `expects_repair` demands the model return one
invalid payload, `expects_forced_complete` demands it still be talking after eight
turns. Those are properties of the fixture, not of a competent provider. Two of
the four scenarios would have failed a real model for behaving *well*.
`provider_independent_failures` is the subset a live run can fairly be held to —
stage sequence, tool order, call bounds, candidate count, closed kinds, known
region, five pillars, everything priced or explicitly unpriced — and the live test
grades on that. The scripted grade is unchanged for offline runs.

Pins: the replay path now executes on every CI run, offline, driven by
`DemoLLMClient` — a real `LLMClient` rather than a script, so everything but the
socket is exercised; plus a test that the scripted grade still demands what the
script produces while the live grade does not, since the live assertion depends on
exactly that gap.

## [IMPROVE] `from None` — the docstrings describe a mechanism the code does not use — ✅ fixed (b670b1a)

Three docstrings, including the `adapters/__init__.py` module docstring where
R42's whole argument is made, said the adapters "raise `from None`". They do not,
and A-k1 is explicit about why: `from None` clears `__cause__` and suppresses the
*display* of the implicit chain, but `__context__` stays set and the provider's
exception is still reachable on the object. The adapters capture the failure and
raise outside the handler, which leaves both `None`.

The behaviour is right and well pinned — the tester even has a test demonstrating
`from None` failing this exact property. Only the prose was wrong. I verified
`__cause__`/`__context__` are `None` across four raise paths by hand
(`complete` × 2, `build_runtime`, `build_messages_api`) before changing the words.

## [IMPROVE] "covering all 15 acceptance criteria" was unverifiable — ✅ fixed (783d468)

The case study makes the claim; the only test of it counted the ACs in the spec.
AC10, AC11 and AC15 were covered in substance but named nowhere in the suite, so a
reader tracing a criterion to its tests found nothing. Cited them on the tests that
already hold them, and added a test that every AC in the spec is named by at least
one test. Given the document now closes with "a published claim that no test can
check is a claim nobody is checking", it should not itself have carried one.

## [NIT] `snapshot.py` interpolates a bare exception class name

`draftsmith/pricing/snapshot.py:104` builds
`f"cannot load bundled pricing snapshot: {type(exc).__name__}"`. Same shape as
BUG-10, different module. Not a leak vector — the exception comes from `json` or
`OSError` on a file we vendor — so I have not changed it. Worth knowing it exists
if `safe_label` ever becomes the project's general answer.

## [NIT] The scenario flags read as descriptions but behave as requirements

`expects_repair` and `expects_forced_complete` are documented in the schema as
"documentation only: what the scenario is built to exercise", and then
`structural_failures` treats them as assertions. That mismatch is what let the
live-replay grading problem hide. The split I added makes the behaviour correct;
the field comment is now the stale part.

## [PRAISE] R42 is enforced by construction, and it holds

The design — `adapter_message(label, summary, status)` where all three sources are
module constants or a bounded int — is the right shape for this requirement, and
it is why the two defects I found were both about *one* of the three arguments
rather than about provider text reaching a message at all. The alternative design
(interpolate, then scrub) would have failed differently and worse.

## [PRAISE] A-k1 picked the stronger mechanism, and the tester proved it matters

Capturing the failure and raising outside the handler, rather than `from None`, is
the correct call and not the obvious one. The tester's test that *demonstrates*
`from None` leaving `__context__` populated with the secret is exactly how a
subtle mechanism choice should be defended.

## [PRAISE] R43 fails fast on every branch

I ran the full matrix by hand through `python -m draftsmith.web` as a subprocess:
both providers × (SDK missing, SDK present but credentials missing, model id
missing) plus an unknown provider name and a provider name containing a shell
substitution. Every one exits 2 with a single sanitized line before a socket is
opened, and no environment *value* appears in any of them. Lazy-import isolation
verified with stub SDKs on the path: `fixture` imports neither, `bedrock` imports
only `boto3`, `anthropic` imports only `anthropic`.

## [PRAISE] The tester's document suite is the right idea

Asserting the case study's numbers against a live `--collect-only`, and "0 known
bugs" against the suite's own `xfail` markers, is what caught BUG-11 — and it is
the mechanism that will keep catching it. The two flaws I fixed in those checks
are flaws in the *implementation* of a good idea.

---

# Rulings

## A-k9 — the coder edited the tester's assertions. **Ratified, with a correction.**

The tester's analysis is correct on every point and I adopt it. Stating the
ruling plainly, because it becomes the precedent:

**The coder's edit was an acceptable exception.** R43 deliberately places the one
environment read and the one adapter import inside `web/`. The increment-4 scans
encoded "no web module reads the environment" as if it were permanent, and R43
makes it false by design. The coder's options were to fail CI, to move R43's
wiring somewhere the spec does not put it, or to narrow the scan. Narrowing was
right, the assertion bodies were untouched, and it was disclosed prominently in
A-k9 rather than buried. That is the behaviour the process wants.

**The tester's correction is also right, and I ratify it.** The exemption covered
`__main__.py`, which reads no environment and imports no adapter — it tripped a
raw-substring grep because its *docstring* contains `DRAFTSMITH_PROVIDER=bedrock`
usage examples. So the exemption bought nothing and cost coverage of the module
most likely to grow the thing being scanned for. Making the scan docstring-aware
(`ast.unparse`, executable text only) and restoring `__main__.py` is the correct
fix, and the positive whole-package test the tester added — exactly two modules
read the environment, across `core`, `stages`, `pricing`, `deliverables` and
`llm` too — is strictly stronger than what the narrowing gave up.

**The precedent, in one sentence:** a coder may narrow a tester's scan when a spec
change makes its premise false, must not touch its assertions, must narrow the
smallest possible scope, and must disclose it — and where the scan's *implementation*
is what forces the narrowing, fixing the implementation is the correct fix and the
tester should make it.

I applied that precedent to myself twice in this review, under BUG-11, and flagged
both.

## S31 — the process has no rule for this. **PM should amend.** Recommend the tester's wording, plus one clause.

The tester's proposed rule is right and I recommend the PM adopt it verbatim:

> A coder may not edit a tester's assertions. When a spec change makes a test's
> premise false, the coder narrows the smallest possible scope, leaves the
> assertions untouched, and flags it — and the tester re-derives the lost coverage
> in the next increment.

Adopt the tester's second clause too — *a scan implemented as a text grep should
be narrowed by fixing the grep, not by exempting files* — because that is the
specific trap this instance fell into.

I recommend the PM add a third clause covering the reviewer, which this increment
shows is also unruled:

> A reviewer may edit a tester's test only to make it stricter or to correct a
> check that does not test what it claims, never to accommodate a fix, and must
> say so explicitly in the review.

I edited tester assertions twice here (BUG-11) and once in increment 1. Each time
the edit was a strengthening, and each time the only thing stopping it from being
a weakening was my own judgment. That should be a rule, not a habit.

## S30 / A-k6 — `fixture` is now a user-facing demo client. **PM should amend R43 on both counts.**

I agree with the tester entirely, and the implementation is good — I found no
defect in `DemoLLMClient`, and its self-disclosure in the transcript and in the
rendered documents is careful work that a lesser version of this feature would
have skipped.

**(a) The name is wrong now.** `fixture` meant "the offline test client". It now
selects a shipped demo model that end users run from the README's first command.
A user reading `DRAFTSMITH_PROVIDER=fixture` in the configuration table has no way
to learn it means "canned local model that ignores your answers". `demo` says it.
Recommend renaming, accepting `fixture` as a deprecated alias for one version so
nobody's script breaks.

**(b) R43's enum never says what `fixture` selects, and that is the bigger gap.**
`DemoLLMClient` has product-visible behaviour: it discloses itself in the
transcript and in `architecture.md`, always proposes the same two candidates, and
completes after three questions. None of that is in the spec, so none of it is
protected from a well-meaning simplification — and the disclosure is the part that
keeps a demo artifact from being mistaken for a real one, which is a safety
property, not a nicety. R43 should state what the default provider provides.

No spec edit made.

## S32 — R42 does not say *where* sanitization applies. **PM should amend.** This is BUG-10's root cause, and it is now a two-sided requirement.

The tester's diagnosis is right: R42 says "adapter exception messages are
sanitized" without saying where, both readings satisfy it as written, and only one
survives a new caller. Since increment 4's review made R42 load-bearing for the
entire error surface (S25), the requirement should pin the boundary.

The recommended clause, **amended by what BUG-10's fix actually taught**, because
the tester's version would have caused the `ProfileNotFound` regression:

> Every function that can produce an adapter message sanitizes its own inputs at
> the point where they enter the message, not at its entry point. A value that is
> both matched against the adapter's own tables and interpolated into a message is
> sanitized only for the interpolation: matching cannot echo, and sanitizing
> before matching silently changes classification.

The second sentence is the one worth writing down. "Sanitize your inputs" as a
blanket rule reads as obviously correct and produced a security fix that
misclassified a dead credential as a retryable network failure. The requirement
should say *where*, in both directions.

## S33 — R18 is wired but has never made a provider call. **Partly fixed here; PM should still amend.**

The tester's flag understates it: the replay could not have passed. That half is
fixed above, and the replay path now executes offline on every CI run, so the
untested surface is narrowed from "the whole function" to "the socket and the wire
contract".

What remains is genuinely untestable from here, and the tester's recommendation
stands — R18 or the release notes should say:

> The first live run is the first real exercise of the provider request shapes.
> Treat an initial live failure as expected integration work, not a regression.

I would strengthen it: `build_request`'s output for both providers has never been
accepted by a real API. That is the single largest unverified claim in v1, and it
belongs in the release notes where a first-time user will see it, not only in a
spec requirement.

No spec edit made.

## S34 — release docs finalized before the final test increment. **PM should amend the process.**

The tester is right that this is BUG-11's root cause and that either proposed fix
works. My recommendation, in preference order:

1. **Derive the numbers at publish time.** The case study's checkable claims —
   test count, commit count, defect count, known bugs — should be generated from
   the repository, not typed. The tester's suite already computes three of the
   four; the doc should consume them rather than duplicate them.
2. Failing that, **sequence the "By the numbers" and "known bugs" sections after
   the final test report and review.** They are the two sections only the tester
   and reviewer can write, and they were written by the coder before either
   existed.

The process rule worth adding is narrower than either: **a document may not make a
claim about the repository that no test checks.** T14 already required the IAM
policy to be parsed and the quickstart to be run; the numbers should have been
under the same rule from the start. I hit this twice more while reviewing — the
"all 15 acceptance criteria" claim was unverified, and the stated test count moved
four times as I committed fixes, which is exactly the drift the test is for.

---

# Whole-project pass

`git diff main...feature/ds-i5 --stat`: 120 files, +26,880 / −5. Reviewed for
cross-increment integration problems that the incremental reviews could not see.

**Dead code, leftovers, drift.** Clean. Every public function and class in
`draftsmith/` is referenced outside its defining module; no module-level constant
is unreferenced; no `TODO`/`FIXME`/`XXX`/`HACK` anywhere in `draftsmith/` or
`tests/`. All 46 spec requirements are cited by at least one test; all 15
acceptance criteria are, now.

**Layering held across all five increments.** The R44 AST boundary test is the
reason. The one place it was ever weakened was A-k9's narrowing, which the tester
caught and corrected in the same increment — and the replacement is stronger than
the original.

**The three things that recurred, which is what a whole-project pass is for.**

1. **A check that structurally cannot fail — three times.** Increment 3's
   Terraform fixtures with no `count == 1` case; increment 4's `python-hcl2`
   never installed, so 148 tests collected zero; increment 5's live replay that
   could never pass. Different mechanisms, same failure: green means "the check
   did not run", and nothing in the process distinguishes that from "the check
   passed". `tests/test_suite_integrity.py` was the increment-4 response and it
   is good, but it guards against the *skip* form specifically. A v2 process
   change worth making: every check that can be disabled by its environment
   should have a canary that fails when it is disabled.
2. **A guard that is a property of a call path rather than of a function — twice.**
   BUG-2's repair-prompt sanitization (increment 1, fixed at both ends by the
   reviewer) and BUG-10 (increment 5). Both times the code was correct for the
   caller that existed and wrong for the next one. R42's amended wording under
   S32 addresses the adapter case; the general principle deserves a line in the
   architecture notes.
3. **A guard tuned to the threats imagined rather than the threats' shapes —
   twice, both in BUG-9.** The identifier test, then the suffix test. Each time
   the reasoning was "a credential does not look like *that*", and each time it
   was a claim about credentials rather than a property of the pattern. The
   end-to-end probe is what broke the pattern, because it asked what reaches the
   user rather than what leaves the function.

**Cross-increment consistency issues found: none blocking.** The `single_line`
helper introduced by increment 1's BUG-1 fix is used consistently by the taxonomy,
the structured caller, the adapters and the provider wiring — one definition of
"single line", which is why the R42 shape guarantees compose. The three parallel
registries keyed on `ComponentKind` (the model union, the pricing formulas, the
template registry) are still exhaustively cross-checked by tests, so adding a kind
still fails loudly in three places rather than silently in one.

## Overall v1 assessment

**Ship it.**

The central design bet — the model fills closed validated structures and
deterministic Python renders everything a human reads — is correct, and the
codebase honours it without exception. There is no path from model output to a
Markdown heading, an HCL attribute, a DOM node or a dollar figure. That is
unusual, and it is the reason the twenty defects found across five increments were
all in guards and harnesses rather than in the product's core claims.

The error surface is the part I would most defend to someone skeptical. Shape at
the boundary, content at the source, with an explicit ruling (S25) that the
boundary alone guarantees nothing — and then increment 5 spent its whole review
budget on the source, which is where two real leaks were. That is the process
working.

The three weaknesses I would carry into v2, in order:

1. **The wire contract is unverified.** `build_request`'s output has never been
   accepted by a real API for either provider. Everything offline is thoroughly
   tested; the socket is not. This should be the first thing anyone does with
   credentials, and the release notes should say so.
2. **Checks that cannot fail** are this project's characteristic defect, three
   for three. The suite is large and careful, which makes an inert check more
   dangerous here than it would be in a thinner suite — there is more green to
   hide in.
3. **The demo provider is now a product surface** without a spec (S30). Its
   self-disclosure is a safety property protecting an unwary user from mistaking
   a demo architecture for a real one, and it is currently protected by nothing
   but the coder's care and the tester's tests.

None of the three is a reason to hold the merge. All three are reasons to write
R47 through R49 before v2 starts.
