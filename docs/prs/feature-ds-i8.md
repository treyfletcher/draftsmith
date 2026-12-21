# PR: draftsmith increment 8 — deploy pipeline, operations document, live check (R86–R89, T25–T27)

Branch: `feature/ds-i8` → `main`, from `main` at `eef4551` plus the spec commit `eabd84b`
Spec: `docs/specs/draftsmith-hosted-demo.md` (APPROVED; increment 8 as amended through 2026-12-21)

## Summary

This increment is the last code of the hosted demo. It adds the deploy workflow
with its approval gate (T25) and the operations document with a README section
(T27). The live smoke check (T26) is **written and checked by hand but not
committed**, because an existing test blocks it (below). T28 and T29, the live
deployments, are the owner's steps after merge.

New: `.github/workflows/deploy.yml`, `docs/HOSTED.md`. Changed: `README.md`
(one new section; two sentences made true for hosted mode). `ci.yml`,
`pyproject.toml`, `draftsmith/`, `hosting/`, `infra/` and every test file are
unchanged. Nothing here deployed anything or called AWS or the GitHub API.

**Read this before the coverage table.**

- **T26 is blocked by an existing test — PR not mergeable until ruled on.**
  `tests/test_r66_page_digest.py::TestTheServerNeitherRequiresNorReadsTheHeader::test_r66_no_shipped_python_mentions_the_header`
  fails if any `*.py` under `hosting/` contains `amz-content`, case-insensitive.
  It was written for increment 6, when `hosting/` held only the entry module.
  But A14 says the smoke check "must send it too": through CloudFront an
  unsigned POST is refused, so without the header L1 cannot pass live. So
  `hosting/smoke.py` cannot both meet R87/A14 and pass that test. Spelling the
  header name so a text search misses it would dodge the guard, so I didn't.
  Per the standing rule I stopped on T26 and did not edit the test. With the
  finished `smoke.py` in place the full suite gives exactly one failure, this
  test (`assert ['smoke.py'] == []`), and no change to the collected count.
  A likely ruling is to scope the test to the shipped archive's modules
  (`hosting/lambda_handler.py` and the package) rather than all of
  `hosting/`. The intent ("the *server* neither requires nor reads") still
  holds, because `smoke.py` is a client and is not in the archive (R71). The
  finished file is at `/tmp/ds-i8-T26/smoke.py` in the coder's sandbox, ready
  to commit as `feat(T26)` once ruled. `deploy.yml` already calls it, so until
  T26 lands a dispatched deploy would apply and then fail red at the smoke
  step.
- **Strict mypy for `smoke.py`: increment 8's text is silent.** The amendment
  of 2026-12-19 says the `package` job's mechanism "is expected for
  `hosting/smoke.py` when increment 8 is ruled on". That mechanism is blocked:
  `tests/test_infra_package_ci_wiring.py` pins the job's commands exactly
  (`PACKAGE_COMMANDS`, `test_r73_the_command_is_the_steps`), and
  `tests/test_r68_r69_boundaries.py` pins `[tool.mypy] files`. So `ci.yml` is
  unchanged and needs a ruling. The file passes
  `python -m mypy --strict hosting/smoke.py` on 3.11 and 3.13, and ruff.
- **Nothing ran against AWS or GitHub.** The workflow has never executed.
  Terraform is not installed here. Its gate, print-subject and
  variable-check programs were extracted from the YAML and run against canned
  inputs and stub HTTP answers only.

## Requirements coverage

