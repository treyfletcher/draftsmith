# Test report — feature/ds-i7, increment 7 of the hosted demo (R70–R85, R90–R92; AC27–AC29, AC34, AC36)

Tester: tester-agent (second session; the increment was started by an earlier
tester session that was stopped part-way)
Date: 2026-12-20
Spec: `docs/specs/draftsmith-hosted-demo.md` (APPROVED, with its Amendments
through the sixth set of 2026-12-20)
Scope: increment 7 only — AC27, AC28, AC29, AC34 and AC36 over R70–R85 and
R90–R92. Nothing was written for increment 8.

**Follow-up (2026-12-20).** The PM ruled on BUG-13 to BUG-15 and S44 to S48
(`f359206`: a new rule V0, V2–V4, V6 and V7 amended, R80 (a), (c) and a new
(e), AC27, AC28 and AC36 amended, AC36's `docs/HOSTED.md` sentence moved to
AC33) and the coder implemented the rulings (`68f6f4a`, `5bf9256`, `7198a0d`,
`d395ffd`, `9b4f6a5`, `435e7ea`, `195020a`). **All three bugs are fixed** and
their eight strict expected-failures are plain tests; the zero-known-bugs test
passes unedited. New coverage for the amended criteria, the coder's three
departures from the ruling (A-n13 to A-n15, all accepted, one with a flag),
26 more mutants and three new flags (S49–S51) are below. Where the first
pass's text says something the follow-up changed, the text says so in place;
the first pass's summary is kept for the record.
**Terraform has not run.** HashiCorp's release host and the provider registry
are blocked from the sandbox this was written in, so there is no `terraform`
binary here. Nothing in `infra/demo`, `infra/bootstrap` or
`infra/demo/tests/` has been through `fmt`, `init`, `validate` or `test`. The
sixteen `terraform test` runs will execute for the first time in CI's `infra`
job. AC28's first sentence ("format, validate and every `terraform test` run
pass …") is therefore **not verified**. What was done instead, and what only
CI can confirm, is under "Terraform: what was checked and what only CI can
confirm" below.

**One thing was found by reading source that would otherwise have been found
by that first CI run.** The test files as inherited asserted each behaviour's
cache policy by overriding the `id` of the managed-policy lookups. Terraform's
mock fills in computed attributes only, and in the locked provider (6.75.0)
that `id` is not computed for two of the three lookup types. Three assertions
would have compared null with a UUID. The files are corrected; R80 (a)'s
"each behaviour's cache policy" cannot be asserted under a mocked provider and
is flagged as S44. Read from the public sources at the pinned tags, not
executed.

**Three bugs were found in `hosting/verify_package.py`, and all three are
fixed:** BUG-13 and BUG-14 (low; found by the earlier session) and BUG-15
(medium): an archive member spelled `./draftsmith/…` was neither compared with
the working tree nor reported, and extracted over the member that was. On the
real built archive with a replaced `draftsmith/__init__.py` appended under
that spelling, the verifier printed `V1-V7 hold` and exited 0; it now reports
V0, V2 and V7 and exits 1.

## Result summary

**At the branch head after the follow-up (`a6a3797` before this report's
update):**

