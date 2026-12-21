# Test report — feature/ds-i8, increment 8 of the hosted demo (R86–R89; AC30, AC31, AC33, AC35)

Tester: tester-agent
Date: 2026-12-21
Spec: `docs/specs/draftsmith-hosted-demo.md` (APPROVED, with its Amendments
through the eighth set of 2026-12-21)
Scope: increment 8: R86–R89 and the increment-8 parts of R66 and R69;
AC30, AC31, AC33 and AC35. AC32 and AC37 are live-only (T28, T29). They were
not attempted. What they will check is under "Live-only".
Code under test: the coder's `4823df2` (`hosting/smoke.py`, `[tool.mypy]
files = ["draftsmith", "hosting"]`), `64ed57d` (`docs/HOSTED.md`, README)
and `661617b` (PR description). `.github/workflows/deploy.yml` came in
earlier on the branch.

**Follow-up (2026-12-21).** Since the first pass (`c93bb03`):

- the coder fixed BUG-16 (`28c8bd1`) and BUG-17 (`fc11019`);
- the PM ruled on S56–S59 (`eaa1c9e`);
- the coder made the gate refuse redirects (`737d2a0`, S57) and added the S56
  runbook text (`f6db82c`).

**Both bugs are fixed.** Their seven strict expected-failures are plain
tests, and the zero-known-bugs test passes unedited.

- **BUG-16's closed set lets nothing identifying through** (verdict under
  BUG-16). 26 new tests show that an out-of-set value in each printed field
  never appears, and that an in-set value does.
- **S57:** 9 redirect tests.
- **S59:** the coder's `docs/HOSTED.md` patch, applied in the same commit as
  the property test that replaces the old pin.
- **N19:** one survivor among 12 new mutants, closed with 3 tests.

**At the head (`59084cf`), the offline suite is green on 3.11.18, 3.12.3 and
3.13.18: 5,715 passed, 6 skipped, 4 deselected, 0 failed, no markers (5,725
collected).** The first pass's text below is kept for the record. Where the
follow-up changed it, the text says so.

(First pass:) **Two low-severity bugs were found, both in `hosting/smoke.py`.
Each is a strict expected-failure, so the branch is red on the
zero-known-bugs test only, as S37 permits for an intermediate commit.**

- **BUG-16.** The smoke output can carry the session id. Problem lines quote
  header values and stage names from the deployment verbatim.
- **BUG-17.** L3 accepts a negated or `IfExists` source-ARN condition.

Nothing else in the workflow, the gate, the smoke check or the document was
found wrong. All 38 mutants were killed.

## Result summary

**At `59084cf`, after the follow-up:**

- **Offline (`tests/`) on Python 3.11.18, 3.12.3 and 3.13.18,** with CI's
  seven credential variables and the sandbox's `AWS_CA_BUNDLE` and
  `ANTHROPIC_BASE_URL` unset: **5,715 passed, 6 skipped, 4 deselected,
  0 failed, 0 xfailed** (5,725 collected). Identical on all three.
- **Browser:** 74 passed.
- **`ruff check .`** is clean on all three. **`mypy`** (41 files) is clean on
  all three, and so is the `package` job's strict step.
- **490 increment-8 tests** (444 at the first pass), plus the 2 R66 tests
  among them as before. The follow-up added:
  - 26 tests in `test_r87_smoke.py` (BUG-16's closed set);
  - 9 in `test_r86_r89_deploy_workflow.py` (S57);
  - a net 8 in `test_r88_hosted_doc.py` (S59: the old pin replaced by 9
    tests);
  - 3 more in `test_r87_smoke.py` (survivor N19).
- **Mutation:** the 38 first-pass mutants were re-run against the fixed code
  and 12 new ones were added. All 50 are killed, after one re-spelling
  (N06, whose target text the fix rewrote) and one closed survivor (N19). Details
  are under "Mutation check".
- **Every follow-up commit was run in full in a scratch clone and is green,**
  and `ruff check .` is clean at each. Each one that moved the count changed
  it (S43).
- **What I edited:** apart from `tests/`, the count and this report, my
  only change is the coder's `docs/HOSTED.md` patch for S59, applied
  unchanged in `8a0659b` and attributed in the commit message.

**At `ab98b0f` (the end of the first pass), kept for the record:**

- **Offline (`tests/`) results were identical on Python 3.11.18, 3.12.3 and
  3.13.18.** The suites ran with CI's seven credential variables unset, and with
  the sandbox's `AWS_CA_BUNDLE` and `ANTHROPIC_BASE_URL` unset too. Neither
  SDK is installed.
  - **5,661 passed, 1 failed, 6 skipped, 4 deselected, 7 xfailed** (5,679
    collected).
  - The **7 xfailed** are the strict expected-failures of BUG-16 (2 cases)
    and BUG-17 (5 cases).
  - The **1 failed** is
    `tests/test_t14_docs.py::TestCaseStudyClaims::test_t14_the_zero_known_bugs_claim_holds`.
    It fails *because* those markers exist. S37 permits that one failure on an
    intermediate commit and forbids it on the merged head.
  - The skips and deselections are the baseline's.
  - Baseline at `661617b`: 5,225 passed, 6 skipped, 4 deselected (5,235
    collected).
- **444 tests are new in increment 8**, in four modules over two helper
  modules:

  | Module | Tests | Covers |
  | --- | ---: | --- |
  | `test_r86_r89_deploy_workflow.py` | 202 | AC30, AC35 |
  | `test_r87_smoke.py` | 159 | AC31 |
  | `test_r88_hosted_doc.py` | 50 | AC33 |
  | `test_yaml_subset.py` | 31 | the workflow reader |
  | `test_r66_page_digest.py` | 2 | the R66 control |

  The two helper modules are `tests/yaml_subset.py` and
  `tests/smoke_helpers.py`.
- **Browser (`tests_browser/`):** 74 passed. Untouched, floor unchanged.
- **`tests_dynamodb/`:** untouched and not run, because it needs DynamoDB
  Local.
- **Lint and types:**
  - `ruff check .` is clean on all three interpreters.
  - `mypy` is clean (41 source files, which now includes `hosting/smoke.py`)
    on all three.
  - The `package` job's `mypy --strict hosting/build_package.py
    hosting/verify_package.py` is clean.
  - The gate program, extracted from `deploy.yml`, passes `ruff check` and
    `mypy --strict` inside the suite.
- **Mutation:** 38 mutants were killed, the 6 cosmetic controls survived, and
  1 control was re-spelt. Details are under "Mutation check".
- **What I edited:** `git diff 661617b --stat -- draftsmith hosting infra
  .github pyproject.toml docs/specs docs/prs README.md docs/HOSTED.md` is
  empty. I edited only `tests/`, the number in `docs/CASE-STUDY.md` (in each
  commit that moved it, S43) and this report.
- **Commit-message slip.** The message of `92151b4` says the count went to
  5,625, where the file it committed says 5,627. 5,627 is what the repository
  collected, and the next commit's message says so. No file is affected.

## How the workflow is tested (AC30, AC35)

The brief asked for the closed-key discipline of the increment-6 `ci.yml`
guards, without the two holes the reviewer closed there.

**The file is parsed, not scanned.** `tests/yaml_subset.py` reads the block
YAML the workflows use:

- mappings and sequences;
- `|` and `|-` block scalars;
- plain, single-quoted and double-quoted scalars;
- `{}`, `[]` and flow lists;
- comments.

It refuses everything else with an error rather than misreading it: anchors,
aliases, tags, `>`, document markers, tabs, flow mappings with content,
repeated keys and escapes. Its 31 tests cover:

- known answers;
- 14 refusals;
- the structure of both real workflow files;
- that every file under `.github/workflows/` is inside the subset.

In a scratch run with PyYAML (3.13 only; PyYAML is not a dependency and is
not used in `tests/`), `load()` equalled `yaml.safe_load` on both files. For
the comparison, `on` was normalised (PyYAML reads it as `True`) and every
scalar was compared as text.

**Closed keys everywhere.** The reader enforces exactly these key sets:

| Level | Keys allowed |
| --- | --- |
| Workflow | `name`, `on`, `permissions`, `env`, `jobs` |
| Job | `if`, `runs-on`, `timeout-minutes`, `environment`, `concurrency`, `permissions`, `env`, `steps` |
| Step | `name`, `env`, `run`, `uses`, `with` |
| Input | `description`, `type`, `required`, `options`, `default` |

So `defaults`, `shell`, `working-directory`, `continue-on-error` and `if` on
a step are each a problem, and the step keys must be exactly those in the
table.

**Narrowing through the environment is closed.** Every `env` mapping is
pinned to its exact keys and values:

- top-level: the two programs;
- each job: the seven `DEMO_*` from `vars.` under their own names,
  `CUSTOM_DOMAIN_DNS_PENDING` (from the input in `deploy`, `"false"` in
  `disable`) and `TF_IN_AUTOMATION`;
- steps: only the gate's `GH_TOKEN`.

The following are refused anywhere outside a comment:

- options a tool reads from the environment: `TF_CLI_ARGS*`, `TF_VAR_`,
  `TF_CLI_CONFIG_FILE`, `TF_DATA_DIR`, `BASH_ENV`, `PYTHONPATH` and
  `PYTHON*` startup variables, `PIP_*`, `AWS_CONFIG_FILE`, `AWS_PROFILE`,
  `AWS_ENDPOINT_URL`, `LD_PRELOAD`;
- `GITHUB_ENV` and `GITHUB_PATH`.

`${{ }}` may appear only in three places:

- job env, as `vars.<same name>` or the input;
- the gate's token;
- the role action's `role-to-assume`, `aws-region` and `role-session-name`.

It may never appear in a `run` or a `name`.

**Comments are never commands.** The order of the steps comes from running
them. Each job's `run` blocks are executed with `bash -e`, which is what
GitHub runs for a step that names no shell: no `pipefail`, so a pipe can
hide a failure unless the script sets it.

- The environment is GitHub's: top-level, then job, then step env, with the
  expressions evaluated. Any expression the harness does not model fails the
  test.
- Stub `python`, `python3`, `terraform`, `aws` and `jq` programs on the PATH
  record their arguments, base64-encoded so that the multi-line gate program
  survives.
- A stub `bash` records its arguments and then really runs, so the variables
  check executes.
- Each `uses` is recorded as `uses <action>`.

The order checks require:

- **deploy:** the gate first. The variables check, checkout, build, verify,
  role assumption, `init`, a `plan` with `demo_enabled=true`,
  `-out=demo.tfplan` and `package_path=…/dist/draftsmith-lambda.zip` (the
  path verified), `apply demo.tfplan`, `create-invalidation --paths
  /static/*`, `wait invalidation-completed`, and the smoke check, in that
  order.
- **In every job:**
  - the smoke check is the last command;
  - no `terraform` or `aws` command runs before the role is assumed;
  - `terraform` runs only with `-chdir=infra/demo` and never with
    `-target`, `-replace`, `-destroy` or `-refresh`;
  - `aws` is only `get-`, `describe-` or `list-`, or the two CloudFront
    invalidation calls.
- **disable:** ends with the apply of `demo_enabled=false`, and runs no `aws`
  command and no smoke check.
- **print-oidc-subject:** runs exactly the gate and `python3 -I -`.

The smoke step's arguments were checked for each combination of hostname
and pending flag.

**Every failure fails the run.** Every distinct command of a good run, and
the checkout and role actions, is made to fail in turn. The job must fail
and must run nothing after it. Four samples show the guard catches
`|| true`, `set +e`, a masked gate and a pipe that hides the verifier.

**Controls.**

- **61 file samples** each break one property. Each was confirmed to fail
  for its own reason. They include every trigger R86 (a) names plus
  `workflow_call`, and the samples AC30 names: a stored-key input, an action
  pinned by tag, and a smoke step with `continue-on-error`. AC35's sample
  (role assumed before the gate) is among the order samples below.
- **15 order samples:**
  - AC30's smoke-before-apply;
  - AC35's assume-before-gate;
  - smoke or apply present only in a comment;
  - `exit 0` before smoke;
  - an unverified archive;
  - `-target`;
  - `/*` invalidated;
  - an AWS write outside Terraform;
  - and others.
- **4 failure samples** (listed above).
- A hidden option in a comment sets nothing, and outside one it is seen.

**`ci.yml` gains nothing (R86, last sentence).** It has:

- no `secrets.`;
- no `id-token`;
- no role action;
- no `permissions` at workflow or job level;
- no `AWS_*` in any job or step env except the `dynamodb` job's dummies
  (`notarealkey`, and a loopback endpoint).

A control confirms the check sees an added OIDC permission.

### The gate (R89, AC35)

The program is taken from `env.R89_GATE_PROGRAM` and imported with
`runpy.run_path(..., run_name="r89_gate")`, which only defines its functions
(A-o2).

**`gate_problems` passes 5 compliant responses:**

| Response | Shape |
| --- | --- |
| selected branches | `custom_branch_policies: true` |
| protected branches | ratified 2026-12-21 |
| a team reviewer | |
| a wait timer as well as reviewers | |
| `can_admins_bypass: false` | not examined, as ratified |

**It fails 20 responses, each with the reason named.** The reasons are:

- no protection rules;
- the rules key absent;
- a wait timer only;
- an empty reviewer list;
- reviewers that are not a list;
- a reviewer with an empty identity;
- a reviewer of type `Bot`;
- an all-branches policy, as `null` and as absent;
- false/false;
- string or number flags;
- another environment's name;
- non-JSON;
- non-UTF-8;
- an empty body;
- a JSON list;
- 404, 403, 500, and status 0 (no answer).

All three failures of one response are named at once. `ref_problems` accepts
only `refs/heads/main` (6 cases).

**`fetch()` and `main()` were tested with `urllib.request.urlopen` patched:**

- `fetch()` sends the exact URL, `GET`, `Bearer <token>`, the Accept
  header, timeout 30 and a read limit of `MAX_BODY + 1`.
- An HTTP error gives `(code, b"")`. `URLError`, timeout, connection reset
  and `ValueError` give `(0, b"")`.
- `main()` passes a gated environment with the exact "ok" line.
- `main()` refuses before asking anything for: the wrong ref; a bad or
  unset `GITHUB_REPOSITORY`; an http API URL; an API URL with a query; no
  token.
- `main()` fails the run for a wait-timer-only answer, 404, no answer and
  non-JSON.
- An oversized body is treated as no answer.
- The token never appears in the output.

**Run as the step runs it** (`bash -c 'python3 -I -c "$R89_GATE_PROGRAM"'`
in a subprocess):

- Off `main`, it fails with exactly two lines and asks nothing.
- Against a closed loopback port it fails with "could not be read (HTTP
  status 0)", which shows an unreadable environment is a failure, not a skip.

**`ruff check` and `mypy --strict`, run on the extracted text with the
repository's `pyproject.toml`, both pass.** Each has a failing control:

- the program with a duplicated `import os`/`import json` fails ruff (F811);
- with `ref_problems` untyped, it fails mypy (`no-untyped-def`).

**The variables check** was run with real bash:

- It passes the four combinations of hostname and pending flag.
- It fails 22 malformed values, naming the variable and never printing the
  value. They include a region carrying `; touch pwned` and a role ARN
  carrying `$(touch pwned)`; neither file is created.
- It fails each of the five required variables when missing, both pairing
  errors, and a pending flag other than true or false.

**The subject printer (R86 (h))** was run in-process with `urlopen` patched.

- It prints exactly `OIDC subject (github_oidc_subjects): <sub>`.
- It requests `audience=sts.amazonaws.com`, appended with `&` or `?`, with
  the bearer token.
- It never prints the token or the bearer.
- Seven bad answers each fail with one line:
  - no answer;
  - not JSON;
  - a one-part token;
  - no `sub`;
  - a multi-line `sub`;
  - an empty `sub`;
  - a numeric `sub`.
- With no request URL it fails without asking.
- The step itself, run by bash with a real Python, passes the heredoc intact.

Not required by the spec, but checked in scratch: the subject printer, once
extracted, is also clean under `ruff` (apart from the missing final newline
that extraction removes) and under `mypy --strict`.

## How the smoke check is tested (AC31)

**The walkthrough runs in-process.** `tests/smoke_helpers.py` gives
`walk()` a transport whose origin is the hosted app over the DynamoDB double.
The origin is reached one of two ways:

- through `TestClient`;
- through the real Lambda entry module as Function URL events (base64
  bodies).

An `Edge` stands in for CloudFront as far as the smoke check can see it:

- It answers 403 to a POST whose `x-amz-content-sha256` is not the SHA-256
  of the exact body it carries.
- It reports `X-Cache: Miss from cloudfront`, and `Hit` for a repeated
  `/static/` path.
- It has knobs for an API hit, a static file that never hits, no `X-Cache`
  at all, and overridden headers.

Through both origins, L1, L2 and L6 return no problem, one session is made,
every step R87 names is present, and the session is read back after each of
the six state changes.

**The digest (R66).** Every one of the six POSTs carries the SHA-256 of its
exact body.

- The two bodiless POSTs carry `e3b0c442…b855` and no Content-Type.
- GETs carry no digest.
- With `post_headers` made to hash one extra byte, the edge refuses
  `POST /api/sessions` and L1 fails.

**The literals are pinned to the package's constants:** the hosted banner,
the localhost sentence (present in the localhost element, absent from the
hosted one), the CSP, `DEMO_DISCLOSURE`, `TTL_ATTRIBUTE`, the one
environment key, the three Terraform files, `no-store`, the font names, the
control path and its five tries, the two policy actions, and the header
`app.js` sends. Standard library only was checked by AST, with three
non-standard imports caught as controls.

**L1–L7, with AC31's failing inputs and more:**

| Check | Failing inputs | Count |
| --- | --- | ---: |
| L1 | a localhost-mode app; the page 500 or without or with two banners; create 500; a wrong stage; select 409; not ready; a failed download; a zip that is not a zip, has an extra file or misses one; no disclosure; no HTTP answer at all; an unusable session id | 12 broken answers + 3 |
| L2 | an API hit; no `no-store`; three near-misses of `no-store`; a static file that never hits; **no `X-Cache` at all (not a miss)**; the hit classifier on 7 values; the five-try cap; `architecture.md` 200 before generation; a stale read; no read-back | |
| L3 | the direct GET or POST 200, 401 or unanswered; `NONE`; the URL config missing; principal `*`, `{"AWS": "*"}`, two services; a third statement; one statement; another distribution; a wildcard source ARN; no condition; `Deny`; `lambda:*`; the same action twice; the policy missing or not JSON; the distribution ARN missing; direct requests unsigned | 20 |
| L4 | an extra env key, no env, another key, another role, missing evidence | |
| L5 | absent concurrency; 0; 11 even when configured; not as configured; a boolean; absent maxima; a raised write maximum; TTL `DISABLED`; `ENABLING`; another attribute; no retention; other retention; the group absent; a group matching by prefix only; no configuration | 14 + 1 |
| L6 | a font with different bytes; the digests are the repository files'; a changed, padded, missing or doubled CSP; no `nosniff`; no, short or doubled HSTS; HSTS parsing on 7 values | |
| L7 | the premise on 9 combinations; the custom hostname walked as well (its own edge); pending stated in the first line with nothing checked there; configured but neither checked nor pending; a hostname that does not answer | |

**`run()` end to end** for a compliant deployment gives six passing checks in
output order, and each kind of missing evidence or wrong answer fails its
own check.

**Nothing secret is printed.** Across six deployments, compliant and failing
four ways, no session id and no answer text appears in the output. A control
shows the search finds an id when one is there. **BUG-16** is the case this
does not cover.

**`main()`:**

- It exits 0 with a line per check and "all 6 checks passed".
- It exits 1 with `smoke: FAILED L4 provider lock, L5 ceilings`.
- Pending is the first line.
- Usage errors exit 2.
- Missing or unreadable evidence is `None`.

**`https_transport`** was run against a loopback HTTP server:

- A redirect is returned, not followed.
- Repeated headers are all kept, and `header()` returns `None` for them.
- A dead port raises `TransportError("URLError")` and nothing else.
- Certificate verification is not turned off.

**The workflow and the script agree:**

- The nine evidence files the workflow writes are `EVIDENCE_FILES`.
- The flags the workflow passes are flags `main()` takes.
- Every plan variable and output name that `smoke.py` and the workflow read
  is declared by `infra/demo`, and the workflow's `-var`s are exactly the
  root's non-ceiling variables. Controls cover a misspelt variable and an
  undeclared output.

## How the document is tested (AC33)

- **Both roots' variable tables:**
  - names equal the declarations;
  - each default is rendered from `variables.tf`;
  - required variables read "none (required)";
  - the listed outputs equal the root's.
- **The environment table** is the seven variables, in order. They equal
  the `vars.` the workflow reads, and each "`x` output" source exists in the
  bootstrap.
- **The demo table** says "— (default)" exactly for the variables the
  workflow does not pass, and names the right `DEMO_*` for those it does.
- **Ceiling table:** every figure is recomputed from the defaults
  (concurrency 5, reads 50, writes 25) and the root's literals (512 MB,
  10 s) by the spec's formulas over 2,678,400 s:
  - 13,392,000 s;
  - 6,696,000 GB-s;
  - 50/s;
  - 133,920,000 requests;
  - 66,960,000 WRU;
  - 133,920,000 RRU;
  - 2.16 GB per day from 25 KB/s;
  - logs bounded by invocations;
  - CloudFront "unbounded".

  A control changes a default and checks that the expected figures move.
- **The two stop commands:**
  - `put-function-concurrency --region us-east-1 --function-name
    draftsmith-demo --reserved-concurrent-executions 0`, built from the
    defaults;
  - get, `Enabled = false`, `--if-match`, update-distribution;
  - the statement that they bypass the approval gate.
- **The cost tag (moved from AC36):**
  - the activation and confirmation commands, both for the tag key the roots
    set (`project`), everywhere in the document;
  - both "24 hours" waits;
  - not retroactive;
  - Cost Explorer with "non-zero usage";
  - "What the tag filter never sees", including before activation, the
    hosted zone, taxes, and a removed or changed tag;
  - the account-wide budget, "which this project does not manage";
  - neither Terraform root touches the activation.
- **Amounts:** every money amount in the document (and in the README
  section) is in a sentence that calls it a suggestion. There are two, both
  "5 USD … suggested".
- **The S54 statement:** "IAM cannot bound the value
  `PutFunctionConcurrency` sets", "up to the account's unreserved pool",
  "starved".
- **Other checks:**
  - the smoke table's rows are L1–L7, and `smoke.py` names checks L1–L6
    that way;
  - the `deploy` row's arrow chain is in the workflow's step order;
  - the mandatory environment steps (exact name, required reviewers,
    selected branches with only `main`, "mandatory", an unreadable
    environment fails);
  - Terraform 1.12.2 is the same in the `infra` job, both deploy jobs and
    the document;
  - the README section links `docs/HOSTED.md` and names the workflow;
  - every relative link and anchor in the document resolves.
  - The README's pinned v1 statements are `test_t14_docs.py`'s, which pass
    unedited.
- **19 document samples,** plus the table and figure samples, each break one
  check.

## The R66 control

The narrowed scan of `fa5c381` is factored into `server_files()` and
`header_mentions()`; its own assertion is unchanged.

- On a stand-in tree, it finds the header in a module deep in the package
  (`X-Amz-Content-SHA256`, mixed case) and in the entry module.
- A `smoke.py` there is outside its scope.
- On the real tree, `smoke.py` names the header and is not in the scanned
  set.

## Coverage table

| AC | What is asserted, and the control that shows the check can fail | Tests | Result |
| --- | --- | --- | --- |
| **AC30** (R86 (a)) | `workflow_dispatch` only; exactly `action` (a required choice of the three) and `custom_domain_dns_pending` (boolean, default false); no input named like a credential. Samples: push, pull_request, pull_request_target, schedule, workflow_call, a key input, a fourth action, default true | `TestTheWorkflowAsReadR86` | PASS |
| AC30 (b) | top-level `permissions: {}`; each job exactly `id-token: write`, `contents: read`, `actions: read`. Samples: top-level read, absent, an extra job permission, `contents: write`, no `id-token` | same | PASS |
| AC30 (c) | every job: `environment: hosted-demo` (a string), concurrency `draftsmith-hosted-demo` and never cancelling; `if` exactly its action. Samples: none, other, mapping; other group, cancel, none; unconditional, wrong condition | same | PASS |
| AC30 (d) | no `secrets.`, no key variable or input anywhere; the role action's inputs exactly R86's with audience `sts.amazonaws.com`; `vars.` only in job env under its own name and in the role action's two inputs, never in a script; job env exact; the variables check is step 1 and precedes both `with` uses; the check itself run on good and bad values. Samples: `secrets.`, an access-key env, an access-key input to the action, a renamed variable, `vars.` and an input inline in a run | same; `TestTheVariablesCheckR86` | PASS |
| AC30 (e) | every `uses` is `owner/repo@<40 hex>`; checkout with `persist-credentials: false` (boolean). Samples: a tag, a short SHA, `docker://`, a local action; true, `"false"`, missing | same | PASS |
| AC30 (f) | the order, from what runs; smoke last; no step-level `if:` or `continue-on-error`; every command's failure fails and stops the job. Samples: smoke before apply, smoke commented out, `exit 0`, `\|\| true`, `set +e`, a pipe, an unverified archive, `-target`, `/*`, an AWS write, `if: always()`/`success()`, `continue-on-error` on the smoke step | `TestTheWorkflowAsRunR86` | PASS |
| AC30 (g) | disable: gate, check, build, verify, assume, init, plan `demo_enabled=false`, apply, nothing after; no `aws`, no smoke. Samples: enables, runs smoke | same | PASS |
| AC30 (h) | print: the gate, then the printer only; no action, no role; prints only `sub`, requests the audience, never the token. Samples: assumes a role, runs `aws` | same; `TestTheSubjectPrinterR86h` | PASS |
| AC30, `ci.yml` gains nothing | no `secrets.`, `id-token`, role action, `permissions`; `AWS_*` only as the `dynamodb` job's dummies | `TestCiGainsNothingR86` | PASS |
| AC30, closed keys and environment | workflow, job and step key sets closed; top-level, job and step env exact; tool options and `GITHUB_ENV`/`GITHUB_PATH` refused outside comments, seen when outside one, ignored inside. Samples: `defaults`, `continue-on-error` on a job, `shell`, `working-directory`, a step env, `TF_CLI_ARGS*` at top level and in a job, `TF_VAR_`, `BASH_ENV`, a `GITHUB_ENV` write, a fourth job, an extra top-level env, an anchor | `TestTheWorkflowAsReadR86` | PASS |
| **AC35**, the judgement | passes selected and protected branches, a team, a wait timer as well, admins not bypassing; fails no rules, a wait timer only, an empty list, all branches (null and absent), restricting nothing, another name, unreadable answers of seven kinds | `TestTheGateJudgementAC35` | PASS |
| AC35, the program | `fetch` and `main` with `urlopen` patched; refusals before asking; the ref; oversized bodies; the token never printed; two subprocess runs | `TestTheGateProgramR89`, `TestTheGateAsTheStepRunsIt` | PASS |
| AC35, "first step for every action, precedes the role, no `if:`/`continue-on-error`" | step 0 of each job is exactly the gate with `GH_TOKEN`; it runs first. Samples: missing, after checkout, `if:`, `continue-on-error`, without the token, without `-I`, another program, the role assumed first (AC35's sample) | `TestTheWorkflowAsReadR86`, `…AsRunR86` | PASS |
| AC35 (2026-12-21, S57), redirects | 301/302/303/307/308 from a loopback stub fail the gate, one request carries the token, the target sees none; same-server redirect not followed; a 200 passes; the premise control | `TestTheGateFollowsNoRedirectS57` | PASS |
| AC35 (2026-12-21), ruff and `mypy --strict` | the extracted program passes both; a program with a duplicate import fails ruff; one untyped def fails mypy | `TestTheGateProgramIsLintedAndTypedAC35` | PASS |
| **AC31**, in-process | L1, L2 and L6 pass through `TestClient` and through the Lambda entry module; every POST's digest is its body's; a wrong digest is refused and fails L1 | `TestWalkthroughInProcessAC31` | PASS |
| AC31, each named input fails its check | localhost app (L1); API hit, no `no-store`, a static file never hit (L2); direct 200, `NONE`, `*` principal, a third statement, a wrong source ARN (L3); an extra env key (L4); absent concurrency, absent maxima, TTL disabled, no retention (L5); a font with other bytes, a changed CSP (L6); and the rest of the L1–L7 table above | `TestL1…`–`TestL7…`, `TestTheRunAC31` | PASS |
| AC31 / R87, "prints no session id and no transcript text" | six deployments, none prints an id or an answer; control; BUG-16's two cases; for each of 11 printed fields an out-of-set value never appears and an in-set one does; no member names, actions or keys listed; a deployment echoing the id everywhere | `TestNothingSecretIsPrintedR87`, `TestOnlyTheClosedSetIsPrintedBUG16` | PASS (BUG-16 fixed, `28c8bd1`) |
| R87 L3, "a source-ARN condition equal to this distribution's ARN" | five negated or `IfExists` operators fail; another operator beside a correct `ArnLike` is reported; three positive operators pass | `test_bug17_…` | PASS (BUG-17 fixed, `fc11019`) |
| R87, the script | standard library only; literals pinned; `main` exit codes; evidence loading; the transport; workflow agreement; names declared by the root | `TestTheScriptR87`, `TestMain`, `TestHttpsTransport`, `TestWorkflowAndScriptAgree` | PASS |
| **AC33** | variables of both roots and the environment, defaults, outputs; ceiling figures recomputed; both stop commands; the unbounded residual; cost-tag activation, both waits, the effectiveness check, the blind spots, the account-wide budget; every amount a suggestion; the S54 statement; README link; the deploy row; Terraform pin; links. Controls on each | `test_r88_hosted_doc.py` | PASS |
| R88 (2026-12-21, S59), quoted versions | every quoted `x.y.z` names exactly the jobs that pin it; no "CI pins" without a job; 5 samples and a changed pin fail | `TestQuotedVersionsNameTheirJobS59` | PASS |
| R66 (2026-12-21), the narrowed scan | the scope and matching on a stand-in tree; `smoke.py` names the header and is out of scope | `test_r66_page_digest.py` | PASS |
| R69 (2026-12-21) | the property from `fa5c381` holds with `files = ["draftsmith", "hosting"]` | `test_r68_r69_boundaries.py` | PASS |
| **AC32**, **AC37** | — | — | **Live-only** (below) |

## Live-only: what AC32 and AC37 will check

Nothing here was attempted offline. These are what the first two live runs
(T28, T29) are the only evidence for:

- **AC32** (first deploy, dispatched with `custom_domain_dns_pending=true` if
  a hostname is configured), L1–L6 against the CloudFront domain:
  - CloudFront's SigV4 signing is accepted by the Function URL, and unsigned
    direct GET and POST get 403 (L3). The offline `Edge` *models* this; only
    AWS can show it.
  - POSTs carrying `x-amz-content-sha256` are accepted with and without a
    body (L1). The offline digest checks show the script sends the right
    value, not that CloudFront and Lambda agree with it.
  - Real Function URL events match the canned ones `lambda_origin` uses (L1,
    L6).
  - The edge caches `/static/*` and nothing else, and the control sees a real
    `Hit` within five tries (L2).
  - DynamoDB accepts the store's expressions (L1); TTL, concurrency and both
    maxima are in force as configured; the environment and role are as built
    (L4, L5).
  - Also only the live run can show the following, which the offline tests
    assume:
    - GitHub's "Get an environment" response, read with the job's token and
      `actions: read`, carries `protection_rules` with reviewers and
      `deployment_branch_policy` in the shape `gate_problems` reads;
    - a skipped job requests no approval (A-o1);
    - `ubuntu-24.04` has `python3`, `jq` and the AWS CLI v2;
    - the four pinned SHAs exist and take the inputs used.
- **AC37** (second bootstrap application with `distribution_id`, second
  deploy with default inputs):
  - the pinned deploy policy suffices for an ordinary deploy;
  - L1–L6 pass again;
  - with a hostname, L7 passes against `https://<custom_domain>` with a valid
    certificate, which shows the zone, the certificate, the alias and DNS;
  - the tag conditions and the pinned ARN behave as R92 assumes;
  - the cost tag can be activated, and a day or two later Cost Explorer shows
    `project=draftsmith-demo` with non-zero usage (R91).

## Bugs found

### BUG-16 — the smoke output can carry the session id (R87: "prints no session id") — FIXED in `28c8bd1`

**The fix.** A value received from the deployment is printed only if it is
a whole number or in a closed set the script defines:

- the five stage names;
- CloudFront's own `X-Cache` forms, matched in full;
- the app's two `Cache-Control` values;
- `AWS_IAM` and `NONE`.

Anything else prints as "an unexpected value". In addition:

- zip member names, policy actions and environment keys are no longer
  listed;
- a transport error's detail is shown only when it has an exception class
  name's shape (letters only, ending `Error`, `Exception` or `Timeout`);
- the configured hostname is printed only when it has a hostname's shape.

**Verdict: accepted. Nothing identifying gets through.** I read every
interpolation in `smoke.py` and checked what each can contain:

- **Fixed strings.** The four closed sets and the stage names are fixed
  strings, so they can carry no session data. `X-Cache` is matched in full,
  so a suffix makes the value unexpected.
- **Whole numbers.** These come from three places:
  - HTTP status codes, which `http.client` limits to three digits;
  - header and statement counts;
  - the AWS evidence and the owner's plan variables, which the deployment's
    HTTP answers cannot reach.
- **Error kinds.** A session id is hex with hyphens, which the error-kind
  pattern cannot match.
- **The hostname.** It comes from the owner's configuration, not from the
  deployment.

The one residue is a covert channel. A deliberately hostile deployment could
encode bits in, for example, how many `X-Cache` headers each step returns.
That is not a bug: such a deployment already holds every session id and can
publish it anywhere. R87's concern is an accidental echo into a public log,
and that is closed.

**New tests:** `TestOnlyTheClosedSetIsPrintedBUG16`.

- 11 fields, each given an out-of-set value carrying a marker that must not
  appear, and an in-set value that must appear (so the absence is not
  vacuous). The fields are:
  - the stage after a step;
  - the stage read back;
  - Cache-Control;
  - X-Cache;
  - AuthType;
  - reserved concurrency;
  - a table maximum;
  - log retention;
  - a configured value;
  - a transport error;
  - the configured hostname.
- Zip member names, policy actions and environment keys are not listed.
- A deployment that appends the session id to every header and stage prints
  no id and does print "an unexpected value".

All 17 of the new failure cases fail on the pre-fix `smoke.py`.

(First pass:)

`hosting/smoke.py` keeps the id out of its own labels (`walk()` labels never
name it), but several problem lines quote values the deployment sent,
verbatim:

| Function | Problem line |
| --- | --- |
| `judge_never_cached` | `{step.label}: Cache-Control is {cache_control}, not ['no-store']` |
| `judge_never_cached` | `{step.label}: served from the edge cache ({x_cache[0]})` |
| `judge_never_cached` | `the session read right after {after_step} showed {seen}, not {expected}` (`seen` is the stage string from the response) |
| `judge_walkthrough` | `{step.label} left the session in {_stage(...)}, not …` |

**Reproduced** (`tests/test_r87_smoke.py::TestNothingSecretIsPrintedR87::test_bug16_an_id_echoed_by_the_deployment_is_not_printed`,
2 cases). A deployment whose `/api/sessions/{id}` responses carry
`Cache-Control: private, Hit from cloudfront <id>` (or that `X-Cache`) makes
the L2 FAIL line print the session id. The workflow log of a public
repository is public.

- **Reachability:** a correct deployment never echoes the id. The output is
  printed exactly when the deployment is not behaving as built, which is when
  its headers are least trustworthy. Low.
- **Fix:** do not quote deployment-supplied values. Describe them instead,
  for example "Cache-Control is not exactly no-store", "served from the edge
  cache", "showed another stage". Alternatively, pass the id to the
  judgements and redact it. The first is simpler and also covers anything
  else a header might carry.
- **When fixed:** the two cases' strict `xfail` marker must be removed (my
  edit); the control stays.

### BUG-17 — L3 accepts a negated or IfExists source-ARN condition (R87 L3) — FIXED in `fc11019`

**The fix.** A source ARN counts only under `SOURCE_ARN_OPERATORS` =
{`ArnLike`, `ArnEquals`, `StringEquals`}. Any other operator naming
`aws:SourceArn` is an L3 problem of its own, even beside a correct
`ArnLike`.

The five cases now pass as plain tests. The second half of the fix was
untested (mutant N19 survived), so three cases now pin it with the exact
line. That behaviour is stricter than R87 requires: conditions are ANDed, so
such a statement is no wider. It is harmless.

(First pass:)

`_source_arns` collects `aws:SourceArn` from **every** condition operator.
So a statement for `cloudfront.amazonaws.com` whose condition is
`ArnNotLike` / `ArnNotEquals` / `StringNotEquals` / `ForAnyValue:ArnNotLike`
on this distribution's ARN passes L3. Such a statement admits every
distribution *but* this one. So does `ArnLikeIfExists`, which admits a
request that carries no source ARN at all. R87 L3 requires "a source-ARN
condition equal to this distribution's ARN".

**Reproduced:** `TestL3OriginLock::test_bug17_l3_refuses_a_negated_source_arn_condition`,
5 cases. The controls `ArnLike`, `ArnEquals` and `StringEquals` pass.

- **Reachability:** Lambda's `AddPermission`, the only way to write the
  policy, emits `ArnLike` for `--source-arn`, so the deploy role cannot
  produce these documents through the API. Low.
- **Why it still matters:** `docs/HOSTED.md` ("What the deploy role can do")
  names L3 as *the* check for the one gap R83 leaves (a CloudFront grant
  without this distribution's ARN).
- **Fix:** count a source ARN only under `ArnLike`, `ArnEquals` or
  `StringEquals` (case-insensitive, no set prefix, no `IfExists`), and treat
  any other operator naming `aws:SourceArn` as a problem.

## Mutation check

Each mutant was made in its own clone under `/tmp`. Each run used the five
increment-8 modules plus `test_r68_r69_boundaries.py` (523 tests) on 3.13,
and stopped at the first failure.

**38 mutants, all killed.** The brief's list is covered in full: the gate
accepting an empty reviewer list (M01) or all branches (M02); a step-level
`if:` on the smoke step (M08); `pull_request` added (M09); an action pinned
by tag (M10); L2 treating a missing X-Cache as a miss (N01); L3 accepting a
`*` principal (N02); L4 ignoring an extra env key (N03); L5 accepting 11
(N04); L6 skipping the CSP (N05); L7 passing a configured but unchecked
hostname (N06); the digest over different bytes (N07).

| Id | Mutant | Killed by |
| --- | --- | --- |
| M01 | gate: `reviewer_count(rule) >= 0` (an empty list passes) | `…_fails[an-empty-reviewer-list]` |
| M02 | gate: an all-branches policy adds no problem | `…_fails[all-branches-null]` |
| M03 | gate: `protected_branches is not None` | `…[a-policy-restricting-nothing]` |
| M04 | gate: only status ≥ 500 is a failure | `…[not-found]` |
| M05 | gate: any `refs/` passes the ref check | `test_r89_the_run_must_be_on_main` |
| M06 | gate: any non-null name passes | `…[another-environment]` |
| M07 | gate: `token …` instead of `Bearer …` | `test_r89_fetch_asks_for_the_environment_with_the_jobs_token` |
| M08 | `if: success()` on the smoke step | `test_r86_every_property_holds_on_the_file` |
| M09 | `pull_request` added | same |
| M10 | `actions/setup-python@v7.1.0` | same |
| M11 | `python hosting/smoke.py … \|\| true` | `test_r86_every_failure_fails_the_job_and_stops_it[deploy]` |
| M12 | `disable` in its own concurrency group | `test_r86_every_property_holds_on_the_file` |
| M13 | region shape check `.` | `test_r86_a_malformed_variable_fails…[DEMO_AWS_REGION-…]` |
| M14 | the subject printer also prints the token | `test_r86h_prints_only_the_sub_claim` |
| M15 | invalidate `/*` | `test_r86_each_job_runs_its_steps_in_order` |
| M16 | `persist-credentials: true` | `test_r86_every_property_holds_on_the_file` |
| M17 | gate prints part of the token on failure | `test_r89_main_refuses_before_asking` |
| N01 | L2: no `X-Cache` is not a problem, and not a hit | `test_r87_l2_a_missing_x_cache_is_not_a_miss` |
| N02 | L3: principal `*` counts as CloudFront | `…_fails_on_each_wrong_answer[principal-star]` |
| N03 | L4: only requires the key to be present | `test_ac31_l4_fails[extra-environment-key]` |
| N04 | L5: `1 <= reserved <= 11` | `test_ac31_l5_fails[concurrency-11-even-if-configured]` |
| N05 | L6: CSP not checked | `test_ac31_l6_a_changed_header_fails[…]` |
| N06 | L7: configured, unchecked and not pending passes | `test_ac31_l7_…[draftsmith.example.com-None-False-False]` |
| N07 | digest of `body + b"\n"` | `test_ac31_l1_l2_l6_pass_against_the_hosted_app` (the edge refuses) |
| N08 | L1: the localhost sentence ignored | `test_ac31_l1_a_localhost_mode_app_fails` |
| N09 | L2 control reads six tries | `test_r87_l2_the_control_takes_at_most_five_tries` |
| N10 | HSTS `>` a year | `test_ac31_l1_l2_l6_pass_against_the_hosted_app` |
| N11 | L3: `len(statements) > 2` | `…[one-statement]` |
| N12 | a step label names the session path | `test_r87_no_session_id_or_answer_reaches_the_output[api-hit]` |
| N13 | failures exit 0 | `test_r87_exit_1_naming_every_failed_check` |
| N14 | the transport follows redirects | `test_r87_a_redirect_is_an_answer_not_followed` |
| N15 | L5: the TTL attribute unchecked | `test_ac31_l5_fails[ttl-other-attribute]` |
| N16 | `TransportError(str(error))` | `test_r87_no_answer_is_a_transport_error_named_by_class_only` |
| N17 | L1: extra zip files accepted | `…[zip-extra-file]` |
| D01 | a GB-seconds figure wrong in the document | `test_ac33_the_figures_are_the_defaults_computed` |
| D02 | the confirmation command for `Project` | `test_ac33_the_document_holds[cost tag]` |
| D03 | "Its amount is 5 USD a month" | `test_ac33_the_document_holds[amounts]` |
| D04 | `reserved_concurrency` default 6, document unchanged | `test_ac33_every_variable_of_both_roots_and_of_the_environment` |

**M02's first run was invalid.** In the first batch its search text lacked
the four-space indentation the program has inside `deploy.yml`, so the
mutant was never applied and the harness reported it as surviving. Re-run
with the right text, it was killed.

**Cosmetic controls.** C01–C04, C06 and C07 survived (523 passed each):

- C01: a workflow comment;
- C02: the gate's docstring;
- C03: a local variable renamed in `judge_headers`;
- C04: an input description;
- C06: a docstring in `smoke.py`;
- C07: a sentence of the document.

**C05** reworded "It is a detector, not a limit." in `docs/HOSTED.md`, and
one test failed: the `a-dollar-amount` document control. That control uses
the sentence as the place to insert its sample, and it asserts that the
sentence exists, so that a reworded document cannot silently turn the control
into a no-op. This is the intended failure of a stale anchor, not a check
judging prose. C07 replaced C05 as the prose control and survived.

### Follow-up: the fixes, S57 and S59

All 38 first-pass mutants were re-run against the fixed code, with 573 tests
in scope. All are killed again. One was re-spelt: N06's target sentence was
rewritten by BUG-16's fix, so it now disables the premise check
(`if custom_url is None and not dns_pending:` → `if False:`).

12 new mutants are listed below. All are killed, N19 after its survivor was
closed.

| Id | Mutant | Killed by |
| --- | --- | --- |
| M18 | **the gate's redirect handler restored** (`build_opener()` without `RefuseRedirects`) | `test_s57_a_redirect_fails_the_gate_and_the_token_goes_once[301]` |
| M19 | `RefuseRedirects` keeps the base class's `redirect_request` (method renamed away) | same |
| N18 | BUG-17 reopened: `ArnLikeIfExists` counts as a source-ARN operator | `test_bug17_l3_refuses_a_negated_source_arn_condition[ArnLikeIfExists]` |
| N19 | BUG-17's second half dropped: another operator beside `ArnLike` not reported | **survived** (573 passed); closed by `test_bug17_another_operator_beside_a_correct_arnlike_is_reported` (`59084cf`) |
| N20 | BUG-16 reopened: any stage shown | `test_bug16_an_out_of_set_value_never_appears[stage after a step]` |
| N21 | any Cache-Control shown | `test_bug16_an_id_echoed_by_the_deployment_is_not_printed[cache-control]` |
| N22 | X-Cache matched by prefix, not in full | `…_not_printed[x-cache]` |
| N23 | non-numbers shown as given | `…_never_appears[reserved concurrency]` |
| N24 | any transport error text shown | `…_never_appears[transport error]` |
| N25 | any hostname shown | `…_never_appears[configured hostname]` |
| N26 | any AuthType shown | `…_never_appears[AuthType]` |
| D05 | S59 reopened: "the Terraform version CI pins (1.12.2)" | `test_s59_every_quoted_version_names_the_job_that_pins_it` |

M19's first spelling called `super().redirect_request` with a
`type: ignore`. The strict-mypy test killed it before the redirect tests
ran, so it proved nothing about them. It was re-spelt in a type-correct form
and is killed by the redirect test.

**Controls.** The cosmetic controls C01–C04, C06 and C07 survive again. C05
fails as before: its sentence is the anchor of a document control, which
asserts that the anchor exists.

## Spec flags for the PM

**Rulings (`eaa1c9e`, ninth set of 2026-12-21):**

- **S56** (another branch): `cloudfront:CreateAction` does not exist, so
  `TagDistributionOnCreate` grants nothing; it is kept as harmless. A refused
  first create is remedied by the owner by hand or by a new ruling, never by
  widening the deploy role (R88, R92). The runbook text came in `f6db82c`.
  No new test of mine: the bootstrap policy tests (AC34) are unchanged by
  this ruling, and the runbook prose is not asserted.
- **S57**: the gate follows no redirect, and any 3xx fails (R89, AC35). Done
  in `737d2a0`; tested in `TestTheGateFollowsNoRedirectS57`, against
  loopback stubs:
  - 301, 302, 303, 307 and 308 each fail the gate;
  - the API stub sees exactly one request, with the bearer token;
  - the redirect target sees none;
  - a redirect within the same server is not followed;
  - a 200 still passes;
  - a control shows plain urllib *would* re-send the token.

  `fetch` now calls `urllib.request.install_opener`, which is process-wide.
  That is harmless in the one-shot program, but in the test process it would
  leak into later tests, so the `gate` fixture restores urllib's global and a
  test checks that it does.
- **S58**: the coder brings the case study's unchecked figures up to date in
  the increment's last commit (T27). I left them.
- **S59**: any quoted tool version names the job that pins it (R88). The
  coder's patch is applied in `8a0659b`. The old exact-sentence test is
  replaced by the ruling as a property, read from the workflows
  (`TestQuotedVersionsNameTheirJobS59`): in every prose paragraph that quotes
  an `x.y.z` version, the jobs named in backticks are exactly those whose
  steps pin the quoted versions, and no sentence has "CI" pin anything
  without naming a job.
  - Five samples break it: the old wording, "CI pins", a version with no
    job, the wrong version for the job, and the v1 job misquoted. A changed
    pin in a workflow is seen too.
  - *Interpretation:* "tool version" is read as the three-part versions jobs
    pin (Terraform's). Python appears as "3.12", the function's runtime and
    lock target (R70, R71), not as a quoted tool pin.

**First pass (S56 is in use on another branch; these started at S57):**

- **S57 (low) — the gate sends the job token across redirects.**
  `urllib.request`'s redirect handler copies every header except
  Content-Length and Content-Type to the new request, including
  `Authorization`. That is CPython's code, read here. So a 3xx from
  `GITHUB_API_URL` would carry the job's token wherever it points.
  - GitHub's API redirects only within itself (a renamed repository), and the
    URL is fixed by the runner, so I see no exposure.
  - `smoke.py` refuses redirects; the gate does not.
  - **Options:** accept and say so in R89, or refuse redirects in `fetch` (a
    3xx would then read as "could not be read" and fail closed).
- **S58 (low) — the case study's other figures are stale and untracked.**
  `docs/CASE-STUDY.md`'s summary paragraph now says "~15,400 lines of tests"
  (the test modules hold about 37,700 lines; 35,000 before this increment),
  "in under 30 seconds" (the offline suite takes about two minutes here), and
  "82 commits across 5 increments". Only the test count is a bookkeeping
  value with a test. These figures were already stale before this increment.
  - **Options:** scope the paragraph to v1, or add these figures to the
    bookkeeping rule.
- **S59 (nit) — "Terraform 1.12.2 (the version CI and the workflow pin)".**
  The `infra` job and both deploy jobs pin 1.12.2, but the v1 `terraform`
  job in `ci.yml` pins 1.9.8 (it validates generated bundles). The test pins
  the `infra` job and the workflow. The sentence could say "the `infra` job".

**The coder's assumptions A-o1 to A-o11 are all consistent with the spec as
amended**, and the tests hold the workflow to them:

- A-o1: one job per action, the gate as each job's step 0.
- A-o2: the program in the file, importable without running.
- A-o3: `disable` builds and verifies.
- A-o4: the ref check.
- A-o6: plan to a file, then apply that plan.
- A-o7: read-only evidence calls.

A-o5, A-o8 and A-o10 are live matters (AC32). A-o9 and A-o11 need no test
beyond `test_t14_docs.py`'s.

## For the coder

**Follow-up: nothing is required of the coder.** BUG-16, BUG-17, S57 and
S59 are done, and S58 is the coder's in the increment's last commit, as
ruled.

(First pass:) Required before merge (S37: the merged head may carry no open bug marker):

1. **BUG-16** in `hosting/smoke.py`: no deployment-supplied value in a
   problem line, or a ruling.
2. **BUG-17** in `hosting/smoke.py`: `_source_arns` only under `ArnLike`,
   `ArnEquals` or `StringEquals`, with any other operator on
   `aws:SourceArn` a problem, or a ruling.

When both are fixed, the 7 strict `xfail` cases turn into unexpected passes.
I remove their markers; the controls stay.

For the PM: S57–S59. None requires code unless S57 is ruled "refuse
redirects".

## Commits

On `feature/ds-i8`, oldest first, from this session:

| Commit | What |
| --- | --- |
| `fa5c381` | step 1: R66 scan scoped to the server, R69 pin made a property |
| `d2905c4` | AC31: the smoke check's judgements and the in-process walkthrough; BUG-16, BUG-17; the YAML subset reader and its tests |
| `34e6c46` | R66: a control for the narrowed scan |
| `92151b4` | AC30, AC35: the workflow read and run, the gate, the variables check, the subject printer; names agree with the root |
| `836156d` | AC33: `docs/HOSTED.md` and the README |
| `ab98b0f` | BUG-17 also covers `ForAnyValue:ArnNotLike` and `ArnLikeIfExists` |
| `c93bb03` | the report, first pass |
| `28c8bd1`, `fc11019`, `eaa1c9e`, `737d2a0`, `f6db82c` | coder and PM: BUG-16, BUG-17, rulings on S56–S59, S57, the S56 runbook text |
| `8262738` | BUG-16 and BUG-17 markers removed; BUG-16's closed set tested field by field |
| `7c6ff60` | S57: the gate follows no redirect and sends its token once |
| `8a0659b` | S59: the coder's `docs/HOSTED.md` patch with the property test that replaces the old pin |
| `59084cf` | the extra-operator report of BUG-17's fix (survivor N19) |
| (this file's update) | the report, follow-up |

First pass: every commit after `fa5c381` is red on the zero-known-bugs test
only (S37). Follow-up: every commit is green. Every commit that moved the
count changed it (S43), and `ruff check .` was clean at each.

## How to run

```bash
python -m pip install -e ".[dev]"            # no boto3, no anthropic
python -m ruff check .
python -m mypy
env -u AWS_ACCESS_KEY_ID -u AWS_SECRET_ACCESS_KEY -u AWS_SESSION_TOKEN \
    -u AWS_DEFAULT_REGION -u AWS_REGION -u AWS_PROFILE -u ANTHROPIC_API_KEY \
    python -m pytest -p no:cacheprovider -m "not live_eval"

python -m pytest tests_browser -p no:cacheprovider

# increment 8 only
python -m pytest tests/test_r86_r89_deploy_workflow.py tests/test_r87_smoke.py \
    tests/test_r88_hosted_doc.py tests/test_yaml_subset.py tests/test_r66_page_digest.py
```