| Req | Where | Notes |
| --- | --- | --- |
| R86 (a) | `deploy.yml` `on:` | `workflow_dispatch` only. Inputs: `action`, a `choice` of `deploy`, `disable` or `print-oidc-subject`; `custom_domain_dns_pending`, a `boolean` defaulting to `false`. |
| R86 (b) | `deploy.yml` top level and each job | Top level: `permissions: {}`. Each of the three jobs has exactly `id-token: write`, `contents: read`, `actions: read`. |
| R86 (c) | every job: `environment: hosted-demo`, `concurrency: {group: draftsmith-hosted-demo, cancel-in-progress: false}` | One job per action (see Assumptions A-o1). All three are in the environment and share one concurrency group, so two runs never overlap and a running deploy is never cancelled. |
| R86 (d) | `deploy` and `disable` jobs: `env:` from `vars.`; step "Assume the deploy role through OIDC" | OIDC only, through `aws-actions/configure-aws-credentials` with `role-to-assume` and `audience: sts.amazonaws.com`. There is no key input, no static-credential variable name and no `secrets.` reference. The gate uses `${{ github.token }}`. Seven `vars.` are read: `DEMO_AWS_REGION`, `DEMO_DEPLOY_ROLE_ARN`, `DEMO_STATE_BUCKET`, `DEMO_EXECUTION_ROLE_ARN`, `DEMO_ORIGIN_ACCESS_CONTROL_ID`, `DEMO_CUSTOM_DOMAIN`, `DEMO_ACM_CERTIFICATE_ARN`. They reach scripts only as environment variables, never as `${{ }}` inside a script, and the step "The environment's variables are present and well formed" (`DEMO_VARIABLES_CHECK`) checks each against its source's shape before any use. |
| R86 (e) | every `uses:` | `actions/checkout@3d3c42e5…` (v7.0.1) with `persist-credentials: false`; `actions/setup-python@6d4fd22b…` (v7.1.0); `hashicorp/setup-terraform@dfe3c3f8…` (v4.0.1, Terraform `1.12.2`, wrapper off); `aws-actions/configure-aws-credentials@78968351…` (v6.3.3). Each is a full 40-character SHA, with its tag in a comment. |
| R86 (f) | job `deploy`, steps 0–13 in order | gate → variable check → checkout → setup-python → **build** (`python hosting/build_package.py`) → **verify** (`python hosting/verify_package.py dist/draftsmith-lambda.zip`) → setup-terraform → **assume** → `terraform init` → **plan `-out` and apply that plan** with the verified archive and `demo_enabled=true` → record outputs and the applied variables → **invalidate `/static/*`** and wait for completion → fetch the deployed configuration read-only → **smoke** (`python hosting/smoke.py …`). No step anywhere in the file has `if:` or `continue-on-error`. Every multi-line script runs `set -euo pipefail`. |
| R86 (g) | job `disable` | gate → variable check → build and verify (A-o3) → assume → init → plan and apply with `demo_enabled=false`. |
| R86 (h) | job `print-oidc-subject`, step 1 | Requests a token from `ACTIONS_ID_TOKEN_REQUEST_URL` with `audience=sts.amazonaws.com` and prints only the decoded `sub` claim. On failure it prints a fixed line. It assumes no role and never prints the token or the request bearer (shown on a stub). |
| R86, last sentence | `ci.yml` | Unchanged: no credential, no OIDC permission. |
| R87 | `hosting/smoke.py` — **not committed (blocked; see Summary)** | Written and checked by hand; see "Smoke results" in the coder's report. The workflow passes `--evidence-dir`, `--distribution-url`, `--function-url`, and either `--custom-domain-url` or `--custom-domain-dns-pending`. |
| R88 | `docs/HOSTED.md`; `README.md` "Hosted demo" | Every item R88 and AC33 list. The checks I ran: every variable of both roots, and all seven environment variables, appear in backticks. The ceiling figures were recomputed from the Terraform defaults (13,392,000 s; 6,696,000 GB-s; 133,920,000 invocations; 66,960,000 WRU; 133,920,000 RRU; 2.16 GB per day). Both stop commands are present. The unbounded CloudFront row is in the table. 5 USD appears only as "a suggestion". README: the pinned sentence "only environment variables draftsmith reads" is kept and scoped to provider selection inside the package, and the entry module's extra variable is named. The "no persistence layer" clause is gone, because a DynamoDB store now exists. |
| R89 | `deploy.yml` top-level `env: R89_GATE_PROGRAM`, run as step 0 of every job with `python3 -I -c "$R89_GATE_PROGRAM"` | **Judgement**: `gate_problems(status: int, body: bytes) -> list[str]`, pure, where an empty list means pass. It fails unless: HTTP 200; a JSON object whose `name` is `hosted-demo`; at least one `protection_rules[]` entry of `type == "required_reviewers"` whose `reviewers` holds at least one `{type: User or Team, reviewer: non-empty object}`; and `deployment_branch_policy` is an object with `protected_branches is True` or `custom_branch_policies is True` (`null` means all branches). Not JSON, not an object, any other status, and "no answer" (status 0) all fail. `main()` also refuses a `GITHUB_REF` other than `refs/heads/main` (A-o4), a malformed `GITHUB_REPOSITORY` or `GITHUB_API_URL`, a missing token, and a body over 1 MiB. Runs on the runner's `python3` before checkout, so nothing is built or assumed first. |