- **Offline (`tests/`), identical on Python 3.11.18, 3.12.3 and 3.13.18, with
  CI's seven credential variables and the sandbox's `AWS_CA_BUNDLE` and
  `ANTHROPIC_BASE_URL` unset: 5,225 passed, 6 skipped, 4 deselected, 0 failed,
  0 xfailed (5,235 collected).** The same on 3.13 as the sandbox is. Neither
  SDK is installed. No strict expected-failure names a bug; the zero-known-bugs
  test passes unedited (S37's rule for the merged head).
- **1,135 increment-7 tests** in the eight modules (1,027 at the first pass,
  108 added in the follow-up).
- **Browser: 74 passed**, untouched.
- `ruff check .` clean; `mypy` clean (38 files); the `package` job's
  `mypy --strict hosting/build_package.py hosting/verify_package.py` clean.
- **The verifier on the real archive**, under CPython 3.12.3: `dist/draftsmith-lambda.zip`
  as built → `verify_package: V0-V7 hold`, exit 0. The same archive with
  `./draftsmith/__init__.py` (changed) and `./draftsmith/extra_module.py`
  appended (AC27's BUG-15 case) → `V0` for each, `V2` for each,
  `V7: refusing to extract an archive that breaks V0`, exit 1. By hand, in a
  scratch copy; the suite holds the synthetic equivalent.
- **Mutation:** 208 mutants and controls re-run at `a6a3797`: 202 killed, the
  six cosmetic controls survive. Of the 24 new mutants of the changed verifier
  code, one survived and was closed (M190). Five old mutants whose target code
  the fixes rewrote were re-spelled for the new code (M16, M23, M24, M120,
  M136); all killed.
- In the follow-up I edited only `tests/`, `docs/CASE-STUDY.md` (the count)
  and this report; `git diff 195020a --stat` lists nothing else. Every
  follow-up commit that moved the count changed it (S43).

**At the end of the first pass (`77402a6`), kept for the record:**

- **Offline (`tests/`), identical on Python 3.11.18, 3.12.3 and 3.13.18:
  5,108 passed, 1 failed, 6 skipped, 4 deselected, 8 xfailed (5,127
  collected).** Run twice on each interpreter: as the sandbox is (it exports
  `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_CA_BUNDLE` and
  `ANTHROPIC_BASE_URL`), and with CI's seven variables plus those two unset.
  Same result. Neither `boto3` nor `anthropic` is installed in any of the three
  environments. The eight increment-7 modules also pass with every proxy
  variable pointed at a dead port.
  - The **8 xfailed** are the strict expected-failures of BUG-13 (2 cases),
    BUG-14 (3) and BUG-15 (3).
  - The **1 failed** is
    `tests/test_t14_docs.py::TestCaseStudyClaims::test_t14_the_zero_known_bugs_claim_holds`,
    which fails *because* those markers exist. It is the one red S37 permits on
    an intermediate commit and forbids on the merged head: the three bugs must
    be fixed or ruled accepted before merge.
  - The 6 skips and 4 deselections are the baseline's, unchanged.
- **1,027 tests are new in increment 7**, in eight modules over two helper
  modules. 664 were in the four inherited commits; 363 were added in this
  session. Baseline at `d6e6074`: 4,090 passed, 6 skipped, 4 deselected.
- **Browser (`tests_browser/`): 74 passed.** Untouched, floor unchanged.
- **`tests_dynamodb/`**: untouched and not run (it needs DynamoDB Local); its
  wiring guard in `tests/` passes.
- `ruff check .` clean. `mypy` clean (38 source files). The `package` job's
  own step, `mypy --strict hosting/build_package.py hosting/verify_package.py`,
  is clean, and is now also run inside the suite with planted errors.
- **The verifier on the real archive.** `dist/draftsmith-lambda.zip` as the
  coder built it (22,278,617 bytes) is still in the working copy (git-ignored).
  Under CPython 3.12.3 on x86_64 Linux, `python hosting/verify_package.py
  dist/draftsmith-lambda.zip` prints `verify_package: V1-V7 hold` and exits 0;
  under 3.13 it reports V7 as failed for the platform and exits 1, as R72 says
  it must. Not part of `tests/`: the build needs PyPI. A scratch check of the
  same archive: its 22 `*.dist-info` distributions are exactly the lock's 22,
  at the pinned versions, and every unconditional `Requires-Dist` of each is
  in the lock (the one that is not, `exceptiongroup`, is marked
  `python_version < "3.11"`).
- **Mutation check: 178 single-change mutants and 4 cosmetic controls.** The
  first 108 were all killed, which was too clean to trust; a second batch
  aimed at what the tests did not obviously touch left 13 of 24 alive, and two
  more survivors were found by reasoning before a third batch of 46. All 15
  exposed real gaps and are closed. At the head all 178 are killed and the 4
  controls survive.
- `git diff d6e6074 -- draftsmith hosting .github pyproject.toml docs/specs
  docs/prs README.md infra/demo/*.tf infra/bootstrap` is empty. Outside
  `tests/` and `infra/demo/tests/` the only file edited is the number in
  `docs/CASE-STUDY.md` (4,100 → 5,127), in each commit that changed it (S43).

Every commit on the branch since `d6e6074` was run in full in a scratch clone
(Python 3.13): `002302a` is green; each of the other thirteen fails the
zero-known-bugs test and nothing else; `ruff check .` is clean at each of the
ten test commits of this session. Two slips in commit messages, stated rather than left to be found: the
message of `4020aee` says the count went to 5,037, where the file it committed
says 5,034, which is what the repository collected (the next commit's message
says so); and the message of `338fa12` counts 4 unmodelled constructs where
the file has 5. Neither affects a file.

## The inherited work: what was kept and what was corrected

The four commits `002302a`, `46931ea`, `99e6e2c` and `452cac1` (664 tests) and
an uncommitted edit were inherited. Every file they added was read in full,
the suite was run at each, and each helper was measured with coverage and then
attacked with mutants. The design is sound and almost all of it is kept: the
verifier is driven on synthetic archives, each failing case required to name
its rule; the policies are rendered by R81's rule independently of `iam.tf`
and the two renderings compared in all four stages; expressions are evaluated
rather than matched as text; the CI jobs' steps are executed against stubs
rather than read. BUG-13 and BUG-14 were reproduced and stand.

What was wrong is the same thing in several places — a check that could not
fail, or could fail only for a reason other than the one it names:

| # | Inherited | What was wrong | Correction |
| --- | --- | --- | --- |
| 1 | `infra/demo/tests/demo.tftest.hcl` (`99e6e2c`) | Three assertions compare a behaviour's `cache_policy_id` / `origin_request_policy_id` with ids supplied by `override_data`. The mock ignores an override of a non-computed attribute; in provider 6.75.0 those two `id`s are `Optional`, not `Computed`. The assertions would have failed in CI. The offline evaluation could not see it: it applied every override whatever the schema says. | `606534b`: overrides removed; run `managed_policy_lookups_r78` asserts each lookup's name and pins the premise (the ids are null) with a message saying what to restore if it stops holding; the response-headers id, which *is* computed, is asserted on both behaviours. The offline model applies an override only to a computed attribute, and refuses one on a configured or non-computed attribute (4 samples). S44. |
| 2 | `tests/test_infra_package_ci_wiring.py` (`452cac1`) | The guards run each step with `bash -e` and an empty environment and refuse a list of variable names. Probed at `452cac1`, each of these passed: `env: {BASH_ENV: …}` on the job; `shell: bash {0}` on the mypy step with its two lines swapped; `defaults.run.shell` at job level; `pull_request:` followed by `paths-ignore: [infra/**]` (the trigger regex matched the first line whatever followed). A write to `GITHUB_PATH` was caught only because the harness leaves that variable unset. | `011ee2c`: the guards refuse what `run_job` does not model — a guarded job may hold `runs-on` and `steps`, a step `name`/`uses`/`with`/`run`, the workflow `name`/`on`/`jobs`; the trigger must be present and unfiltered. 21 new broken samples, each checked to be rejected for its own reason. |
| 3 | same | `run_job` symlinked the repository's `infra/` into the scratch workspace: a workflow sample that wrote under `infra/` would have written into the repository. | `011ee2c`: copies. |
| 4 | same | The mypy step's command line was pinned; the command was never run. An `ignore_errors` override in `pyproject.toml` or a `# mypy: ignore-errors` comment leaves the line unchanged and silent. | `011ee2c`: the step's exact command is run on the two scripts as committed (passes), with a type error planted in each (fails, naming the file), and a control shows three configuration changes that silence it. |
| 5 | `tests/test_r74_r80_demo_root.py`, `tests/test_r81_r92_bootstrap_root.py` | About thirty absences asserted inline (`"range_key" not in …`, `children("cors") == []`, no fallback function, no alternative name …), none with a control. | `a281984`: `tests/test_r74_r92_absences.py` — one table row per absence the spec states, used twice: nothing found in the real root, exactly that row named in a copy with the thing added. 58 rows. |
| 6 | same | Nothing looked at `managed_policy_arns` or `inline_policy` on either role: `AdministratorAccess` on the execution role passed every test (verified at `452cac1`). Nothing checked which role each inline policy is attached to: `role = aws_iam_role.execution.id` on the deploy policy passed (verified at `452cac1`). | `a281984` (4 rows), `db1bc38` (`role_problems`, 4 broken copies). |
| 7 | `tests/hcl_eval.py` (`002302a`) | The reader sees `*.tf` files and static nested blocks. A `*.tf.json` file, an `override.tf`, an automatic variables file or a `dynamic "cors"` block is loaded by Terraform and was invisible to the "closed inventory" and to every `children(…)` check. | `a281984`: each is refused, with samples (three `dynamic` samples are first shown to pass the static check). |
| 8 | same | `python-hcl2` parses `for_each` on the left of `=` as a keyword; the reader raised on it, so "no `for_each`" could only ever fail as a parse refusal. | `a281984`: read as an attribute name; tested. |
| 9 | `tests/hcl_eval.py`, `tests/policy_rules.py` | Both renderers read the `${name}` inside an escaped `$${name}` as a placeholder and rendered `$value` where Terraform renders the literal. No template uses the escape, so nothing was mis-read. | `338fa12`: both refuse it; a test pins that no template holds one. |
| 10 | same | Coverage over the increment-7 modules: 75 lines of `hcl_eval.py` and 16 of `policy_rules.py` never ran, nearly all of them the lines that refuse or report. | `338fa12`: 54 refusal cases (31 evaluation errors, 18 unknown values, 5 unmodelled constructs), `can`/`try` may not swallow the last two kinds, validations that error or read an unknown, roots that say something twice, `templatefile`'s seven refusals; 16 more deploy-policy violations and the remaining trust/execution branches. Now 96 % and 99 %. |
| 11 | `tests/test_r81_r84_policies.py` | A violating document was "rejected" if any problem was reported. | `338fa12`: the ten violations AC29, AC34 and the brief name must be rejected for the reason the criterion is about. All were; now it is asserted. |
| 12 | `tests/test_r70_r73_package.py` (`46931ea`) | V7's isolation: `-S` was tested (pytest not importable), `-I` was not (a module in the current directory or on `PYTHONPATH`), nor that the report carries what `judge_v7` judges. `build()` and `main()` of the builder were never called. The lock's two absence scans had no control. | `4020aee`, `43ddb6b`: four tests on the real subprocess's report; `build()` with a stand-in for pip; the scans as functions with samples. |
| 13 | `pyproject.toml` range, used by `tests/hcl_eval.py` | The `dev` extra declares `python-hcl2 >= 4, < 9`; the reader works only from 8.1.2. Failures elsewhere in the range are loud. | `9d142fe`: a test that says so in one sentence. The fix is the coder's (below). |
| 14 | The uncommitted edit to `test_r81_r92_bootstrap_root.py` | A check that default tags reach every resource. It ran green and its count was consistent (4,768 collected). It refused *any* `tags` on any resource, where R91 and AC36 only need `project` to keep its value; it did not follow a resource's `provider =`; its two controls were for things it already named. | `db1bc38`: rewritten as `tag_problems()`, evaluated under a prefix no file contains, with eleven broken copies and controls that an added tag and a second default tag pass. |

One inherited assertion is stricter than the spec and was left as it is:
`test_ac36_every_provider_of_both_roots_tags_project_with_its_prefix` requires
the default tags to *equal* `{project = <prefix>}`, where AC36 says they
*contain* it. It passes today; a second default tag, which the spec allows,
would fail it.

## Terraform: what was checked and what only CI can confirm

**Never executed here:** `terraform fmt -check -recursive infra`; `init
-backend=false -lockfile=readonly` in both roots (so: that the committed lock
hashes are the registry's); `validate` in both roots; the 16 runs.

**What was done instead.**

- Every assertion of every `apply` run is evaluated offline against the root
  with `tests/hcl_eval.py`, with the run's variables and the file's overrides;
  each negative run's `expect_failures` must equal the set of variables whose
  validations its values break; seven changes to the root must each fail a run.
- The provider schema was read at the locked version from the public source
  (`hashicorp/terraform-provider-aws` tag `v6.75.0`), and Terraform's mock from
  `hashicorp/terraform` tag `v1.12.2`
  (`internal/moduletest/mocking/values.go`, `internal/providers/mock.go`) and
  the SDK's `helper/schema/core_schema.go`. A scratch script compared every
  attribute and block name both roots configure with the schema source of its
  resource type (28 types): all exist. Requiredness and value types were not
  compared mechanically.
- `fmt` is approximated for the two test files only (indentation, `=`
  alignment, trailing space, final newline), with nine samples.

**Facts the test files rely on that only CI can confirm.** If one is wrong the
job fails; none can make it pass wrongly.

*Read from source at the pinned versions, not executed:*

1. The mock (and `override_resource` / `override_data`, which use the same
   function) populates an attribute only if the schema marks it computed, and
   silently ignores any other value.
2. `aws_lambda_function_url.function_url`, `aws_cloudfront_distribution.arn`,
   `.domain_name` and `.id`, and
   `data.aws_cloudfront_response_headers_policy.id` are computed, so the three
   overrides take effect.
3. `data.aws_cloudfront_cache_policy.id` and
   `data.aws_cloudfront_origin_request_policy.id` are `Optional` and not
   computed, so they are null in every mocked run. The run
   `managed_policy_lookups_r78` asserts exactly this. **If it fails in CI with
   "The mocked provider now gives these lookups an id", the reading was wrong
   or the provider changed: restore the per-behaviour assertions (the
   message says how).**
4. For an overridden resource the configured attributes keep their configured
   values; only computed ones come from the override or are generated.
5. The mock passes `ValidateResourceConfig` and `ValidateDataResourceConfig`
   through to the real provider, so provider-side validation of configured
   values applies in mocked runs (the role ARN, the certificate ARN, and
   `source_arn`, which is why the distribution's `arn` is overridden with a
   well-formed one rather than left to the mock's random string).
6. Shapes: `architectures` list(string); `environment`, `logging_config`,
   `on_demand_throughput`, `ttl`, `default_cache_behavior`,
   `viewer_certificate` nested lists of at most one; `ordered_cache_behavior`
   a list; `origin` a set; `aliases` and `allowed_methods` set(string);
   `environment.variables` map(string). The complete list is `RELIED_ON` in
   `tests/test_r80_terraform_tests.py`, which is derived from what the offline
   evaluation read and so cannot fall behind the files.

*Terraform behaviour taken from its documentation, checked nowhere:*

7. `expect_failures = [var.x]` with `command = plan` passes exactly when that
   variable's validation fails, and fails if a different one does.
8. A validation on `custom_domain` that reads `var.acm_certificate_arn` is
   reported against `var.custom_domain` (both pairing cases expect that).
9. Runs in a file share state and apply in order; a run's `variables` do not
   carry to the next.
10. `filebase64sha256("tests/fixtures/package.zip")` resolves against the
    directory `-chdir=infra/demo` selects.
11. Typing in conditions: `keys(map) == tolist([...])`,
    `tolist(list) == tolist([...])`, `set == toset([...])`, `one()` over a
    one-element list and over the `origin` set,
    `try(length(aliases), 0) == 0` for an empty or null set, and
    `x == null` for a null string.
12. A distribution whose behaviours have a null `cache_policy_id` and no
    `forwarded_values` passes the provider's schema validation (the mock plans
    it; the provider's own plan logic does not run).
13. The summary line reads `Success! N passed, 0 failed.` and the exit status
    is non-zero when a run fails — what the job's `sed` and `pipefail` rely
    on.
14. `terraform fmt` accepts the files' layout, including the long
    single-line conditions.
15. The lock files' hashes are accepted by `init -lockfile=readonly` on
    `linux_amd64`. Offline only their form is checked: header, one provider,
    `6.x` within `~> 6.0`, sorted distinct `h1:`/`zh:` hashes, at least two
    `h1:` (two platforms), the two files identical.

## Coverage table

| AC | What is asserted, and the control that shows the check can fail | Tests | Result |
| --- | --- | --- | --- |
| **AC27** (R72), synthetic archives | A compliant archive passes V1–V6, and so does the working tree itself packaged. 58 violating archives, each compliant but for one change, each required to report **exactly** its rule set and nothing else: the cases the criterion names (either adapter present → V3 and V2; font missing, font altered by one byte, extra file under `draftsmith/` → V2; `.env`, `tests/` → V4; extension for another platform → V6) and 50 more; the oversize case fails V5 through the limit parameters, with the boundary passing. Each R72 data file (page, script, stylesheet, both fonts, both licences, four prompts, pricing snapshot) dropped in turn is named by V2. | `test_r70_r73_package.py::TestCompliantArchive`, `TestEachRuleFailsForItsReasonAC27`, `TestPureRules` | PASS |
| AC27, the amended V4 | `botocore/cacert.pem` holding only certificate blocks and comments passes (also with CRLF, one block). The same path fails with a `PRIVATE KEY` block, an RSA key, another `BEGIN` kind, text outside a block, the words in a comment, empty, comments only, unclosed, non-ASCII, a nested `BEGIN`, a marker with a suffix. A certificate-only bundle at `cacert.pem`, `certifi/cacert.pem`, `x/botocore/cacert.pem`, `./botocore/cacert.pem` fails; `boto3/docs/x.py` passes where root `docs/x.md` fails; `.env`, `.env.local`, `.envrc`, `.git/`, `.gitignore` fail at any depth. 16 legitimate members pass (nested `tests/`, abi3, bundled libraries, another package's `adapters/bedrock.py`, directory entries). | same; `TestLegitimateClosureContentPasses` | PASS |
| AC27, V7 | Against a stub archive whose handler behaves: passes. Fails when the bedrock adapter imports, a font differs, a dependency is missing, a member name is unsafe; reports itself failed off-platform. The real subprocess's import path is the archive plus the standard library (no `''`, no cwd, no `PYTHONPATH`, no site-packages); all four modules are reported from the archive; a module only in the cwd and on `PYTHONPATH` cannot be imported (premise checked); the caller's `AWS_*` / `DRAFTSMITH_*` do not reach archive code. `judge_v7`: a good report passes, 15 broken ones fail. `main`: 2 / 1 / 0, and `verify` runs all seven. | `TestV7`, `TestV7Isolation`, `TestJudgeV7`, `TestMain` | PASS |
| AC27, V7 on the real archive | — | CI `package` job | **CI only.** Run by hand here under 3.12: V1–V7 hold (summary). |
| AC27, the lock (R70) | Every logical line is `name==version` with at least one distinct `--hash=sha256:`, names sorted and unique; at least the five direct dependencies, each within its specifier; the closure taken literally (`uvicorn`, `click`, `h11`); no `anthropic`, development tool or `certifi`; no VCS, URL, path or index option; the header records the command. The reader rejects seven bad entries; the name check and the text scan each fire on samples (and ignore comments). | `TestLockR70` | PASS |
| AC27, the builder (R71) | The one pip command (`--require-hashes --no-deps --only-binary=:all:`, platform, implementation, 3.12, the committed lock). `build()` with pip replaced: runs exactly that command, writes an archive with the entry module that passes the verifier's static rules, raises and writes nothing on a failed install or a shadowing dependency; the script's exit status follows. Entries omit adapters and bytecode; builder and verifier agree on the working tree; the archive is deterministic. | `TestBuilderR71`, `TestBuildR71` | PASS |
| AC27, "the `package` job builds, verifies, is blocking, runs the two-file strict mypy step" (R73) | The job's steps are executed against stub programs: mypy on both scripts, then build, then verify on the path the builder writes, in that order; the job fails when any of them fails; Python 3.12 on x86_64 Linux; not conditional, not `continue-on-error`. 21 broken samples of the job fail the guard (commented-out, swallowed, `set +e`, another file, one script, not strict, 3.11, arm, non-blocking, removed, and seven that arrive through configuration). The step's real command passes as committed and fails on a planted error in either script. | `test_infra_package_ci_wiring.py::TestPackageJobR73`, `TestTheTypeCheckStepCanFailR73`, `TestTheHarness` | PASS |
| AC27, "fails if … the one exemption can carry a key" | Above. BUG-13, BUG-14 and BUG-15's cases (2, 3 and 3) and their controls, plain tests since `8c8b1c5`; BUG-15's now requires V0 as well as V2. | `TestVerifierHoles` | PASS (first pass: 8 strict xfail) |
| AC27 (2026-12-20), V0 | Each of the nine malformed spellings (`./draftsmith/x.py`, `draftsmith/./x.py`, `draftsmith//x.py`, `draftsmith/../x.py`, `/abs.py`, `pkg\x.py`, `C:x.py`, `pkg/x/./`, `pkg/x//`) reported with its exact V0 line, while the same content under its canonical spelling passes every static rule. A stored NUL (which `zipfile` hides in `filename`) is reported, and counted as a repeat of the name it reads as (A-n13). Two files, a file and a directory, two directories, a symbolic link and a second `draftsmith/__init__.py` each give exactly one V0 line; the canonical counterparts, and members without a Unix mode, pass. A name and a mode or size that disagree about being a directory are refused (A-n13). V0 and V4 reported together. V7 extracts nothing V0 refused. | `TestV0WellFormedNames` | PASS |
| AC27 (2026-12-20), BUG-15 on the real archive | The working tree packaged, passing, with the two dotted members appended: exactly four lines, V0 and V2 for each. The real archive: by hand (summary). | `test_ac27_bug15_the_package_with_the_two_dotted_members_appended_is_rejected` | PASS; real archive by hand |
| AC27 (2026-12-20), V2–V4, V6, V7 | V2 selects by first component (a vendored `vendored/draftsmith/x.py` passes). Empty directory entries `tests/`, `.git/`, `Tests/`, `pkg/.ENV/` fail V4; `boto3/docs/`, `anyio/tests/` pass. `pkg/KEY.PEM`, `pkg/.ENV`, `prod.TFVARS`, `Docs/x.md` and seven more fail V4; `botocore/CACERT.PEM` and `Botocore/cacert.pem`, holding the bundle that passes at the exempt path, are ordinary PEM files. V3 names a `bedrock/` package, an `anthropic/` entry alone, a `bedrock/` entry, a nested module; the adapter's bytecode under `adapters/__pycache__/` is named and seven names of the same shape are not (A-n14). V6 on ten name/header pairs, AC27's five among them. A V7 report missing any of its six keys is a violation naming it. | `TestRulesAsAmendedOn20261220`, `TestLegitimateClosureContentPasses` | PASS |
| **AC28** (R80 (a), (b)), "format, validate and every run pass, the passed-run count equals the number of run blocks, each negative run fails for the stated variable" | — | CI `infra` job | **NOT RUN. CI only.** |
| AC28, the test files, offline | Two files, 16 runs, each mocking the provider and configuring no real one. Every assertion of the eight `apply` runs holds against the root; each of the seven negative runs breaks exactly the variable it expects (concurrency 0 and 11, read and write throughput 101, domain without certificate, certificate without domain, certificate outside us-east-1) and the control breaks none; the runs read every attribute R80 (a) lists except the two S44 concerns; overrides touch only computed, unconfigured attributes; the job's `awk` count equals the parsed runs (and a sample shows an indented run is missed by `awk`); every run asserts or expects something. Seven changes to the root each fail a run. | `test_r80_terraform_tests.py` | PASS (offline model) |
| AC28, "each behaviour's cache policy" in the runs | Not assertable under a mocked provider; R80 (a) amended accordingly (S44, option (a)). Pinned as tests: with the default behaviour pointed at the caching policy every mocked run still holds; in the world where the ids are supplied the premise run fails. | `TestWhatTheMockCannotShowS44` | PASS (as ruled) |
| AC28 (2026-12-20), R80 (c): the policy wiring | `behaviour_policy_problems` reads which lookup each behaviour's three policies name and what each lookup asks for; it passes the root and fails on six rewired copies — **the default behaviour pointed at the caching policy**, the static one at the non-caching one, each lookup asking for the wrong name, a literal id, the lookup's `arn`. | `TestBehaviourPoliciesR80c` | PASS |
| AC28 (2026-12-20), R80 (e) | One row per item of R80 (e) as written, each run on its sample through the judgement that enforces it (19 rows), and a control that the same judgements pass the repository. | `TestEachR80eProhibitionFailsOnASample` | PASS |
| AC28, the `infra` job (R80 (b)) | Steps executed against a stub `terraform`: `fmt -check -recursive infra`; `init -backend=false -lockfile=readonly` and `validate` in both roots; `test` in `infra/demo` with no extra argument; fails when any call fails, when zero or one fewer runs pass, when `test` exits non-zero, with no test file, no run block, indented runs, or any of four AWS credential variables set; one exact Terraform version within the roots' constraint. 26 broken samples fail the guard; eight workflow-wide ones must fail both guards. | `TestInfraJobR80` | PASS |
| AC28, "the resource inventory is exactly R74's, an added resource of any type fails" | Exactly the seven resources and four managed-policy lookups by name; eight added blocks (IAM role, origin access control, record, certificate, bucket, policy document, module, import) fail; so do a `*.tf.json`, an override file, automatic variables files and an unexpected directory (seven file samples per root); no `count`/`for_each` on the seven. | `test_r74_r80_demo_root.py::TestLayoutR74`; `test_r74_r92_absences.py` | PASS |
| AC28, "`authorization_type = "NONE"` or a `"*"` principal is rejected by the same scan" | The scan passes the real root's text and rejects five samples appended to it (both spellings of each, and one inside a comment). | `TestOnlyThroughCloudFrontR77` | PASS |
| AC28, "fails if the Function URL could be public, the default behaviour could cache, or a ceiling could be unset or raised past its bound" | `AWS_IAM`, buffered, no CORS (also not as a `dynamic` block); the two permissions, each for `cloudfront.amazonaws.com` with `source_arn` this distribution; the origin uses the input id and none is declared. Default behaviour: `Managed-CachingDisabled` by reference, the two other policies, seven methods, redirect, compress, no legacy cache settings or function association; `/static/*` GET and HEAD with `Managed-CachingOptimized`. Concurrency evaluated for four combinations, never null; memory 512 and timeout 10 as literals; 40 validation cases (every bound from both sides, non-integers, all six retention values and six others); ceilings non-nullable with defaults; the kill switch disables the distribution; **no resource ignores changes** but the distribution's `web_acl_id`. Table: name, key, type, on-demand, maxima from the variables, TTL on `expires_at` enabled, PITR and deletion protection off, no range key, index or stream; key and TTL names equal `web/dynamo.py`'s. One environment key, equal to `hosted.TABLE_ENV`. Outputs: each is the value its name says. | `test_r74_r80_demo_root.py`; `test_r74_r92_absences.py` | PASS |
| **AC29** (R82), trust policy | Rendered by R81's rule: one statement, federated to the OIDC provider, `sts:AssumeRoleWithWebIdentity`, `StringEquals` only, on exactly `aud`, `sub`, `ref`, with the pinned values; the subjects render as a JSON array. 10 violating documents rejected, among them the criterion's `StringLike` subject with a wildcard — shown separately as `StringLike` and as a wildcard subject — and a nested `ForAnyValue:StringLike`. Subjects' validation: no default, no `*`, no `?`, must begin `repo:`. Session one hour. The trust names the created provider or the looked-up one. | `test_r81_r84_policies.py::TestTrustPolicyR82`, `TestRejectedForTheNamedReason`, `TestIamTfAgreesWithTheRuleR81` | PASS |
| AC29 (R83), deploy policy | In all four stages (pinned or not × hostname or not): no problem by the judgement; the action set **equals** R83's list for the stage (64 / 63, plus two with a hostname — stronger than the ceiling, and labelled so); none forbidden, none a wildcard; only the eight unscoped reads name `*`; under the inline size limit. 46 violating documents rejected, the criterion's four (`iam:CreateRole`, `dynamodb:Scan`, `bedrock:InvokeModel`, `*` on the Lambda statement) for the reason the criterion is about. | `TestDeployPolicyR83`, `TestDeployJudgementRejectsViolationsAC29`, `TestRejectedForTheNamedReason`, `TestForbiddenReason` | PASS |
| AC29 (R84), execution policy | Exactly the five actions on the table and the log group, in every stage; 11 violating documents rejected; trusted by `lambda.amazonaws.com` only (5 violations); no managed policy and no second inline policy on either role; each inline policy attached to its own role, roles named for the prefix. | `TestExecutionRoleR84`; `test_r81_r92_bootstrap_root.py::TestRolesR81`; absences | PASS |
| AC29, "the bootstrap root's inventory is exactly R81's and its budget carries the three notifications" | The 18 resources and 5 data sources exactly; seven added blocks and seven file samples fail; variables and which have no default; outputs, each the value its name says; three notifications at (50, ACTUAL), (100, ACTUAL), (100, FORECASTED) to the input address. | `test_r81_r92_bootstrap_root.py::TestInventoryR81`, `TestBudgetR85` | PASS |
| **AC34** (R90), offline | Each conditional block's `count` evaluated in the four stages: with `custom_domain` empty no certificate, validation or record is declared. The zone lookup is by name, `private_zone = false`, with a postcondition evaluated on three zones; **no fallback function** in the bootstrap outside five uses read and listed (8 samples, each caught). Every record carries the literal `allow_overwrite = false` (4 samples that could overwrite are caught). The certificate names exactly `custom_domain`, DNS-validated, on the us-east-1 provider, no alternative name; issuance waits on this record. 12 `custom_domain` validation cases (the zone apex, outside the zone, a look-alike suffix, no zone, wildcard, upper case, trailing dot). | `TestStagesR90R92`, `TestCertificateAndDnsR90`, `test_ac34_each_bootstrap_validation_accepts_and_rejects`; `TestNoFallbackR90` | PASS |
| AC34 (R92), the two renderings | Both valid JSON within R83. Unpinned: `CreateDistribution` only under `aws:RequestTag/project`, every other distribution action only under `aws:ResourceTag/project`. Pinned: no `CreateDistribution`, one distribution ARN and never a wildcard, the tag condition kept. Neither holds a `route53:` action, an `acm:` action beyond the two reads, or an origin-access-control write. Rejected, each for its own reason: an untagged `UpdateDistribution` on `*`, a pinned rendering that still allows create, an added `route53:ChangeResourceRecordSets`; and the tag condition by `StringLike`, negated, `IfExists`, for another project, with a second operator. | `TestPinningR92`, `TestRejectedForTheNamedReason` | PASS |
| AC34, "rendering follows R81's rule … and `iam.tf` is read to show it drops the same Sids" | `iam.tf`'s own `templatefile`, dropped-Sid list and `merge` are evaluated in the four stages and give exactly the document the rule gives, and the same dropped list; a control shows a different drop rule would differ. Placeholders are bare identifiers, each inside a JSON string but the one array; no directive, no escape; every statement has a Sid. | `TestIamTfAgreesWithTheRuleR81`, `TestTemplatesR81`, `TestRenderingRefusesWhatR81DoesNotDescribe` | PASS |
| AC34, "the second application's tag check is present with and without a custom hostname" | Both postconditions evaluated in the pinned and pinned-hostname stages: a distribution without the tag, with another value, or with `Project` is refused in both; with a hostname it must list it. The lookup is by the given id; its `count` is 1 exactly when pinned. `ignore_changes` on the deploy policy (which would leave the unpinned document in place) is refused. | `TestDistributionLookupR92`; `TestNothingIsLeftAsItWas` | PASS |
| **AC36** (R85, R91), offline | Every provider of both roots tags `project` from `name_prefix` (two prefixes); the two defaults are equal and share one validation. The tag reaches every resource: each resource's provider is one the root configures, none replaces the tag or sets `tags_all`, none of the nine R91 names is missing (11 broken copies; an added tag passes). The budget: monthly cost, named for the prefix, `TagKeyValue` = `user:project$<prefix>` for two prefixes, three notifications. Amount and address have no default and are non-nullable; the amount follows the variable. The scan for a committed amount or address passes the tracked files and fails on six samples (variables files, a workflow `TF_VAR_`, a local) and on four literal amounts in the budget. No credential, account id or address under `infra/`, `hosting/`, `.github/` (7 samples). Activation of the tag only at the second application. | `TestDefaultTagsR91`, `TestTagsReachEveryResourceR91`, `TestBudgetR85`, `TestNoCommittedBudgetValuesAC36`, `TestNothingCommittedIsACredentialOrAnIdentity` | PASS |
| AC36 (2026-12-20), "exactly `{project = …}`" | The ratified reading: a provider with a second default tag is a break of `tag_problems` (it was a passing control in the first pass) and of the inherited exact-equality test. The `docs/HOSTED.md` sentence moved to AC33 (increment 8). | `TestTagsReachEveryResourceR91`, `TestDefaultTagsR91` | PASS |

## Untestable in this increment, and why

- **AC28, the `infra` job's result.** No Terraform here. First run in CI.
- **AC27, V7 on the real archive, in CI.** The build needs PyPI. Run by hand
  here on the coder's archive (summary).
- **R80 (a), each behaviour's cache policy, in the runs.** Not expressible
  under a mocked provider; ruled out of R80 (a) on 2026-12-20 (S44) and
  asserted under R80 (c).
- (First pass: AC36's `docs/HOSTED.md` sentence. Moved to AC33 on 2026-12-20.)
- **R70, "the resolved closure … the exact command that regenerates it".** The
  command was not re-run (`uv`, and the index as of the recorded date). The
  built archive's metadata is consistent with a complete closure (summary).

## Bugs found

### BUG-15 — V2 neither compares nor reports a package file spelled `./draftsmith/…` — FIXED

**Fixed in `68f6f4a`** (V0, the S45 rule, ruled 2026-12-20; V2 selects by
first component). The three cases below are plain tests since `8c8b1c5` and
now require V0 as well as V2. Re-checked on the real archive with the two
members appended: V0 ×2, V2 ×2, V7 refuses to extract, exit 1.

- **Requirement:** R72 V2 ("every file under the working tree's `draftsmith/`
  … is present and byte-identical, and the archive's `draftsmith/` contains no
  other file"); AC27 ("fails if package data can be dropped from the archive
  unnoticed" — here, replaced unnoticed).
- **Severity:** medium. The verifier is the control that is independent of the
  builder; its central rule can be bypassed by a member's spelling. The
  builder never writes such a name, so it takes a defect in the builder or a
  change to the archive between the job's build and verify steps.
- **Reproduction (minimal):** take any archive that passes; add a member named
  `./draftsmith/__init__.py` with other bytes.
  `static_violations(archive, source)` returns `[]`.
- **Reproduction (the real archive, scratch copy):** append
  `./draftsmith/__init__.py` (the working tree's file plus one line) and
  `./draftsmith/extra_module.py` to `dist/draftsmith-lambda.zip`. Under
  CPython 3.12: `verify_package: V1-V7 hold`, exit 0. Extracted with
  `zipfile.extractall` and with Info-ZIP `unzip`, `draftsmith/__init__.py`
  ends with the added line and `draftsmith/extra_module.py` exists.
- **Expected:** `V2: differs from the working tree` and
  `V2: not in the working tree`.
- **Actual:** no violation. `check_v2` selects with
  `name.startswith("draftsmith/")`; the dotted member is in neither the
  compared set nor the extra set. V7's `safe_to_extract` does not refuse the
  name, and its own `extractall` writes the replacement over the compared
  file.
- **Not affected:** V1, V3, V4 and V6 read path components
  (`PurePosixPath`), so `./draftsmith/adapters/bedrock.py`, `./tests/x.py`,
  `./pkg/.env` are still reported (tested).
- **Marked by:**
  `tests/test_r70_r73_package.py::TestVerifierHoles::test_bug15_v2_sees_a_package_file_spelled_with_a_leading_dot_slash`
  (3 cases; strict xfail until `8c8b1c5`), with the control
  `test_bug15_control_the_plain_spelling_is_seen_and_the_dotted_one_lands_in_the_package`.
- **Suggested shape of a fix** (the coder's to decide): refuse, before any
  rule, a member whose name is not its own canonical relative form, and a
  name that occurs twice (S45).

### BUG-13 — V3 does not name an adapter that is a package — FIXED (found by the earlier session)

**Fixed in `5bf9256`** (V3 reads the third component, file or directory
entry; ruled 2026-12-20). Plain tests since `8c8b1c5`.

- **Requirement:** R72 V3 ("neither omitted adapter module is present").
- **Severity:** low. The archive is still rejected, by V2 (`not in the
  working tree`) and, on the function's platform, by V7 (the import
  succeeds). What fails is the rule that is the provider lock's artifact
  layer: it does not name what it exists to name.
- **Reproduction:**
  `check_v3(["draftsmith/adapters/bedrock/__init__.py"])` returns `[]`. An
  archive with that member reports only
  `V2: not in the working tree: draftsmith/adapters/bedrock/__init__.py`.
- **Expected:** a `V3:` line. **Actual:** none — V3 compares the file's stem
  (`__init__`) with `bedrock`.
- **Marked by:** `TestVerifierHoles::test_bug13_v3_names_an_adapter_package`
  (2 cases; strict xfail until `8c8b1c5`), with a control.

### BUG-14 — V6 does not check the tag of an extension module whose name begins `lib` — FIXED (found by the earlier session)

**Fixed in `d395ffd`** (a tagged `.so` is an extension module whatever its
name; ruled 2026-12-20). Plain tests since `8c8b1c5`.

- **Requirement:** R72 V6 ("every compiled extension module is built for
  CPython 3.12 (or the stable ABI) on x86_64 Linux").
- **Severity:** low. Nothing in the locked closure has such a name.
- **Reproduction:** an otherwise compliant archive plus
  `pkg/libfast.cpython-311-x86_64-linux-gnu.so` (an x86_64 ELF header) passes
  V1–V6. The same file named `pkg/fast.cpython-311-…so` reports
  `V6: extension module tagged cpython-311-x86_64-linux-gnu`.
- **Expected:** V6. **Actual:** none — `is_bundled_library` exempts any name
  beginning `lib` from the tag check (the ELF check still applies).
- **Marked by:**
  `TestVerifierHoles::test_bug14_v6_checks_the_tag_of_a_lib_named_extension`
  (3 cases; strict xfail until `8c8b1c5`), with a control.

## Mutation check

Single-change mutants applied one at a time to a scratch clone outside the
repository (`/tmp`), each run against the eight increment-7 modules, stopping
at the first failure. "First test to fail" is by file order, so it is
sometimes a neighbouring test rather than the most pointed one; where that
could mislead (M70) the pointed test is named. Final run at `9d142fe`.

How it went, because the order matters:

1. **108 mutants (M01–M108): all killed.** Every example in the brief is
   among them. A clean sweep by mutants the test author chose is weak
   evidence.
2. **24 more (M109–M132), aimed at code the tests did not obviously reach:
   13 survived** (M109–M121). `build()` and `main()` were never called; the
   outputs' values were unchecked; the retention set was tried with three
   values; the certificate validation's arguments were unread; the trust
   policy was evaluated for a created provider only; directory entries and
   another package's `adapters/` had no test. Closed in `43ddb6b`.
3. **Two more by reasoning** (M133, M135): `ignore_changes` on the function or
   on the deploy policy. Confirmed alive at `43ddb6b`, closed in `c77a079`.
4. **46 more (M133–M178, the two above among them, run after that fix): all
   killed.**

No real mutant survives at the head. Not attempted: mutants of behaviour the
spec leaves open (a `.libs` member without a `lib` prefix; `source_code_hash`;
record TTLs; `evaluate_target_health`; variable `type`s).

| # | Req | Mutant (one change) | File | Result | First test to fail |
| --- | --- | --- | --- | --- | --- |
| M01 | R70 | the lock gains an `anthropic` requirement (pinned, hashed, in sorted position) | `hosting/requirements.lock` | killed | `test_r70_no_anthropic_and_no_development_tool` |
| M02 | R70 | one requirement loses its hashes | `hosting/requirements.lock` | killed | `test_r70_every_line_is_pinned_and_hashed` |
| M03 | R70 | one requirement becomes a range instead of a pin | `hosting/requirements.lock` | killed | `test_r70_every_line_is_pinned_and_hashed` |
| M04 | R70 | a direct dependency (mangum) is dropped from the lock | `hosting/requirements.lock` | killed | `test_ac27_at_least_the_direct_dependencies_each_within_its_specifier` |
| M05 | R70 | a URL requirement is added to the lock | `hosting/requirements.lock` | killed | `test_r70_every_line_is_pinned_and_hashed` |
| M06 | R71 | pip runs without --require-hashes | `hosting/build_package.py` | killed | `test_r71_the_pip_command` |
| M07 | R71 | pip may build from source (--only-binary removed) | `hosting/build_package.py` | killed | `test_r71_the_pip_command` |
| M08 | R71 | the builder ships the bedrock adapter | `hosting/build_package.py` | killed | `test_r71_the_verifier_and_builder_omit_the_same_two_modules` |
| M09 | R71 | the builder ships bytecode | `hosting/build_package.py` | killed | `test_r71_package_entries_omit_adapters_and_bytecode` |
| M10 | R71 | the builder targets another Python (3.11) | `hosting/build_package.py` | killed | `test_r71_the_pip_command` |
| M11 | R72 V1 | V1 no longer requires lambda_handler.py at the root | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[no-entry-module]` |
| M12 | R72 V2 | V2 skips the byte comparison | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[font-altered-one-byte]` |
| M13 | R72 V2 | V2 no longer reports files that are not in the working tree | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[adapter-bedrock-present]` |
| M14 | R72 V2 | V2 no longer reports missing files | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[font-missing]` |
| M15 | R72 V3 | V3 no longer looks for a top-level anthropic | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[anthropic-sdk]` |
| M16 | R72 V3 | V3 matches only bedrock, not the anthropic adapter | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[adapter-anthropic-present]` |
| M17 | R72 V4 | V4's exemption is granted by file name alone (content unchecked) | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[cacert-private-key]` |
| M18 | R72 V4 | V4's exemption matches any path ending botocore/cacert.pem | `hosting/verify_package.py` | killed | `test_r72_the_exemption_is_by_exact_path` |
| M19 | R72 V4 | the CA-bundle rule stops refusing the text PRIVATE KEY | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[cacert-key-words-in-comment]` |
| M20 | R72 V4 | the CA-bundle rule accepts any BEGIN/END marker | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[cacert-nested-begin]` |
| M21 | R72 V4 | the CA-bundle rule accepts text outside a block | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[cacert-text-outside]` |
| M22 | R72 V4 | `docs` is no longer a forbidden root tree | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[docs-member]` |
| M23 | R72 V4 | root trees are matched at any depth (boto3/docs fails) | `hosting/verify_package.py` | killed | `test_ac27_a_compliant_archive_passes_v1_to_v6` |
| M24 | R72 V4 | `.env` is matched at the archive root only | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[env-nested]` |
| M25 | R72 V4 | `*.tfvars` is no longer refused | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[tfvars]` |
| M26 | R72 V5 | V5 no longer checks the unzipped size | `hosting/verify_package.py` | killed | `test_r72_v5_limits_are_inclusive_ceilings[100-1001-expected2]` |
| M27 | R72 V5 | V5's zip limit is off by a factor (500 MB) | `hosting/verify_package.py` | killed | `test_r72_v5_defaults_are_the_lambda_quotas` |
| M28 | R72 V6 | V6 accepts an extension for another machine (ELF header unchecked) | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[wrong-platform-extension]` |
| M29 | R72 V6 | V6 accepts a wrong-platform tag (cpython-311 allowed) | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[extension-cp311]` |
| M30 | R72 V6 | V6 no longer refuses .pyd/.dylib/.dll | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[extension-pyd]` |
| M31 | R72 V7 | V7's subprocess is not isolated (-I dropped) | `hosting/verify_package.py` | killed | `test_r72_v7s_import_path_is_the_archive_and_the_standard_library` |
| M32 | R72 V7 | V7's subprocess loads site-packages (-S dropped) | `hosting/verify_package.py` | killed | `test_r72_v7_passes_a_stub_archive_that_behaves` |
| M33 | R72 V7 | V7 inherits the caller's environment | `hosting/verify_package.py` | killed | `test_r72_v7_does_not_pass_the_callers_environment_on` |
| M34 | R72 V7 | V7 passes unchecked on any other platform (returns no violation) | `hosting/verify_package.py` | killed | `test_r72_v7_reports_itself_failed_off_platform` |
| M35 | R72 V7 | the judge no longer requires ModuleNotFoundError for the bedrock import | `hosting/verify_package.py` | killed | `test_r72_v7_fails_when_the_bedrock_adapter_imports` |
| M36 | R72 V7 | the judge accepts a font served with other bytes | `hosting/verify_package.py` | killed | `test_r72_v7_fails_when_a_font_differs` |
| M37 | R72 V7 | the subprocess no longer reports where modules were loaded from | `hosting/verify_package.py` | killed | `test_r72_v7_reports_where_each_of_the_four_modules_came_from` |
| M38 | R72 | the verifier exits 0 when rules are violated | `hosting/verify_package.py` | killed | `test_r72_violations_exit_1_naming_each_rule` |
| M39 | R72 | verify() no longer runs V7 | `hosting/verify_package.py` | killed | `test_r72_verify_runs_all_seven_rules` |
| M40 | R73 | the package job's mypy step is removed | `.github/workflows/ci.yml` | killed | `test_r73_the_package_job_types_builds_and_verifies_and_cannot_pass_a_failure` |
| M41 | R73 | the package job's verify step is removed | `.github/workflows/ci.yml` | killed | `test_r73_the_package_job_types_builds_and_verifies_and_cannot_pass_a_failure` |
| M42 | R73 | the package job is made non-blocking | `.github/workflows/ci.yml` | killed | `test_r73_the_package_job_types_builds_and_verifies_and_cannot_pass_a_failure` |
| M43 | R73 | the package job runs on Python 3.13 | `.github/workflows/ci.yml` | killed | `test_r73_the_package_job_types_builds_and_verifies_and_cannot_pass_a_failure` |
| M44 | R80b | the infra job's run-block count check is removed | `.github/workflows/ci.yml` | killed | `test_r80_the_infra_job_checks_both_roots_and_counts_its_runs` |
| M45 | R80b | the infra job compares with -le the wrong way (passes when fewer passed) | `.github/workflows/ci.yml` | killed | `test_r80_the_infra_job_checks_both_roots_and_counts_its_runs` |
| M46 | R80b | init no longer uses -lockfile=readonly | `.github/workflows/ci.yml` | killed | `test_r80_the_infra_job_checks_both_roots_and_counts_its_runs` |
| M47 | R80b | the infra job skips the bootstrap root | `.github/workflows/ci.yml` | killed | `test_r80_the_infra_job_checks_both_roots_and_counts_its_runs` |
| M48 | R80b | the infra job's credential refusal is removed | `.github/workflows/ci.yml` | killed | `test_r80_the_infra_job_checks_both_roots_and_counts_its_runs` |
| M49 | R80b | terraform test's exit status is swallowed (pipefail off) | `.github/workflows/ci.yml` | killed | `test_r80_the_infra_job_checks_both_roots_and_counts_its_runs` |
| M50 | R73/R80b | pull requests touching infra/ no longer run CI (paths-ignore) | `.github/workflows/ci.yml` | killed | `test_r73_the_package_job_types_builds_and_verifies_and_cannot_pass_a_failure` |
| M51 | R77 | the Function URL's authorization type is NONE | `infra/demo/main.tf` | killed | `test_r77_the_function_url_needs_iam_and_is_buffered_with_no_cors` |
| M52 | R77 | a permission's principal is "*" | `infra/demo/main.tf` | killed | `test_r77_each_permission_is_for_cloudfront_and_this_distribution[aws_lambda_permission.cloudfront_invoke_function-lambda:InvokeFunction]` |
| M53 | R77 | a permission loses its source_arn | `infra/demo/main.tf` | killed | `test_r77_each_permission_is_for_cloudfront_and_this_distribution[aws_lambda_permission.cloudfront_invoke_function-lambda:InvokeFunction]` |
| M54 | R79 | reserved concurrency is unbounded (unset when enabled) | `infra/demo/main.tf` | killed | `test_r79_concurrency_follows_the_kill_switch_and_is_never_unset[True-5-5]` |
| M55 | R79 | the kill switch no longer zeroes concurrency | `infra/demo/main.tf` | killed | `test_r79_concurrency_follows_the_kill_switch_and_is_never_unset[False-5-0]` |
| M56 | R79 | reserved_concurrency's upper bound is raised to 1000 | `infra/demo/variables.tf` | killed | `test_r79_each_validation_accepts_and_rejects_as_r74_says[reserved_concurrency=11]` |
| M57 | R79 | max_write_request_units loses its validation | `infra/demo/variables.tf` | killed | `test_r79_each_validation_accepts_and_rejects_as_r74_says[max_write_request_units=101]` |
| M58 | R76/R79 | the timeout becomes a variable-free 30 s | `infra/demo/main.tf` | killed | `test_r76_memory_and_timeout_are_literals` |
| M59 | R76 | the environment gains a second key | `infra/demo/main.tf` | killed | `test_r76_the_environment_has_exactly_one_key` |
| M60 | R78 | the default behaviour uses the caching policy | `infra/demo/main.tf` | killed | `test_r78_the_default_behaviour_never_caches` |
| M61 | R78 | /static/* also allows POST | `infra/demo/main.tf` | killed | `test_r78_exactly_one_ordered_behaviour_for_static_files` |
| M62 | R78/R79 | the distribution ignores the kill switch | `infra/demo/main.tf` | killed | `test_r78_price_class_ipv6_enabled_and_no_logging` |
| M63 | R75 | TTL is disabled | `infra/demo/main.tf` | killed | `test_r75_name_key_billing_maxima_ttl_and_no_backups` |
| M64 | R75 | point-in-time recovery is switched on | `infra/demo/main.tf` | killed | `test_r75_name_key_billing_maxima_ttl_and_no_backups` |
| M65 | R74 | an IAM role is declared in the demo root | `infra/demo/main.tf` | killed | `test_r74_the_inventory_is_exactly_the_seven_resources` |
| M66 | R74/R91 | the demo provider loses its default tags | `infra/demo/versions.tf` | killed | `test_r74_versions_backend_and_default_tags` |
| M67 | R76 | the function's log level is INFO | `infra/demo/main.tf` | killed | `test_r76_json_logs_at_warn_into_the_managed_group` |
| M68 | R78 | the viewer may use plain HTTP on the default behaviour | `infra/demo/main.tf` | killed | `test_r78_the_default_behaviour_never_caches` |
| M69 | R83 | a deploy-policy action is widened to lambda:* | `infra/bootstrap/policies/deploy-role.json.tftpl` | killed | `test_ac29_every_stage_is_within_r83_and_r92[first-application]` |
| M70 | R83 | the Lambda statement's resource is widened to every function | `infra/bootstrap/policies/deploy-role.json.tftpl` | killed | `test_ac29_every_stage_is_within_r83_and_r92[first-application]` (first in file order: `test_r81_a_value_needing_escapes_still_renders_json_by_the_rule`) |
| M71 | R83 | a Route 53 action is added to the deploy policy | `infra/bootstrap/policies/deploy-role.json.tftpl` | killed | `test_ac29_every_stage_is_within_r83_and_r92[first-application]` |
| M72 | R83 | iam:PassRole loses its PassedToService condition | `infra/bootstrap/policies/deploy-role.json.tftpl` | killed | `test_ac29_every_stage_is_within_r83_and_r92[first-application]` |
| M73 | R83 | dynamodb:GetItem is added to the deploy policy's table statement | `infra/bootstrap/policies/deploy-role.json.tftpl` | killed | `test_ac29_every_stage_is_within_r83_and_r92[first-application]` |
| M74 | R92 | the tag condition is dropped from the distribution statement | `infra/bootstrap/policies/deploy-role.json.tftpl` | killed | `test_ac29_every_stage_is_within_r83_and_r92[first-application]` |
| M75 | R92 | CreateDistribution is conditioned on a resource tag instead of the request tag | `infra/bootstrap/policies/deploy-role.json.tftpl` | killed | `test_ac29_every_stage_is_within_r83_and_r92[first-application]` |
| M76 | R92 | the pinned rendering keeps the create statement (iam.tf drops nothing when pinned) | `infra/bootstrap/iam.tf` | killed | `test_ac34_iam_tf_renders_the_deploy_policy_exactly_as_r81_says[pinned]` |
| M77 | R92 | after pinning the distribution resource is still a wildcard | `infra/bootstrap/iam.tf` | killed | `test_ac34_iam_tf_renders_the_deploy_policy_exactly_as_r81_says[pinned]` |
| M78 | R81 | the certificate read is kept without a hostname | `infra/bootstrap/iam.tf` | killed | `test_ac34_iam_tf_renders_the_deploy_policy_exactly_as_r81_says[first-application]` |
| M79 | R82 | the trust policy uses StringLike | `infra/bootstrap/policies/deploy-trust.json.tftpl` | killed | `test_ac29_the_trust_policy_uses_only_string_equals_on_aud_sub_and_ref` |
| M80 | R82 | the trust policy loses its ref condition | `infra/bootstrap/policies/deploy-trust.json.tftpl` | killed | `test_ac29_the_trust_policy_uses_only_string_equals_on_aud_sub_and_ref` |
| M81 | R82 | github_oidc_subjects' validation accepts a wildcard | `infra/bootstrap/variables.tf` | killed | `test_ac34_each_bootstrap_validation_accepts_and_rejects[github_oidc_subjects=['repo:owner/*']]` |
| M82 | R82 | the maximum session is twelve hours | `infra/bootstrap/iam.tf` | killed | `test_r82_maximum_session_duration_is_one_hour` |
| M83 | R84 | the execution role gains a sixth action (dynamodb:Scan) | `infra/bootstrap/policies/execution-role.json.tftpl` | killed | `test_ac29_the_execution_policy_is_exactly_r84s_five[first-application]` |
| M84 | R84 | the execution role may write to any log group | `infra/bootstrap/policies/execution-role.json.tftpl` | killed | `test_ac29_the_execution_policy_is_exactly_r84s_five[first-application]` |
| M85 | R84 | the execution role is also trusted by ec2 | `infra/bootstrap/iam.tf` | killed | `test_r84_trusted_by_lambda_only` |
| M86 | R81 | the deploy policy is attached to the execution role | `infra/bootstrap/iam.tf` | killed | `test_r81_each_role_is_named_for_the_prefix_and_carries_its_own_policy` |
| M87 | R84 | the execution role gains AdministratorAccess (managed_policy_arns) | `infra/bootstrap/iam.tf` | killed | `test_r74_r90_the_root_holds_none_of_what_the_spec_rules_out[bootstrap]` |
| M88 | R90 | a DNS record may overwrite (allow_overwrite = true) | `infra/bootstrap/edge.tf` | killed | `test_ac34_every_record_refuses_to_overwrite` |
| M89 | R90 | the certificate gains a wildcard alternative name | `infra/bootstrap/edge.tf` | killed | `test_r74_r90_the_root_holds_none_of_what_the_spec_rules_out[bootstrap]` |
| M90 | R90 | the zone lookup accepts a private zone | `infra/bootstrap/edge.tf` | killed | `test_ac34_the_zone_lookup_is_public_by_name_and_checked` |
| M91 | R90 | custom_domain may equal the zone apex | `infra/bootstrap/variables.tf` | killed | `test_ac34_each_bootstrap_validation_accepts_and_rejects[custom_domain='example.com']` |
| M92 | R90 | the certificate is created without a hostname | `infra/bootstrap/edge.tf` | killed | `test_r90_r91_r92_each_conditional_block_exists_in_exactly_its_stages[aws_acm_certificate.demo-first-application]` |
| M93 | R92 | the tag check on the looked-up distribution applies only with a hostname | `infra/bootstrap/edge.tf` | killed | `test_ac34_a_distribution_without_the_tag_is_refused_with_and_without_a_hostname[pinned]` |
| M94 | R90 | the alias check on the looked-up distribution is dropped | `infra/bootstrap/edge.tf` | killed | `test_r90_with_a_hostname_the_distribution_must_list_it` |
| M95 | R85 | the budget loses its tag filter | `infra/bootstrap/billing.tf` | killed | `test_ac36_the_budget_filters_by_the_project_tag` |
| M96 | R85 | the budget filters on another tag key | `infra/bootstrap/main.tf` | killed | `test_ac34_a_distribution_without_the_tag_is_refused_with_and_without_a_hostname[pinned]` |
| M97 | R85 | the 50 % notification becomes 80 % | `infra/bootstrap/billing.tf` | killed | `test_ac29_ac36_the_three_notifications` |
| M98 | R85 | the forecast notification is dropped | `infra/bootstrap/billing.tf` | killed | `test_ac29_ac36_the_three_notifications` |
| M99 | R85/AC36 | the budget amount gets a default | `infra/bootstrap/variables.tf` | killed | `test_r81_variables_and_which_have_no_default` |
| M100 | R85/AC36 | the budget amount is a literal | `infra/bootstrap/billing.tf` | killed | `test_r85_a_monthly_cost_budget_named_for_the_prefix` |
| M101 | R91 | the us_east_1 provider loses its default tags (the certificate loses the cost tag) | `infra/bootstrap/versions.tf` | killed | `test_ac36_every_provider_of_both_roots_tags_project_with_its_prefix[draftsmith-demo]` |
| M102 | R91 | the state bucket overrides the cost tag | `infra/bootstrap/state.tf` | killed | `test_r91_the_default_tag_reaches_every_resource_of_the_root[bootstrap]` |
| M103 | R91 | the cost tag is activated at the first application too | `infra/bootstrap/billing.tf` | killed | `test_r90_r91_r92_each_conditional_block_exists_in_exactly_its_stages[aws_ce_cost_allocation_tag.project-first-application]` |
| M104 | R81 | the state bucket's public access block is partly off | `infra/bootstrap/state.tf` | killed | `test_r81_the_state_bucket` |
| M105 | R77/R81 | the origin access control does not always sign | `infra/bootstrap/edge.tf` | killed | `test_r77_r81_the_origin_access_control_has_the_three_settings` |
| M106 | R81 | .gitignore no longer ignores *.tfvars | `.gitignore` | killed | `test_r81_state_variables_and_caches_are_ignored[infra/bootstrap/owner.tfvars]` |
| M107 | R81 | a hosted zone resource is added to the bootstrap | `infra/bootstrap/edge.tf` | killed | `test_ac29_the_inventory_is_exactly_r81s` |
| M108 | R74/R81 | the two roots' name_prefix defaults differ | `infra/bootstrap/variables.tf` | killed | `test_r74_both_roots_default_name_prefix_to_the_same_value` |
| C01 | - | CONTROL: a local variable in the verifier is renamed (`present` -> `found` in check_v1) | `hosting/verify_package.py` | survived (as it must) | — |
| C02 | - | CONTROL: a comment in infra/demo/main.tf is reworded | `infra/demo/main.tf` | survived (as it must) | — |
| C03 | - | CONTROL: a variable's description is reworded | `infra/demo/variables.tf` | survived (as it must) | — |
| C04 | - | CONTROL: two statements of the deploy template change places | `infra/bootstrap/policies/deploy-role.json.tftpl` | survived (as it must) | — |
| M109 | R71 | build() ignores a failed pip install | `hosting/build_package.py` | **survived**, then killed | `test_r71_a_failed_install_stops_the_build_and_writes_nothing` |
| M110 | R71 | build() no longer refuses a dependency that shadows draftsmith | `hosting/build_package.py` | **survived**, then killed | `test_r71_a_dependency_that_shadows_the_package_stops_the_build[draftsmith/extra.py]` |
| M111 | R71 | build() leaves lambda_handler.py out of the archive | `hosting/build_package.py` | **survived**, then killed | `test_r71_build_installs_from_the_lock_and_writes_a_verifiable_archive` |
| M112 | R71 | build() installs from another requirements file than the lock | `hosting/build_package.py` | **survived**, then killed | `test_r71_build_installs_from_the_lock_and_writes_a_verifiable_archive` |
| M113 | R71 | the build script exits 0 when the build failed | `hosting/build_package.py` | **survived**, then killed | `test_r71_the_script_exits_1_when_the_build_fails_and_0_when_it_wrote_the_archive` |
| M114 | R81 | the bootstrap's execution_role_arn output is the deploy role's ARN | `infra/bootstrap/outputs.tf` | **survived**, then killed | `test_r81_each_output_is_the_value_its_name_says[execution_role_arn-aws_iam_role.execution.arn]` |
| M115 | R74 | the demo root's distribution_id output is the ARN | `infra/demo/outputs.tf` | **survived**, then killed | `test_r74_each_output_is_the_value_its_name_says[distribution_id]` |
| M116 | R74 | log_retention_days also accepts 365 | `infra/demo/variables.tf` | **survived**, then killed | `test_r79_each_validation_accepts_and_rejects_as_r74_says[log_retention_days=365]` |
| M117 | R90 | the certificate validation no longer waits on the DNS record | `infra/bootstrap/edge.tf` | **survived**, then killed | `test_r90_issuance_waits_on_the_validation_record` |
| M118 | R72 | directory entries are treated as files by the verifier | `hosting/verify_package.py` | **survived**, then killed | `test_r72_directory_entries_are_not_files` |
| M119 | R82 | the trust policy ignores a looked-up OIDC provider | `infra/bootstrap/iam.tf` | **survived**, then killed | `test_r81_r82_the_trust_names_whichever_provider_the_stage_has[looked-up]` |
| M120 | R72 V3 | V3 refuses any package's adapters/bedrock.py, not only draftsmith's | `hosting/verify_package.py` | **survived**, then killed | `test_ac27_legitimate_content_passes[another-packages-bedrock-adapter]` |
| M121 | R81 | the state_bucket output names another bucket attribute (the ARN) | `infra/bootstrap/outputs.tf` | **survived**, then killed | `test_r81_each_output_is_the_value_its_name_says[state_bucket-aws_s3_bucket.state.bucket]` |
| M122 | R76 | the function's log group is not the one Terraform creates | `infra/demo/main.tf` | killed | `test_r76_json_logs_at_warn_into_the_managed_group` |
| M123 | R77 | the origin does not use the origin access control | `infra/demo/main.tf` | killed | `test_r77_the_origin_uses_the_bootstraps_access_control_and_none_is_declared_here` |
| M124 | R90 | the alias records are created without the distribution lookup's stage (count on hostname only) | `infra/bootstrap/edge.tf` | killed | `test_r90_r91_r92_each_conditional_block_exists_in_exactly_its_stages[aws_route53_record.alias_a-first-application-hostname]` |
| M125 | R85 | the budget notifies a fixed address | `infra/bootstrap/billing.tf` | killed | `test_ac29_ac36_the_three_notifications` |
| M126 | R75 | the table's read ceiling is a literal | `infra/demo/main.tf` | killed | `test_r75_name_key_billing_maxima_ttl_and_no_backups` |
| M127 | R79 | reserved_concurrency may be null (nullable removed) | `infra/demo/variables.tf` | killed | `test_r79_every_ceiling_is_non_nullable_with_a_default[reserved_concurrency]` |
| M128 | R92 | the distribution statement's resource gains a trailing wildcard (`distribution/<id>*`) | `infra/bootstrap/policies/deploy-role.json.tftpl` | killed | `test_ac29_every_stage_is_within_r83_and_r92[first-application]` |
| M129 | R83 | the state-objects statement covers the whole bucket | `infra/bootstrap/policies/deploy-role.json.tftpl` | killed | `test_ac29_every_stage_is_within_r83_and_r92[first-application]` |
| M130 | R80a | a terraform test run is commented out | `infra/demo/tests/demo.tftest.hcl` | killed | `test_r80_the_runs_read_what_r80_a_lists_and_relied_on_is_exact` |
| M131 | R80a | a negative run loses its expect_failures | `infra/demo/tests/validation.tftest.hcl` | killed | `test_r80_each_run_holds_against_the_root[validation.tftest.hcl::rejects_reserved_concurrency_0]` |
| M132 | R80a | the kill-switch run no longer sets demo_enabled = false | `infra/demo/tests/demo.tftest.hcl` | killed | `test_r80_each_run_holds_against_the_root[demo.tftest.hcl::kill_switch_r79]` |
| M133 | R79 | the function ignores changes to its reserved concurrency (the kill switch does nothing) | `infra/demo/main.tf` | **survived**, then killed | `test_r79_r92_no_resource_ignores_changes_but_the_distributions_web_acl[demo]` |
| M134 | R78/R79 | the distribution also ignores changes to `enabled` | `infra/demo/main.tf` | killed | `test_r78_the_web_acl_association_is_ignored` |
| M135 | R92 | the deploy role's policy ignores changes (the second application does not pin) | `infra/bootstrap/iam.tf` | **survived**, then killed | `test_r79_r92_no_resource_ignores_changes_but_the_distributions_web_acl[bootstrap]` |
| M136 | R72 V4 | `.gitignore`-like names pass (only `.git` itself is refused) | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[gitignore]` |
| M137 | R72 V4 | `terraform.tfstate.backup` passes (only *.tfstate is refused) | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[tfstate-backup]` |
| M138 | R72 V6 | a versioned shared library (x.so.3) is not examined | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[bundled-library-wrong-machine]` |
| M139 | R72 V7 | the judge no longer refuses a page carrying the localhost sentence | `hosting/verify_package.py` | killed | `test_r72_each_broken_report_fails_v7[page-with-localhost-sentence]` |
| M140 | R72 V7 | the judge no longer refuses a module loaded from outside the archive | `hosting/verify_package.py` | killed | `test_r72_each_broken_report_fails_v7[module-from-outside]` |
| M141 | R72 V7 | V7 extracts archives with unsafe member names | `hosting/verify_package.py` | killed | `test_r72_v7_refuses_unsafe_member_names` |
| M142 | R72 V2 | the verifier expects the adapters in the archive (omission list emptied) | `hosting/verify_package.py` | killed | `test_ac27_a_compliant_archive_passes_v1_to_v6` |
| M143 | R73 | the package job's build step is removed | `.github/workflows/ci.yml` | killed | `test_r73_the_package_job_types_builds_and_verifies_and_cannot_pass_a_failure` |
| M144 | R73 | the package job runs on macOS | `.github/workflows/ci.yml` | killed | `test_r73_the_package_job_types_builds_and_verifies_and_cannot_pass_a_failure` |
| M145 | R80b | terraform validate is dropped from the infra job | `.github/workflows/ci.yml` | killed | `test_r80_the_infra_job_checks_both_roots_and_counts_its_runs` |
| M146 | R80b | terraform fmt runs without -check | `.github/workflows/ci.yml` | killed | `test_r80_the_infra_job_checks_both_roots_and_counts_its_runs` |
| M147 | R80b | the infra job's terraform version floats | `.github/workflows/ci.yml` | killed | `test_r80_the_infra_job_checks_both_roots_and_counts_its_runs` |
| M148 | R80b | the infra job is skipped unless a label is set (job-level if) | `.github/workflows/ci.yml` | killed | `test_r80_the_infra_job_checks_both_roots_and_counts_its_runs` |
| M149 | R77 | the Function URL streams responses | `infra/demo/main.tf` | killed | `test_r77_the_function_url_needs_iam_and_is_buffered_with_no_cors` |
| M150 | R78 | the origin may be reached over plain HTTP | `infra/demo/main.tf` | killed | `test_r78_one_origin_https_only_tls12` |
| M151 | R76 | the function is built for arm64 | `infra/demo/main.tf` | killed | `test_r76_name_runtime_architecture_handler_role` |
| M152 | R75 | the table uses provisioned billing | `infra/demo/main.tf` | killed | `test_r75_name_key_billing_maxima_ttl_and_no_backups` |
| M153 | R75 | deletion protection is switched on | `infra/demo/main.tf` | killed | `test_r75_name_key_billing_maxima_ttl_and_no_backups` |
| M154 | R78 | the minimum protocol with a custom domain is TLSv1 | `infra/demo/main.tf` | killed | `test_r78_with_a_domain_that_alias_that_certificate_sni_and_tls12_2021` |
| M155 | R74 | the demo backend block is no longer empty | `infra/demo/versions.tf` | killed | `test_r74_versions_backend_and_default_tags` |
| M156 | R74 | the provider constraint is loosened to >= 6.0 | `infra/demo/versions.tf` | killed | `test_r74_versions_backend_and_default_tags` |
| M157 | R74 | name_prefix's validation is removed in the demo root | `infra/demo/variables.tf` | killed | `test_r74_both_roots_default_name_prefix_to_the_same_value` |
| M158 | R81 | the state bucket may be destroyed with its contents | `infra/bootstrap/state.tf` | killed | `test_r81_the_state_bucket` |
| M159 | R81 | state versioning is suspended | `infra/bootstrap/state.tf` | killed | `test_r81_the_state_bucket` |
| M160 | R81 | the bucket policy allows instead of denying | `infra/bootstrap/state.tf` | killed | `test_r81_the_bucket_policy_only_denies_insecure_transport` |
| M161 | R81 | the OIDC provider's audience is not sts.amazonaws.com | `infra/bootstrap/iam.tf` | killed | `test_r82_the_oidc_provider_is_githubs_with_the_sts_audience` |
| M162 | R90 | the certificate is validated by e-mail | `infra/bootstrap/edge.tf` | killed | `test_ac34_the_certificate_is_exactly_the_domain_in_us_east_1` |
| M163 | R90 | the certificate is requested in the default region | `infra/bootstrap/edge.tf` | killed | `test_ac34_the_certificate_is_exactly_the_domain_in_us_east_1` |
| M164 | R90 | the zone lookup's postcondition is removed | `infra/bootstrap/edge.tf` | killed | `test_ac34_the_zone_lookup_is_public_by_name_and_checked` |
| M165 | R85 | the budget is annual | `infra/bootstrap/billing.tf` | killed | `test_r85_a_monthly_cost_budget_named_for_the_prefix` |
| M166 | R91 | the cost tag is set Inactive | `infra/bootstrap/billing.tf` | killed | `test_r91_the_cost_tag_activation` |
| M167 | R81 | create_oidc_provider defaults to false | `infra/bootstrap/variables.tf` | killed | `test_r81_variables_and_which_have_no_default` |
| M168 | R81 | the deploy template's create statement is renamed (so iam.tf can no longer drop it) | `infra/bootstrap/policies/deploy-role.json.tftpl` | killed | `test_r81_the_deploy_template_holds_every_statement_of_every_stage` |
| M169 | R81 | iam.tf keeps only the dropped statements (filter inverted) | `infra/bootstrap/iam.tf` | killed | `test_ac34_iam_tf_renders_the_deploy_policy_exactly_as_r81_says[first-application]` |
| M170 | R80a | the distribution override is removed from the test file | `infra/demo/tests/demo.tftest.hcl` | killed | `test_r80_overrides_set_only_what_the_root_leaves_to_the_provider` |
| M171 | R80a | the test file configures a real provider instead of the mock | `infra/demo/tests/demo.tftest.hcl` | killed | `test_r80_each_file_mocks_the_provider_and_configures_no_real_one` |
| M172 | R80a | a run block is indented (the job's count would miss it) | `infra/demo/tests/demo.tftest.hcl` | killed | `test_r80_the_jobs_awk_count_equals_the_parsed_runs` |
| M173 | R80a | the function assertion expects 256 MB | `infra/demo/tests/demo.tftest.hcl` | killed | `test_r80_each_run_holds_against_the_root[demo.tftest.hcl::function_r76]` |
| M174 | R81 | a provider lock loses one platform's h1 hash | `infra/demo/.terraform.lock.hcl` | killed | `test_r81_each_root_commits_a_well_formed_lock[demo]` |
| M175 | R81 | .gitignore no longer ignores state files | `.gitignore` | killed | `test_r81_state_variables_and_caches_are_ignored[infra/bootstrap/terraform.tfstate]` |
| M176 | R82 | github_oidc_subjects gets a default | `infra/bootstrap/variables.tf` | killed | `test_r81_variables_and_which_have_no_default` |
| M177 | R84 | the execution policy is rendered from the deploy template | `infra/bootstrap/iam.tf` | killed | `test_ac34_iam_tf_renders_the_deploy_policy_exactly_as_r81_says[first-application]` |
| M178 | R71 | the archive's members are written in input order, not sorted | `hosting/build_package.py` | killed | `test_r71_the_archive_is_deterministic` |

### Follow-up: the changed verifier code (2026-12-20)

24 mutants of the code `68f6f4a` to `9b4f6a5` changed — at least two per
changed rule (V0 ten, V2 two, V3 three, V4 three, V6 three, V7 three),
including every one the coordinator named — and two cosmetic controls. All
were run against the eight increment-7 modules at `4c472b1`. **23 killed; one
survived** (M190: V2 selecting any member with a `draftsmith` component at
any depth — no test put such a directory inside another package). Closed in
`a6a3797` with a legitimate-content case, `vendored/draftsmith/x.py`, which
must pass. The full set of 208 was then re-run at `a6a3797`: 202 killed, the
six controls survive. Five first-pass mutants (M16, M23, M24, M120, M136)
named code the fixes rewrote; they were re-spelled as the same mutation of the
new code and are killed. The table above keeps the first pass's "first test to
fail".

| # | Req | Mutant (one change) | File | Result | First test to fail |
| --- | --- | --- | --- | --- | --- |
| M179 | R72 V0 | V0 judges `filename` instead of `orig_filename` (a NUL is hidden) | `hosting/verify_package.py` | killed | `test_ac27_v0_judges_the_stored_name_so_a_nul_is_seen` |
| M180 | R72 V0 | V0 counts repeats on the stored name instead of the extracted one | `hosting/verify_package.py` | killed | `test_ac27_v0_counts_a_nul_name_with_the_name_it_reads_as` |
| M181 | R72 V0 | V0 no longer reports repeated paths | `hosting/verify_package.py` | killed | `test_ac27_v0_counts_a_nul_name_with_the_name_it_reads_as` |
| M182 | R72 V0 | a file and a directory no longer share a path (trailing / kept) | `hosting/verify_package.py` | killed | `test_ac27_v0_rejects_repeats_and_symbolic_links[file-and-directory]` |
| M183 | R72 V0 | V0 allows symbolic links | `hosting/verify_package.py` | killed | `test_ac27_v0_rejects_repeats_and_symbolic_links[symlink]` |
| M184 | R72 V0 | V0 allows `.` components | `hosting/verify_package.py` | killed | `test_bug15_v2_sees_a_package_file_spelled_with_a_leading_dot_slash[extra-file]` |
| M185 | R72 V0 | V0 allows a backslash | `hosting/verify_package.py` | killed | `test_ac27_v0_rejects_each_malformed_spelling_and_passes_the_canonical_one[backslash]` |
| M186 | R72 V0 | V0 no longer checks the mode against the trailing slash | `hosting/verify_package.py` | killed | `test_ac27_v0_a_directory_entry_is_what_its_name_and_its_mode_agree_on[slash-but-file-mode]` |
| M187 | R72 V0 | static_violations no longer runs V0 | `hosting/verify_package.py` | killed | `test_bug15_v2_sees_a_package_file_spelled_with_a_leading_dot_slash[extra-file]` |
| M188 | R72 V0/V7 | V7 extracts an archive that breaks V0 | `hosting/verify_package.py` | killed | `test_r72_v7_extracts_nothing_v0_refused` |
| M189 | R72 V2 | V2 back to `startswith('draftsmith/')` | `hosting/verify_package.py` | killed | `test_bug15_v2_sees_a_package_file_spelled_with_a_leading_dot_slash[extra-file]` |
| M190 | R72 V2 | V2 selects any member with a `draftsmith` component at any depth | `hosting/verify_package.py` | **survived**, then killed | `test_ac27_legitimate_content_passes[a-draftsmith-directory-inside-another-package]` |
| M191 | R72 V3 | V3 back to the file's stem (`path.name`) | `hosting/verify_package.py` | killed | `test_bug13_v3_names_an_adapter_package[draftsmith/adapters/bedrock/__init__.py]` |
| M192 | R72 V3 | V3 drops the adapters/__pycache__ clause (A-n14) | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[adapter-bytecode]` |
| M193 | R72 V3 | V3 judges files only, not directory entries | `hosting/verify_package.py` | killed | `test_ac27_v3_names_an_adapter_in_any_form[anthropic-directory-entry]` |
| M194 | R72 V4 | V4 case-sensitive again | `hosting/verify_package.py` | killed | `test_ac27_v4_judges_empty_directory_entries[Tests]` |
| M195 | R72 V4 | V4's exemption matched case-insensitively | `hosting/verify_package.py` | killed | `test_ac27_v4_is_case_insensitive_and_the_exemption_is_exact[botocore/CACERT.PEM-PEM` |
| M196 | R72 V4 | V4 judges files only, not directory entries | `hosting/verify_package.py` | killed | `test_ac27_v4_judges_empty_directory_entries[tests]` |
| M197 | R72 V6 | V6 restores the lib* exemption for tagged names | `hosting/verify_package.py` | killed | `test_bug14_v6_checks_the_tag_of_a_lib_named_extension[pkg/libfast.cpython-311-x86_64-linux-gnu.so]` |
| M198 | R72 V6 | V6 no longer treats a pypy tag as an extension tag | `hosting/verify_package.py` | killed | `test_ac27_v6_judges_every_tagged_extension_by_its_tag[pkg/libfast.pypy310-pp73-x86_64-linux-gnu.so-\x7fELF\x02\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x03\x00>\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00-False]` |
| M199 | R72 V6 | V6 accepts an untagged non-library shared object | `hosting/verify_package.py` | killed | `test_ac27_the_violating_archive_fails_naming_its_rule[extension-untagged]` |
| M200 | R72 V7 | V7 treats missing evidence as passing | `hosting/verify_package.py` | killed | `test_ac27_v7_a_report_missing_any_evidence_is_a_violation[sys_path]` |
| M201 | R72 V7 | V7 no longer requires `loaded_from` | `hosting/verify_package.py` | killed | `test_ac27_v7_a_report_missing_any_evidence_is_a_violation[loaded_from]` |
| M202 | R72 V7 | V7 no longer requires `sys_path` | `hosting/verify_package.py` | killed | `test_ac27_v7_a_report_missing_any_evidence_is_a_violation[sys_path]` |
| C05 | - | CONTROL: V0's empty-name branch reworded | `hosting/verify_package.py` | survived (as it must) | — |
| C06 | - | CONTROL: V0 counts repeats with a Counter-like loop written differently | `hosting/verify_package.py` | survived (as it must) | — |

## Spec flags for the PM

**Rulings (2026-12-20, `f359206`):** S44 — option (a): R80 (a) no longer asks
the runs for the cache and origin-request policies; R80 (c) asserts them from
the configuration (`TestBehaviourPoliciesR80c`). S45 — adopted as V0
(`TestV0WellFormedNames`). S46 — V4 case-insensitive, the exemption exact
(`TestRulesAsAmendedOn20261220`). S47 — the sentence moved to AC33. S48 —
ratified as R80 (e) (`TestEachR80eProhibitionFailsOnASample`); AC36 also
ratifies exact default tags. The first-pass texts follow, unchanged.


**S44 — R80 (a) asks the mocked runs for something a mocked provider cannot
show.** R80 (a) lists "each behaviour's cache policy" among what the
`terraform test` files assert on resolved values, under `mock_provider "aws"`.
In hashicorp/aws 6.75.0 the `id` of the `aws_cloudfront_cache_policy` and
`aws_cloudfront_origin_request_policy` data sources is an optional argument and
not a computed attribute; Terraform's mock (1.12.2) supplies computed
attributes only. So in every mocked run both lookups' ids are null, both
behaviours' `cache_policy_id` is null, and a default behaviour pointed at the
*caching* policy passes every run. This is the property AC28 says the
criterion must fail on ("the default behaviour could cache"). It is covered:
offline, by reference (`test_r78_the_default_behaviour_never_caches`, and
mutant M60); live, by R87 L2. Options: (a) accept that split and amend R80 (a)
to say the runs assert the lookups' names and the response-headers policy,
with the cache-policy wiring asserted offline — what the tests now do; (b)
have the root name the three managed policies by their fixed ids instead of
looking them up by name, which makes them assertable in the runs and changes
R74's "data sources that look up CloudFront managed policies by name" and R83's
six managed-policy reads; (c) something else. The tests pin the premise, so if
a later provider makes those ids computed the run `managed_policy_lookups_r78`
fails and says so.

**S45 — R72 does not say what a well-formed member name is.** BUG-15 is the
case the letter of V2 already covers. Beside it: two members with the same
name (the verifier reads the last; which one an extractor keeps is the
extractor's choice); an absolute name (refused only by V7, and V7 fails for
the platform anywhere but CPython 3.12 on x86_64 Linux); a directory entry
named `tests/` or `.git/` with nothing in it (the verifier judges files only,
so it passes, though V4's "no member's first path component is `tests`" reads
as if it should not). Proposal: a rule ahead of V1 — every member name is a
canonical relative POSIX path (no `.` or `..` component, no leading `/`, no
backslash) and no name occurs twice — which also closes BUG-15.

**S46 — V4's patterns are case-sensitive.** `pkg/KEY.PEM`, `pkg/.ENV` and
`prod.TFVARS` pass. Lambda's file system is case-sensitive, so these are not
aliases of the forbidden names; but a private key in a `.PEM` file would ship.
Does V4 match case-insensitively?

**S47 — half of AC36 cannot be tested in increment 7.** AC36 is listed under
increment 7 and its second sentence is about `docs/HOSTED.md`, which is T27
(increment 8, R88, AC33). The file does not exist. Move the sentence to
increment 8, or say AC36 closes there.

**S48 — four things the tests refuse that the spec does not forbid in so many
words.** Each exists because the offline checks cannot follow the construct,
or because a fresh `terraform test` apply cannot show its effect. To ratify or
relax, in the manner of S40:
(a) `lifecycle.ignore_changes` anywhere but the distribution's `web_acl_id`
(on the function it defeats the kill switch, on the deploy policy it defeats
the pinning — neither visible to a fresh apply);
(b) a `dynamic` block in either root;
(c) a `*.tf.json` file, an `override.tf` / `*_override.tf`, an automatic
variables file or an unexpected directory in a root, and anything but
`*.tftest.hcl` and `fixtures/` under `infra/demo/tests/`;
(d) in the `package` and `infra` jobs, any job key but `runs-on` and `steps`
and any step key but `name`, `uses`, `with`, `run`; a workflow-level `env` or
`defaults`; a filtered `pull_request` trigger. A legitimate later need (a
`timeout-minutes`, say) means extending the guard deliberately.

Also for the record, not a flag: an inherited test requires each provider's
default tags to *equal* `{project = <prefix>}` where AC36 says *contain*.
(Ratified as *exactly* on 2026-12-20.)

### The coder's three departures from the ruling (A-n13 to A-n15)

1. **V3 also names `draftsmith/adapters/__pycache__/bedrock.cpython-312.pyc`**
   (A-n14) — **accepted.** The ruled text reads only the third component, so
   the adapter's bytecode under `__pycache__/` would no longer be named by V3.
   The departure adds exactly that and nothing else: seven names of the same
   shape are not named (`__pycache__/sample…`, the `__pycache__/` entry alone,
   a deeper `__pycache__/x/bedrock.pyc`, `adapters/sample/bedrock.py`,
   `bedrockish.py`, `draftsmith/bedrock.py`, another package's
   `adapters/__pycache__/bedrock…`). No compliant archive holds such a file
   (V2 refuses it anyway), so it refuses nothing the ruling would let through.
   Tested; mutant M192 is killed. The PM may wish to write it into V3's text so
   the spec and the code say the same.
2. **V0 judges the stored name (`orig_filename`) and counts repeats on
   `filename`** (A-n13) — **accepted as far as it goes, with S49.** Judging the
   stored name is right: a NUL-truncated name is invisible in `filename`
   (tested: `pkg/x\0.py`, which reads as `pkg/x`, is reported; M179 killed).
   Counting repeats on `filename` is right: it is the name extraction uses
   (tested: the NUL name beside a real `pkg/x` is a repeat; M180 killed). What
   it leaves out is that `filename` can also differ from the stored name in a
   way V0 never judges — S49.
3. **V0 uses the entry's Unix mode and size to decide what is a directory
   entry** (A-n13) — **accepted.** It reads "only a directory entry may end in
   `/`" with the entry's own mode: a `/`-name with a regular-file mode or with
   content, and a name without `/` with a directory mode, are refused; a mode
   of 0 decides nothing. Extractors disagree about entries whose name and mode
   disagree, so refusing them is within V0's intent and stricter than its
   letter. Tested on four disagreeing entries and on entries with no mode;
   M186 killed.

The fourth item in the PR description, A-n15 (V7's message for an archive V0
refused), needs no ruling: the message keeps the prefix an existing test reads,
and `test_r72_v7_extracts_nothing_v0_refused` pins it.

### New flags

**S49 — V0 does not judge the name extraction uses when an archive carries a
Unicode Path extra field.** An Info-ZIP Unicode Path extra field (id `0x7075`)
gives a member a second name. `zipfile` on Python 3.12.3 and 3.13 (not 3.11)
and Info-ZIP `unzip` both use it: `filename` becomes the extra field's name and
the file is extracted there, while `orig_filename` stays the stored name. V0
judges only `orig_filename`, so the name that matters is never held to V0.
Reproduced on scratch copies of an archive of the working tree, under 3.12.3:
- stored `pkg/z.py`, extra field `mangum2/../draftsmith/web/x.py`: V0 to V6
  report nothing; only V7's older `safe_to_extract` check refuses it (so only
  on CPython 3.12 x86_64, in CI);
- stored `pkg/y.py`, extra field `./draftsmith/__init__.py`: V0 reports
  nothing; V2 reports the name as not in the working tree;
- stored `pkg/x.py`, extra field `draftsmith/evil.py`: under 3.12 V2 reports
  it; under 3.11, whose `zipfile` ignores the field, nothing does, and
  `unzip` writes `draftsmith/evil.py`.
Nothing passes the CI job today — V2, V7's second check, or the interpreter
catch each case. But the class V0 was adopted to close is open by one route,
and what the verifier sees depends on the interpreter's `zipfile`. Proposal:
V0 judges both `orig_filename` and `filename`, and refuses any member carrying
a `0x7075` field (the builder never writes one). Severity low; filed as a flag
rather than a bug, as A-n13 is a departure the coordinator asked to have
judged that way.

**S50 — two shapes V0 does not refuse make the verifier crash instead of
naming a rule.** (a) A file `pkg/x` beside a file `pkg/x/y.py` (a path that is
both a file and, implicitly, a directory). V0 passes it — no two names are
equal — and extraction in V7 raises `NotADirectoryError`. (b) A member whose
local-header name differs from its central-directory name. V0 judges the
central name; `zipfile` refuses to open the member (`BadZipFile: File name in
directory … and header … differ`), `unzip` warns and uses the central name.
Under 3.12 the verifier exits 1 with a traceback in both cases: the job fails,
but R72's "exits non-zero, naming each violated rule" is not met, and a reader
of the log sees a crash rather than a reason. Proposal: V0 also refuses a
member whose path is a proper prefix of another member's path unless it is a
directory entry, and a member whose local-header name differs from its
central name. Severity low.

**S51 — the tests refuse slightly more than R80 (e) lists, and R80 (e)
leaves two Terraform files out.** (a) Any file in a root other than `*.tf` and
`.terraform.lock.hcl` is refused, so a `README.md` in `infra/demo` would fail
the tests, where R80 (e) names `*.tf.json`, override files and two variables
files. (b) A `types:` filter on `pull_request` is refused, where R80 (e) names
branch and path filters. (c) Terraform also loads `terraform.tfvars.json` and
`*.auto.tfvars.json` automatically; R80 (e) does not name them (the tests
refuse them under (a)). Ask: ratify the stricter reading, or say which of these
should pass.

## For the coder

Follow-up status: items 1, 2 and 3 are done (`68f6f4a`–`d395ffd`, `435e7ea`,
`195020a`); item 4 became a requirement and is done (`9b4f6a5`). Nothing is
required of the coder before merge. Two items for the PM's decision on S49
and S50 may ask for code.

(First pass, for the record:)

Required before merge (S37: the merged head may carry no open bug marker):

1. **BUG-15, BUG-13, BUG-14** in `hosting/verify_package.py`, or a ruling.
   When fixed, the strict `xfail` markers in
   `tests/test_r70_r73_package.py::TestVerifierHoles` turn into unexpected
   passes and must be removed (the tester's edit); the three controls stay.

Requested:

2. **`pyproject.toml`, the `dev` extra:** `"python-hcl2 >= 4, < 9",` should be
   `"python-hcl2 >= 8.1.2, < 9",`. `tests/hcl_eval.py` needs the parse-tree
   API and the 8.1.2 grammar; tried in scratch environments, 4.0.0, 4.3.5,
   5.1.1, 6.1.1, 7.3.1, 8.1.0 and 8.1.1 fail (loudly) and 8.1.2, 8.1.3, 8.1.4,
   8.2.0 and 8.3.0 pass in full. CI resolves the newest release, so nothing is
   wrong there today.
3. **`docs/prs/feature-ds-i7.md`** is out of date in three places: both lock
   files are now committed (`d6e6074`); the suite is 5,108 passed, not 4,090;
   and "the `infra` job also fails until the tester's files exist" no longer
   applies.

For information, no change asked:

4. `judge_v7` treats missing evidence as a pass: a report without `sys_path`
   or without `loaded_from` raises no violation for those two checks.
   `V7_PROGRAM` always sends both, and a test now pins that it does (mutant
   M37), so the observable behaviour is right.
5. Nothing was found wrong in either Terraform root offline. Whether they
   pass `fmt` and `validate` is CI's to say.

## Commits

On `feature/ds-i7`, oldest first. The first four predate this session and
keep their own trailer.

| Commit | By | What |
| --- | --- | --- |
| `002302a` | earlier session | offline HCL evaluator, R81–R84 policies, R74–R80 demo root |
| `46931ea` | earlier session | bootstrap root (AC29, AC34, AC36) and package rules (AC27); BUG-13, BUG-14 |
| `99e6e2c` | earlier session | `terraform test` files for `infra/demo` and their offline check |
| `452cac1` | earlier session | guards for the `package` and `infra` CI jobs |
| `db1bc38` | this session | finish the R91 tag check (the interrupted edit); R81 role attachment |
| `338fa12` | this session | the evaluator's and the policy judgements' refusals; `$${` |
| `a281984` | this session | a control for every absence in the two roots; `*.tf.json`, overrides, `dynamic`, `for_each` |
| `4020aee` | this session | BUG-15; V7 isolation; lock scan controls |
| `011ee2c` | this session | configuration- and environment-borne holes in the CI guards; the mypy step run for real |
| `606534b` | this session | the test files asserted values a mocked provider never supplies; S44 |
| `43ddb6b` | this session | thirteen mutation survivors closed |
| `c77a079` | this session | `ignore_changes` (two more survivors) |
| `9d142fe` | this session | which `python-hcl2` releases the reader works with |
| `77402a6` | this session | no credential, account id or address committed |
| `182b1a5` | this session | the report, first pass |
| `f359206` | PM | rulings on BUG-13–15 and S44–S48 |
| `68f6f4a`, `5bf9256`, `7198a0d`, `d395ffd`, `9b4f6a5`, `435e7ea`, `195020a` | coder | the fixes, the `python-hcl2` floor, the PR description |
| `8c8b1c5` | this session | BUG-13, BUG-14, BUG-15 markers removed |
| `0574533` | this session | AC27 as amended: V0, V2–V4, V6, V7 |
| `4c472b1` | this session | AC28 (R80 (c), (e)) and AC36 as amended |
| `a6a3797` | this session | V2's first-component selection (mutation survivor M190) |
| (this file's update) | this session | the report, follow-up |

One more commit-message slip: `4c472b1` says the count went to 5,229; the
file it committed says 5,234, which is what the repository collected.

## How to run

```bash
python -m pip install -e ".[dev]"            # no boto3, no anthropic
python -m ruff check .
python -m mypy
env -u AWS_ACCESS_KEY_ID -u AWS_SECRET_ACCESS_KEY -u AWS_SESSION_TOKEN \
    -u AWS_DEFAULT_REGION -u AWS_REGION -u AWS_PROFILE -u ANTHROPIC_API_KEY \
    python -m pytest -p no:cacheprovider -m "not live_eval"
# 5225 passed, 6 skipped, 4 deselected

python -m pytest tests_browser -p no:cacheprovider      # 74 passed

# increment 7 only
python -m pytest tests/test_hcl_eval.py tests/test_r70_r73_package.py \
    tests/test_r74_r80_demo_root.py tests/test_r74_r92_absences.py \
    tests/test_r80_terraform_tests.py tests/test_r81_r84_policies.py \
    tests/test_r81_r92_bootstrap_root.py tests/test_infra_package_ci_wiring.py
# 1135 passed
```
