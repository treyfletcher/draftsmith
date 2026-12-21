# Review: `feature/ds-i6` — hosted mode, the DynamoDB store, the Lambda entry point (R47–R69, T15–T20, AC16–AC26, AC38)

Reviewer: pr-reviewer-agent
Date: 2026-12-18
Base: `0456aba` · head reviewed `136428d` · 35 files, +14,084 / −56 (about 1,560 new tests)
Final state (after the review commits): **4,100 collected, 4,090 passed, 6 skipped, 4 deselected** on Python 3.11, 3.12 and 3.13 · browser 74 passed · `tests_dynamodb/` 51 passed against the `moto` stand-in · `ruff check .` clean · `mypy` strict clean (38 source files)

This is the first time draftsmith faces the internet, so most of the effort
went where a mistake would be expensive: the provider lock, what an anonymous
visitor can make the app store, log or return, the cache header, the
DynamoDB store and its double, the Lambda entry point, localhost invariance —
and the tests, sampled specifically for checks that report success while
being unable to fail.

## Verdict

**APPROVE WITH FIXES MADE.** I found no defect in the application code. Every
requirement of the increment is implemented as the amended spec says, and I
could not make a hosted app call a model, cache anything session-specific,
log anything a visitor typed, or leak AWS text. The three things I did find
are in the evidence around the code: two holes in the guard that is supposed
to make a green `dynamodb` job mean something (each a check that passed on a
job that could not fail), and a PR description that still reported the
branch as failing. All three are fixed. Nothing outstanding blocks the merge.

> **Disclosure — tester-written tests edited.** Two of my commits
> (`d834fd7`, `040ccd8`) edit `tests/test_dynamodb_suite_wiring.py`, which
> the tester wrote. Both fix a real defect in that guard (shown below with
> the mutant each one let through), both **only add** assertions — every
> original assertion is kept — and both carry their own controls. No other
> tester-written file was touched.

## Summary by tag

| Tag | Count | Items |
| --- | --- | --- |
| [BLOCKER] | 0 | — |
| [IMPROVE] | 3 | the job guard is satisfied by a comment ✅; the job guard cannot see `PYTEST_ADDOPTS` ✅; the PR description reports a red branch ✅ |
| [NIT] | 4 | `Cache-Control` decided on a scope the app may mutate; the double accepts numbers DynamoDB refuses and items of any size; `from_the_app` drops the `asyncio` logger; R52 (a) is `.html`/`.htm` only |
| [PRAISE] | 5 | the provider lock; the fail-safe cache rule; the store's exception hygiene; the contract written once; the tester's mutation discipline |

Three `review:` commits, one concern each, each with its own pins:

```
50d0cef review: PR description states the branch head's results
d834fd7 review: the dynamodb job guard can no longer be satisfied by a comment
040ccd8 review: the dynamodb job guard sees options pytest reads from outside the command line
```

(plus this document and its PR-comment version in a fourth commit).

---

## Does a green `dynamodb` job mean what it should?

The coordinator asked for a judgement, and it is the question this increment
most depends on: the double runs under roughly 1,500 offline tests, and the
job is the only evidence that the double agrees with DynamoDB.

**Yes — after the two fixes below.** The chain, each link checked:

1. **It ran against DynamoDB Local, and nothing else.** The workflow pins
   `amazon/dynamodb-local:3.3.0` and the guard refuses any other image name or
   a floating tag. The tree refuses to start unless the endpoint is `http://`
   and spelled as loopback. `test_r61_this_tree_is_not_running_against_the_double`
   asserts at run time that the client is botocore's, and an AST check forbids
   the double's names anywhere in the tree.
2. **It ran all 51 tests.** The floor counts tests *selected* after `-m` and
   `--deselect` (`tests_dynamodb/conftest.py:68`) and equals the collected
   count, so any narrowing by those flags, a module-level skip, or a deleted
   file ends the run with exit 4. That the floor sees the 42 inherited
   contract cases at all (their `fspath` is the subclass module) is itself
   shown by the floor being reachable: a tree that saw only its own 9 tests
   would refuse to start.
3. **No test passed by not running.** Every `skip`, `skipif`, `xfail` or
   `importorskip` outcome is rewritten to a failure in
   `pytest_runtest_makereport`; collection errors are red on their own.