Tasks: T25 `5a299bf`, T27 `9c118a6`, T26 not committed.

## Assumptions

- **A-o1 — one job per action, not one job with conditional steps.** R86 (c)
  says "its job", and (f) requires the smoke step to have no `if:`. In a single
  job serving three actions, the deploy-only steps, smoke included, would need
  `if:` (or a hidden `case` in shell), and `disable` must not run the smoke
  check against a disabled distribution. So each action has its own job,
  selected by a job-level `if: inputs.action == '…'`. Each job meets (b) and
  (c) on its own, and no step is conditional. To keep the gate written once,
  its program is the top-level `env` value `R89_GATE_PROGRAM`, and each job's
  first step runs it. A skipped job requests no approval.
- **A-o2 — the gate runs before checkout.** R89 and AC35 say the gate is "the
  first step". Any gate code in a repository file would need a checkout
  first, so the program is in the workflow file and runs on the runner's own
  `python3` (3.12 on `ubuntu-24.04`) with `-I`. The tester can drive the
  judgement as a function: take `env.R89_GATE_PROGRAM` from the YAML and run
  it under any `__name__` other than `__main__` (e.g.
  `runpy.run_path(file, run_name="gate")`). That defines `gate_problems`,
  `reviewer_count`, `ref_problems`, `fetch` and `main` without executing
  anything. It passes `mypy --strict` and ruff with the repository's rules once
  extracted.
- **A-o3 — `disable` builds and verifies too.** `infra/demo` computes
  `filebase64sha256(var.package_path)` at plan time, so any apply needs the
  archive. It is never applied unverified. The build is deterministic (R71),
  so a disable from the deployed commit changes no code.
- **A-o4 — the gate also checks the ref.** "Manual dispatch only from `main`"
  is enforced by the environment's branch policy and by the trust policy's
  `ref` claim. The gate's `main()` refuses any other `GITHUB_REF` as a third,
  fail-closed barrier. This is outside the pure judgement, which stays exactly
  R89's rule.
- **A-o5 — `workspace_key_prefix=demo/workspaces` at init.** A27 (2026-12-19)
  anticipated that `terraform init` might list keys outside `demo/` (the
  default workspace prefix `env:/`), which the deploy role's `s3:prefix`
  condition refuses. It said increment 8 should move the prefix under `demo/`
  "rather than widening the policy". Setting it pre-emptively costs nothing,
  and keeps every listing under `demo/`.
- **A-o6 — plan to a file, then apply that plan.** The applied plan's
  `variables` (from `terraform show -json`) are what L5 and L4 compare the
  deployment with. Ceilings therefore have one source, the defaults in
  `infra/demo/variables.tf`, and the workflow does not repeat them. The plan
  file is deleted once read.
- **A-o7 — the smoke check's evidence comes from read-only calls already in
  R83:** `lambda get-function-url-config`, `get-policy`,
  `get-function-configuration` and `get-function-concurrency`;
  `dynamodb describe-table` and `describe-time-to-live`; `logs
  describe-log-groups`; plus `cloudfront create-invalidation` and `wait
  invalidation-completed` (GetInvalidation). No action outside R83's list is
  needed.
- **A-o8 — the region of the state bucket is `DEMO_AWS_REGION`.** The
  bootstrap's `aws_region` already says it "must equal the demo root's".
- **A-o9 — `mask-aws-account-id: true`** on the role step. Terraform's plan
  output prints ARNs, and in a public repository the run logs are public. This
  masks the account id in them. It is not a security control (an account id is
  not a secret), only hygiene.
- **A-o10 — runner `ubuntu-24.04`** (x86_64), pinned rather than
  `ubuntu-latest`, for the same platform reasoning as A24. `jq` and the AWS
  CLI v2 are on that image.
- **A-o11 — README scoping.** The pinned sentence must stay "present and
  true", and it was already loose (the Anthropic adapter checks
  `ANTHROPIC_API_KEY`). It now says the three variables are those read "to
  choose and configure a provider", names the adapter's check, and names
  `DRAFTSMITH_SESSIONS_TABLE` as the entry module's one extra.

## Flags

**(a) Where the spec meets GitHub or AWS documentation.** I could not reach
docs.aws.amazon.com or GitHub's documentation from the sandbox, so none of
these was re-checked here.

