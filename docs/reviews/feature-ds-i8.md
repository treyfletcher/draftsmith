# Review: `feature/ds-i8` — deploy pipeline, live smoke check, runbook (R86–R89, T25–T27, AC30, AC31, AC33, AC35)

Reviewer: pr-reviewer-agent
Date: 2026-12-21
Diff reviewed: `git diff 45f935c...b8e2327` (16 files, +8,307 / −26, 490 new tests).
Final state at the branch head: **5,881 collected; 5,871 passed, 6 skipped, 4 deselected** on Python 3.11, 3.12 and 3.13 · browser 74 passed · `ruff check .` clean · `mypy` strict clean (41 files).

After merge the owner follows `docs/HOSTED.md` against an AWS account that
holds other resources and a live DNS zone. So most of the time went to three
questions: what can deploy without approval, whether the deploy role can do
what the workflow asks of it, and what happens to someone who types the
runbook's commands exactly as written.

## Verdict

**APPROVE WITH FIXES MADE.** One [BLOCKER], in the runbook, and five
[IMPROVE]s are fixed on the branch. No finding is open. Four spec flags
(S60–S63) are for the PM or the owner; none blocks the merge.

- **The workflow is sound.** I found no way to deploy without approval, from
  another branch, or with text from an input reaching a shell. It is unchanged
  by this review.
- **The deploy role covers every call the workflow makes**, in all four
  renderings, except creating the distribution. That one is likely to be
  refused on the first deploy (S56, already ruled).
- **The runbook's remedy for that refusal did not work.** This is the blocker,
  because the owner is likely to need it on the first day.
- **The smoke check cannot exit 0 on a failure path.** I looked for one in
  every branch. Four odd answers ended it in a traceback instead of a named
  check.
- **The tests checked the order of commands, not what they say.** 17 of my 22
  mutants of `deploy.yml` passed the workflow, smoke and document tests.
  Now 2 do, and both are harmless (see I2).

> **Disclosure: I edited tests the tester wrote.**
> - `tests/test_r86_r89_deploy_workflow.py` (`9f44800`): `code_lines()` cut a
>   line at any `#`, quoted ones included, and so hid what followed. This is a
>   real defect; the fix makes the scan see more. No assertion changed.
> - `tests/test_r87_smoke.py` (`04b1fee`) and `tests/test_r88_hosted_doc.py`
>   (`4307d99`, `a241164`, `0312900`): additions only.
>
> **Correction.** The message of `5951d72` says "Seven edits passed the
> suite" and lists the swapped role among them. Seven was the count when I
> wrote it. The finished run gives 17 of 22, the swapped role included.

## Summary by tag

| Tag | Count | Items |
| --- | --- | --- |
| [BLOCKER] | 1 | the remedy for a refused first create cannot work ✅ `4307d99` |
| [IMPROVE] | 5 | step 8 un-pins later and copies a stale policy ✅ `a241164`; the workflow's arguments were untested ✅ `5951d72`; no teardown, and a stop that a running deploy undoes ✅ `0312900`; the smoke check could end in a traceback ✅ `04b1fee`; a quoted `#` hid options from the scan ✅ `9f44800` |
| [NIT] | 3 | gate program printed in every step's log; PR description's A-o9; an unused grant |
| [PRAISE] | 4 | the gate; plan-then-apply as evidence; BUG-16's closed set; jobs run rather than read |

---

## [BLOCKER]

### B1 ✅ The remedy for a refused first create cannot work — `docs/HOSTED.md`, step 6 (`4307d99`)

The Terraform provider creates the distribution with
`CreateDistributionWithTags`, and `iann0036/iam-dataset` maps that call to
`CreateDistribution` **and** `TagResource`. The role has no usable grant for
the second (S56). So a refusal on the first deploy is the likely case.

The runbook offered two ways out:

1. *Tag the distribution the failed run left, and dispatch again.* I read the
   provider at v6.75.0: create and tag are one call, so a refusal leaves
   nothing to tag. If a distribution did exist outside the state, tagging it
   would not tell Terraform about it. The next deploy would try to create a
   second one, and be refused again.
2. *Apply `infra/demo` once with your own credentials.* No backend settings,
   variables or commands were given. An `init` with the wrong key starts an
   empty state, and the apply then tries to build a second demo.