4. **The contract can fail on a backend.** Its refusal cases assert the exact
   error code (`ValidationException`, `ResourceNotFoundException`,
   `ConditionalCheckFailedException`), and its success cases fail if the
   backend refused everything. A failure in one tree with the same case green
   in the other is, by construction, a disagreement.
5. **3 seconds is plausible.** I ran the tree against the `moto` stand-in on
   loopback: 51 passed in 3.31 s. DynamoDB Local in memory answers in
   milliseconds per call.

The two links that did **not** hold were in the workflow guard — what stops
someone from changing the job so that it can no longer fail. Both are fixed
below. Each is the project's characteristic defect, in a guard whose whole
purpose is to prevent it.

One thing nobody here could do: read the job log. Its last line —
`tests_dynamodb ran against …, which identifies itself as: …` — is the only
positive record of which server answered. **Owner: glance at it once** on the
next run; DynamoDB Local's should name Jetty.

---

## [IMPROVE] The `dynamodb` job guard was satisfied by a YAML comment — ✅ fixed (`d834fd7`)

`tests/test_dynamodb_suite_wiring.py:756` (was 718),
`test_ac22_a_dynamodb_job_runs_the_whole_tree`, passed if **any** line of the
job containing `run` and `pytest` ended in `pytest tests_dynamodb`. A YAML
comment is such a line. Verified with the guard's own helpers, and then
end-to-end by editing `ci.yml`:

```yaml
      # run: python -m pytest tests_dynamodb
      - run: python -m pytest tests_dynamodb || true
```

Every workflow check in `tests/` passed on that job, whose pytest exit status
is swallowed — a `dynamodb` job that is green whatever DynamoDB Local says.
(`|| true` without the comment was caught, but only incidentally, by the
end-of-line anchor.)

**Fix.** `pytest_lines` no longer reads comment lines as commands, and a new
`runs_the_whole_tree` requires **every** pytest line of the job to be exactly
`run: python -m pytest tests_dynamodb` — so no `|| true`, `; exit 0` or flag
can ride along on any of them. The original `any(…)` assertion is kept beside
it. Six samples show the new check telling a job that can fail from one that
cannot (bare, named step, comment-and-swallowed, `; exit 0`, `-k`,
comment-only). Re-running the edited `ci.yml` now fails
`test_ac22_a_dynamodb_job_runs_the_whole_tree`.

## [IMPROVE] The guard could not see options pytest reads from outside the command line — ✅ fixed (`040ccd8`)

The tree exempts `-k` from its floor, as the browser tree does and as S40
ratified, so that one test can be run by hand. pytest also takes options from
the `PYTEST_ADDOPTS` environment variable and from the project's `addopts`.
The guard read only the job's command line. Shown, not argued: with

```yaml
    env:
      PYTEST_ADDOPTS: -k contract
```

in the job, `tests_dynamodb` against the stand-in reported
`42 passed, 9 deselected` — green, with the nine tests that exercise the
default client, the 409 from a real `ClientError`, and the 503 from real AWS
text silently gone — and all of `tests/` still passed.

**Fix.** `test_ac22_nothing_outside_the_command_line_narrows_the_run_either`
fails if the workflow sets `PYTEST_ADDOPTS` anywhere (job, step or workflow
level all contain the string) or the project's `addopts` holds a narrowing
flag; five samples show it finding each and passing a clean configuration.
The `PYTEST_ADDOPTS` edit above now fails it.

An alternative not taken, for the PM if wanted: have the tree itself refuse
`-k` when `GITHUB_ACTIONS` is set. That changes a ratified rule (S40) and the
workflow-side check closes the hole without it.

## [IMPROVE] The PR description reported the branch as failing — ✅ fixed (`50d0cef`)

`docs/prs/feature-ds-i6.md` was written before the tester's follow-up and
still said, at the head: "3636 passed … 6 failed" under *How to run*; "**The
job fails until that tree exists**" in the R61 row; A-m17's "exits 4 until that
tree exists"; and a section listing five tests as failing that the tester has
since updated. Whoever merges reads this file. I added a dated "Status at the
branch head" paragraph that says what holds at `136428d`, corrected the run
figures, and struck the R61 claim, keeping the history readable rather than
rewriting the coder's account. **Owner:** if GitHub PR #9's body is a copy of
this file, it needs the same paragraph.