- Environment required reviewers are, to my knowledge, unavailable for
  **private** repositories on GitHub's free plan. On such a repository R89's
  gate fails every run, correctly. `docs/HOSTED.md` says to check the plan.
- With **Prevent self-review** on, the owner, as the only reviewer, could not
  approve their own dispatch. `docs/HOSTED.md` says to leave it off.

**(b) Not verified.**

- **Action SHAs**: read with `git ls-remote` from github.com. All four tags
  are lightweight, so the SHA is the commit. I fetched each pinned commit's
  `action.yml` from raw.githubusercontent.com and confirmed the inputs used:
  `persist-credentials`, `role-to-assume`, `aws-region`, `audience`,
  `role-session-name`, `role-duration-seconds`, `mask-aws-account-id`,
  `terraform_version`, `terraform_wrapper`. All four run on `node24`. I did not
  verify that GitHub-hosted runners in this account support `node24` actions.
- **GitHub "Get an environment" response shape and token permission (A27
  v).** `protection_rules[].type` values `required_reviewers`, `wait_timer`
  and `branch_policy`; `reviewers[].{type, reviewer}`; and
  `deployment_branch_policy` as `null` or `{protected_branches,
  custom_branch_policies}` are all from memory. So is the claim that
  `actions: read` lets `GITHUB_TOKEN` read the environment. If any is wrong the
  gate fails closed, and the first `print-oidc-subject` run would show it.
- **`ACTIONS_ID_TOKEN_REQUEST_URL` / `_TOKEN`** and the `{"value": <jwt>}`
  response come from memory of the OIDC token endpoint. If wrong, it fails
  closed with a fixed message.
- **Whether `terraform show -json <plan>` lists every root variable,
  defaults included, under `variables`.** If a default is missing, L5/L4 fail,
  because "missing evidence is a failure"; they never pass silently.
- **`workspace_key_prefix` containing a `/`** being accepted by the S3
  backend. If it is refused, `init` fails loudly.
- **CloudFront `X-Cache` values** (`Hit from cloudfront`, `RefreshHit from
  cloudfront`, `Miss from cloudfront`) and the HSTS value after the managed
  SecurityHeadersPolicy. The smoke check treats `Hit…` and `RefreshHit…` as
  hits, and accepts any single HSTS header with `max-age` of at least one year.
- **The status of an unsigned Function URL request**: assumed 403 (A27); L3
  asserts it.

**(c) Implemented, but possibly wrong.**

- The gate passes a branch policy of **protected branches** as well as one of
  selected branches, because R89 asks only for "not all branches".
  "Protected branches" does not by itself mean `main` only. The trust policy's
  `ref` condition and A-o4 still confine runs to `main`.
- The gate does not look at `can_admins_bypass`. An administrator can bypass
  the reviewer rule, and here the administrator is the owner, so this changes
  nothing for an attacker who does not already control the owner's account.
- The gate program sits in a YAML string, so neither CI's ruff nor its mypy
  sees it. I checked it by extracting it (above). The tester may want a guard
  that extracts and type-checks it.

**(d) Existing tests that blocked me.**

- `tests/test_r66_page_digest.py::…::test_r66_no_shipped_python_mentions_the_header`
  blocks T26 (see Summary).
- `tests/test_infra_package_ci_wiring.py` (`PACKAGE_COMMANDS`,
  `test_r73_the_command_is_the_steps`) and
  `tests/test_r68_r69_boundaries.py::…::test_r69_strict_mypy_covers_the_entry_module`
  leave no permitted place for a strict-mypy step on `smoke.py` in CI (see
  Summary). This is not a red test, only an unmet expectation that needs a
  ruling.

## How to run it

Offline, from the repository root (credentials unset):

```bash
env -u AWS_ACCESS_KEY_ID -u AWS_SECRET_ACCESS_KEY -u AWS_SESSION_TOKEN -u ANTHROPIC_API_KEY \
  python -m pytest -p no:cacheprovider -m 'not live_eval'
python -m ruff check . && python -m mypy
```

The workflow itself runs only on GitHub, dispatched by hand from `main` after
merge, and only once the owner has done steps 1–5 of `docs/HOSTED.md` ("First
deployment: the numbered procedure"). T28 (first deploy) and T29 (second
bootstrap application and second deploy) are those steps 6–9, with their logs
attached to the increment's test report (AC32, AC37).

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01B5czSz3uY2q2uiiJiCC3iT