**Fix.** A new section, "Running `infra/demo` yourself", gives the commands on
the workflow's own state, in a private copy. The remedy is an apply with
`-target=aws_cloudfront_distribution.demo`. The function's permissions are not
in that target, so CloudFront cannot reach the function until the workflow
has deployed an archive it verified. The tagging path now includes the import.
The section also says how to release a lock that a killed run left. Tests hold
its backend settings and variables to `deploy.yml`, with 7 samples.

Verified by reading the provider and S3 backend source. I could not run
Terraform here.

## [IMPROVE]

### I1 ✅ Step 8 did not stay pinned, and could apply a stale policy — `docs/HOSTED.md`, step 8 (`a241164`)

- `distribution_id` was given only as `-var` on the command line. Any later
  `terraform apply -var-file=owner.tfvars` would un-pin the deploy role and
  destroy the hostname's A and AAAA records. The id now goes into
  `owner.tfvars`.
- "Refresh its `.tf` files" left `policies/*.tftpl` behind. Those files are the
  deploy role, and PR #11 changed them. The whole directory is copied now.
- The prerequisites now look for an existing GitHub OIDC provider, and step 4
  says to keep and back up the state file.

### I2 ✅ The workflow's arguments were untested — new `tests/test_r86_workflow_arguments.py` (`5951d72`)

The guards ran each job against stubs and checked the order of commands. These
edits, among others, passed:

- `disable` reading its state from another key, so the kill switch plans a
  second demo and leaves the first one running;
- `init` without `-lockfile=readonly`, or with `use_lockfile=false`;
- the deploy role passed as the execution role;
- an added step that uploads `infra/demo`, the plan file included, as a public
  artifact.

Every `terraform` and `aws` command of both jobs is now pinned whole, with the
actions used, the call behind each evidence file, and every line a run prints.
There are 14 samples. The two mutants that still pass are the runner's Python
version (V7 fails on any but 3.12) and leaving the plan file on a runner that
is then discarded.

### I3 ✅ No teardown, and a stop that did not hold — `docs/HOSTED.md` (`0312900`)

Nothing said how to remove the demo, and the obvious order is dangerous: a DNS
record left pointing at a deleted distribution can be claimed by someone else.
The new section fixes the order: DNS, demo, state bucket, bootstrap, GitHub
environment. It keeps the OIDC provider if other repositories use it.

Four statements were also wrong or incomplete:

- the direct stop commands are undone by a deploy already in progress, so that
  is cancelled first;
- `disable` "changes no code" is true only if `main` has not moved;
- the account id is masked only from the role step on, because GitHub prints
  the job's environment in the steps before it;
- the role may change tags on a distribution that already carries the demo's
  tag, not only while creating one.

### I4 ✅ The smoke check could end in a traceback — `hosting/smoke.py` (`04b1fee`)

R87 wants every failed check named. A stalled error body, corrupt data in
`terraform.zip`, `max-age=²` and a source ARN that is not a string each raised
out of `main()`. The run still failed. Each is now a named problem, and all
four new tests fail on the old code.

### I5 ✅ A quoted `#` hid options from the scan — `tests/test_r86_r89_deploy_workflow.py:139` (`9f44800`)

`echo "#"; export TF_CLI_ARGS_apply=-target=x` passed. The stub run could not
see it either, because it records arguments, not the environment.

## [NIT]

- `R89_GATE_PROGRAM` is workflow-level `env`, so GitHub prints it at the head
  of every step. It is harmless but makes the logs long.
- PR description, A-o9: "masks the account id" in the logs holds only after the
  role step (I3). The runbook now says so.
- `ExecutionRoleRead` (`iam:GetRole`) is granted but I found no call that uses
  it. It is read-only, on one role.

## [PRAISE]

- **The gate** runs before checkout, fails closed on everything it cannot
  read, follows no redirect, and is backed by the environment and the trust
  policy's `ref`.
- **Applying the saved plan and using its variables as evidence** gives the
  ceilings one source. Defaults do appear in that JSON: I checked
  `marshalPlanVariables` at Terraform v1.12.2.
- **BUG-16's closed set** is the right fix for a public log.
- **Running the jobs and failing every command in turn** is why no failure
  path in the workflow is masked.

---

## Workflow versus deploy role

Sources: the AWS provider at v6.75.0, Terraform's S3 backend at v1.12.2, and
the authorization reference copy in `iann0036/iam-dataset`. The test in
`5951d72` holds these actions against all four renderings. It checks that each
action is granted, not its conditions; those I read by hand.