---

## [NIT] `Cache-Control` is decided on a scope the app may mutate

`draftsmith/web/app.py:170`. `SecurityHeadersMiddleware` reads
`scope["path"]` when `http.response.start` arrives — after routing, which
writes into that same dict (`Router` does `scope.update(child_scope)`). Under
Starlette 1.7 `Mount` leaves `path` alone, so the value is the one the server
delivered, as R51 says; and if a future Starlette rewrote it for the mount,
statics would merely lose `public` (fail-safe). Nothing can turn a
non-static path *into* `/static/…` today. Suggestion, if this file is touched
again: capture `path = scope["path"]` before calling the inner app, so the
decision is on the delivered path by construction rather than by the current
router's behaviour. Not changed: no observable difference, and the rule
against churn.

## [NIT] The double accepts numbers DynamoDB refuses, and items of any size

`tests/dynamo_double.py:282`. `_check_value` accepts any `N` that
`Decimal()` parses — `"NaN"`, `"Infinity"`, `"1_000"`, `" 1 "`, more than 38
significant digits — all of which DynamoDB rejects; and nothing models the
400 KB item limit. I compared the rest of the double with DynamoDB's
documented semantics and found it at least as strict everywhere else
(it insists on `ConsistentRead=True`, on upper-case keywords, on exact
placeholder sets, on 1–2048-byte keys). Neither leniency can hide a defect the
store has now — it only ever sends `str(int)` of non-negative integers, and
AC20 pins the worst-case payload below 64 KB directly — so this is a
tightening for the tester to take or leave, not a fix I made in their file.

## [NIT] `from_the_app` drops the `asyncio` logger

`tests/hosted_helpers.py:442`. The TestClient-based log assertions (AC21's
"the marker appears in no captured record") discard records from `httpx`,
`httpcore` **and `asyncio`**. The first two are the test's transport; an
`asyncio` record ("Task exception was never retrieved", "Exception in
callback") would be the application's own, carrying an exception's text.
The Lambda-path tests (AC24), which filter nothing, cover the deployed path,
so nothing is unproven. Suggestion: filter only the transport loggers.

## [NIT] R52 (a) refuses `.html` and `.htm` only

`draftsmith/web/hosted.py:196`. Exactly what the spec says, and the tester
pins `page.xhtml` as served. Recorded only because `.xhtml` and `.svg` are
also rendered as active documents by browsers: if a file of either kind is
ever added to `web/static/`, R52 (a) is the place to revisit.

---

## [PRAISE] The provider lock

I tried every route I could think of to make a hosted app reach a real
model: environment (the factory never reads one), constructor (there is no
client parameter, pinned by signature and by AST), `stage_provider` (not
exposed), import order (`DemoLLMClient` reads nothing and imports no adapter),
request headers and query strings (no code path consults them). AC16's
control — the same variables *are* live on `create_app_from_env` — is what
makes "the hosted app ignored them" mean something.

## [PRAISE] A cache rule that fails safe

`public` needs **both** a `/static/` path **and** a 200/206/304. Every
question about how a path is decoded (A-m6, and AWS's real event shape, which
is live-only) therefore stops mattering: whatever spelling reaches the static
mount, a miss is a 404 and a 404 is `no-store`; and a `/static/` path can only
reach the mount, which answers file bytes or 404. With redirects off and HTML
refused, I found no response that is both session-specific and cacheable, by
raw ASGI scope or by canned event.

## [PRAISE] The store's exception hygiene

`web/dynamo.py::_invoke` classifies the client's exception inside the
handler and lets it die there, so the `StoreUnavailableError` raised next has
no `__context__` leading back to AWS text. The tests then check the formatted
traceback, not just the message — the A-k1 lesson from v1, applied without
being asked.

## [PRAISE] The contract written once

One class, collected twice, with a guard that the second subclass stays empty
and that both trees collect the same ids. Now that the `dynamodb` job is
green, that is real evidence: the double and DynamoDB Local agree on all 42
cases, including the ones the store's correctness rests on — `ADD` from a
missing attribute, a condition on a missing item, a failed condition writing
nothing, 2048-byte keys in three encodings.

## [PRAISE] The tester's mutation discipline

86 single-change mutants and five controls across both passes, two survivors
found by the tester in their own tests and fixed (M45, M49), and every
absence I sampled — "no record", "no call", "no `Location`", "no page bytes"
— paired with a control that shows the same detector seeing the thing. The
two holes above are in the one place the mutation table could not reach:
mutants of a workflow file the guard reads as text.

---

## What I verified, and how

- **Suites, at the review head:** offline `tests/` on Python 3.11, 3.12 and
  3.13 — 4,090 passed, 6 skipped, 4 deselected, 0 failed (4,100 collected; the
  12 added are the two guard fixes' samples); `tests_browser/` 74 passed;
  `ruff check .` and `mypy` strict clean; `tests_dynamodb/` 51 passed against
  `moto_server` on loopback (unchanged by this review). The tester's and
  coordinator's baseline at `136428d` reproduced exactly before I changed
  anything (4,078 passed).
- **Localhost invariance (R68):** `python -m draftsmith.web` from this working
  copy printed the v1 startup line, bound 127.0.0.1:8000, served `GET /`
  byte-identical to `web/static/index.html` with only the two R39 headers.
- **Lone surrogates in a body:** `{"message": "abc\ud800def"}` is a 422 in all
  three configurations, so no visitor text that cannot be encoded reaches a
  store, a serializer or a log.
- **What a 422 says:** extra fields, nested objects and wrong types produce
  messages that name the schema's fields and never echo a key or value the
  visitor sent.
- **Logging:** the only three log statements in shipped code are R65's; the
  `mangum` logger has no level of its own that would escape
  `configure_logging()`; `mangum.http`'s per-request line is the only
  path-bearing record and is silenced.
- **Starlette's static handler:** every file it serves goes through
  `file_response` (read from Starlette 1.7's source), so `NoHtmlStaticFiles`
  sees every served file, symlinks resolved.
- **The double:** compared operation by operation with DynamoDB's documented
  semantics (NIT above for the two leniencies).
- **S37 in practice:** checked out `d69aff4` (an intermediate commit of the
  tester's follow-up): `test_t14_the_stated_test_count_matches_the_repository`
  fails there, as the tester says. See S43.

## For the PM

- **S43 (new) — the S37 rule and the Ordering rule disagree about the count
  test.** S37 permits an intermediate commit to be red on the zero-known-bugs
  test only. Ordering says the R68 bookkeeping constants are updated "as the
  last step of each increment" — which makes every intermediate commit that
  adds tests red on `test_t14_the_stated_test_count_matches_the_repository`.
  Both rules were followed in this increment and they cannot both hold.
  Suggested ruling: either S37 also names the count test, or Ordering asks for
  the count in every commit that changes it (what the tester's first pass and
  these review commits did). No code change either way.
- **S42 (the tester's, still open)** — AC38's "every rejected id … is 404
  `unknown_session`" cannot hold for the empty id, which no route can match
  (`not_found`). One word in AC38. No code change.

## For the tester

- `docs/test-reports/feature-ds-i6.md` still says, in its opening paragraph and
  the AC22 coverage row, that `tests_dynamodb/` has not been run against
  DynamoDB Local. The `dynamodb` job at `136428d` has now done so, green
  (reported by the coordinator; log not readable from here). Worth a line.
- The two NITs in your files (`dynamo_double.py`, `hosted_helpers.py`) are
  yours to take or leave.

## For the owner

- **CI has not run on the review commits** (nothing was pushed). Push and
  confirm the five jobs; the changes are to `tests/` and docs only.
- Read the `dynamodb` job's last log line once (above).
- If PR #9's body mirrors `docs/prs/feature-ds-i6.md`, copy the status
  paragraph across.

## Out-of-scope observations

- **`tests/test_browser_suite_wiring.py` (v1, not touched by this PR) has both
  holes fixed above.** Line 98 uses the same `any(…)` over lines that may be
  comments, and the browser tree's `-k` exemption makes `PYTEST_ADDOPTS: -k …`
  an invisible narrowing there too. Worth the same two fixes in a follow-up.
- `tests/test_r40_r41_adapters.py:256` scans "top level only" for SDK imports
  and would miss one inside `try` — the tester's M45 note; unchanged here.