| Call | Action | Before pinning | After |
| --- | --- | --- | --- |
| `init`, state and lock | `s3:ListBucket` on `demo/*`; `GetObject`, `PutObject`, `DeleteObject` | ✓ | ✓ |
| provider start | `sts:GetCallerIdentity` | ✓ | ✓ |
| table, TTL, backups status, tags | 8 `dynamodb:` actions | ✓ | ✓ |
| log group | 5 `logs:` actions | ✓ | ✓ |
| function, URL, permissions, concurrency | 16 `lambda:` actions, `iam:PassRole` | ✓ | ✓ |
| managed policies by name | 6 `cloudfront:` reads | ✓ | ✓ |
| **create the distribution** | `cloudfront:CreateDistribution` | ✓ | absent, by design |
| **tag it in the same call** | `cloudfront:TagResource` | **not covered (S56)** | not needed |
| read, update, wait | `GetDistribution`, `UpdateDistribution`, `ListTagsForResource` | ✓ | ✓ |
| invalidate and wait | `CreateInvalidation`, `GetInvalidation` | ✓ | ✓ |
| evidence reads | 4 `lambda:`, 2 `dynamodb:`, `logs:DescribeLogGroups` | ✓ | ✓ |

- `disable` uses a subset: `UpdateDistribution` and `PutFunctionConcurrency`.
- On the first deploy the state object does not exist, and `HeadObject` must
  answer 404, not 403. That needs `ListBucket`, here conditioned on
  `s3:prefix`. Terraform's own documentation publishes the same condition with
  the state key as its value, so I expect it to hold. I could not test it.
- `workspace_key_prefix=demo/workspaces` keeps `init`'s listing inside the
  prefix the role may list. Without it Terraform only logs a warning.

## Agreement with `main` after PR #11

I checked the runbook, workflow and smoke check against `infra/` and
`hosting/verify_package.py` as merged. Neither root manages the cost tag, and
the runbook says so. The role section matches the S53 and S54 statements,
apart from the tagging sentence fixed in I3. The workflow calls the verifier
the way its current `main()` expects. The one semantic conflict was step 8's
partial refresh (I1).

## Also checked

- All four action SHAs match their tags (`git ls-remote`).
- PyYAML and `tests/yaml_subset.py` give the same document for both workflow
  files. On 18 tricky inputs the reader either agreed, refused, or kept as
  text what YAML 1.1 reads as a boolean or null. The guards compare with
  `False` and exact strings, so that difference only makes them stricter. The
  one exception is a `<<` key, which PyYAML refused and the reader takes as an
  ordinary key; the closed key sets refuse it.
- `smoke.py`'s real transport, against a hosted app served over loopback HTTP:
  L1 and L6 pass, so the POSTs without a body are accepted.
- V7 runs the archive with a scrubbed environment, so it does not pass the
  job's OIDC request token on.

## Spec flags

- **S60** (PM) — R88 and R92 name "tagging the distribution the failed run
  left" as a remedy. It needs an import as well, and a refusal leaves no
  distribution. The runbook now says so; the spec text should follow.
- **S61** (PM) — R88 does not ask for a teardown procedure. I added one;
  please ratify it.
- **S62** (PM) — `id-token: write` covers the whole job, so any code the build
  or verify steps run could request a token and assume the role before the
  step that does so openly. The hash-locked, wheels-only build makes this
  unlikely. Closing it means building in a separate job without the
  permission, which R86 (b), (c) and (f) do not allow for.
- **S63** (owner, before attaching a WAF) — the runbook says a web ACL attached
  by hand survives later deploys. The provider sends the ACL back with every
  distribution update, and R83 forbids every `wafv2` action. I could not
  verify whether AWS then requires one. Test it with a deploy straight after
  attaching.

## Before the first deploy (owner)

1. Decide Q4 (no cost ceiling at the edge), and check Q6 (at least 105
   unreserved concurrent executions).
2. Look for an existing GitHub OIDC provider in the account.
3. Confirm the account-wide budget exists.
4. Expect the distribution create to be refused, and have "Running
   `infra/demo` yourself" ready.

## Out-of-scope observations

- `infra/bootstrap/variables.tf`: `distribution_id`'s description still names
  "the cost-tag activation", which S52 removed. T29 in the spec does too.
