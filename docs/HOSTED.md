# The hosted demo — operations

draftsmith runs in two ways. **Localhost mode** (`python -m draftsmith.web`) is
the tool the README describes: loopback only, sessions in memory, any
provider. **Hosted mode** is a public, unauthenticated portfolio demo on AWS
that runs the same application with the built-in demo model only. This
document is the operator's manual for hosted mode: what it is, how it is put
into the owner's AWS account, how it is deployed, stopped and restarted, what
it can cost, what it stores and logs, and what only a live deployment can
prove. The requirements are in
[`specs/draftsmith-hosted-demo.md`](specs/draftsmith-hosted-demo.md) (R47–R92);
identifiers such as R86 refer to it.

Two questions must be answered by the owner **before the first deploy**, and
are still open as this is written:

- **Q4 — the edge has no cost ceiling.** CloudFront bills every request and
  every byte it serves, and nothing in this deployment caps that (see
  [Cost and abuse ceilings](#cost-and-abuse-ceilings)). Accept it with the
  budget alarm and the kill switch, or plan to attach a WAF rate rule or a
  CloudFront flat-rate plan after the first deploy.
- **Q6 — the account's Lambda concurrency quota.** The demo reserves five
  concurrent executions out of the pool the owner's other functions share;
  see step 1 of [the procedure](#first-deployment-the-numbered-procedure).

## Architecture

```
visitor ── HTTPS ──▶ CloudFront distribution  (the only way in)
                      │  /static/*  : cached at the edge (Managed-CachingOptimized)
                      │  everything else: never cached (Managed-CachingDisabled)
                      │  signs every request with the origin access control (SigV4)
                      ▼
                     Lambda Function URL       authorization AWS_IAM: refuses unsigned requests
                      ▼
                     Lambda function           python3.12, x86_64, 512 MB, 10 s, reserved concurrency 5
                      │  hosting/lambda_handler.py → Mangum → create_hosted_app (demo model only)
                      ▼
                     DynamoDB table            one item per session, TTL on expires_at,
                                               on-demand with max 50 reads / 25 writes per second
```

- **One function, one table, one distribution.** The function runs the same
  FastAPI app as localhost mode, built by `create_hosted_app` (R47): it
  constructs the demo model itself and has no way to be handed another (R48),
  refuses to start if the environment names a provider, a model or an API key
  (R49), ships without the provider adapters (R71, R72 V3), and its role has
  no model permission (R84).
- **CloudFront is the only principal that can invoke the function** (R77).
  The Function URL requires IAM authorization; its resource policy admits only
  `cloudfront.amazonaws.com` acting for this one distribution. Because Lambda
  does not accept unsigned payloads, the page sends the SHA-256 of every POST
  body in `x-amz-content-sha256` (R66); so does the smoke check.
- **Sessions live in DynamoDB** (R54–R60) with optimistic conditional writes
  instead of the in-process lock, so any execution environment can serve any
  request. Deliverables are re-rendered on every download (R62); no bytes are
  stored.
- **Infrastructure is two Terraform roots.** `infra/demo` holds the seven
  resources above and is applied only by the deploy workflow.
  `infra/bootstrap` holds everything that grants a permission, issues a
  certificate or changes DNS, and is applied only by the owner, by hand.
- **Deploys run from GitHub Actions** (`.github/workflows/deploy.yml`) through
  OIDC — no stored AWS key exists anywhere — and every run waits for the
  owner's approval (R89).

The demo shares the owner's existing AWS account, beside other distributions,
other functions and the Route 53 zone for the owner's domain. Everything it
creates is named `draftsmith-demo…` (the `name_prefix`) or tagged
`project=draftsmith-demo`, an apply that collides with an existing name fails
rather than adopting it, and DNS records are never overwritten.

## The two Terraform roots and their variables

### `infra/bootstrap` — applied by the owner, by hand, twice

| variable | default | meaning |
| --- | --- | --- |
| `aws_region` | `us-east-1` | Region of the state bucket and of the demo's resources; must equal the demo root's `aws_region` and the environment variable `DEMO_AWS_REGION`. |
| `name_prefix` | `draftsmith-demo` | Prefix of every name and value of the `project` cost tag; must equal the demo root's. The workflow always uses the default. |
| `create_oidc_provider` | `true` | Create GitHub's OIDC provider. An account holds at most one; if `aws iam list-open-id-connect-providers` already lists `token.actions.githubusercontent.com`, set `false` and it is looked up instead. |
| `github_oidc_subjects` | none (required) | The exact OIDC subject of this repository's jobs in the `hosted-demo` environment, printed by the workflow's `print-oidc-subject` action. No wildcards. |
| `custom_domain` | `""` | Optional hostname for the demo, e.g. `draftsmith.treyfletcher.com`; a strict subdomain of `route53_zone_name`. |
| `route53_zone_name` | `""` | Name of the public Route 53 zone in this account that holds `custom_domain`. |
| `distribution_id` | `""` | Empty at the first application; the demo root's `distribution_id` output at the second. |
| `demo_budget_amount` | none (required) | Monthly amount of the demo's tag-filtered budget, in USD. Never committed. |
| `budget_alert_email` | none (required) | Address the demo budget notifies. Never committed. |

Outputs: `deploy_role_arn`, `execution_role_arn`, `state_bucket`,
`origin_access_control_id`, `acm_certificate_arn` (empty without a custom
hostname).

### `infra/demo` — applied by the deploy workflow only

| variable | default | set by the workflow from |
| --- | --- | --- |
| `aws_region` | `us-east-1` | `DEMO_AWS_REGION` |
| `name_prefix` | `draftsmith-demo` | — (default) |
| `package_path` | none (required) | the archive the run built and verified, `dist/draftsmith-lambda.zip` |
| `execution_role_arn` | none (required) | `DEMO_EXECUTION_ROLE_ARN` |
| `origin_access_control_id` | none (required) | `DEMO_ORIGIN_ACCESS_CONTROL_ID` |
| `reserved_concurrency` | `5` (whole number, 1–10) | — (default) |
| `max_read_request_units` | `50` (whole number, 1–100) | — (default) |
| `max_write_request_units` | `25` (whole number, 1–100) | — (default) |
| `log_retention_days` | `14` (1, 3, 5, 7, 14 or 30) | — (default) |
| `custom_domain` | `""` | `DEMO_CUSTOM_DOMAIN` |
| `acm_certificate_arn` | `""` (an ACM ARN in `us-east-1` when set) | `DEMO_ACM_CERTIFICATE_ARN` |
| `demo_enabled` | `true` | `true` for `deploy`, `false` for `disable` |

To change a ceiling, change its default in `infra/demo/variables.tf` through a
pull request; the validations refuse any value outside the ranges above, and
the smoke check compares the deployed value with what was applied (L5).

Outputs: `demo_url`, `distribution_id`, `distribution_arn`,
`distribution_domain_name`, `function_name`, `function_url`, `table_name`,
`log_group_name`.

### The `hosted-demo` environment's variables

The workflow reads exactly these seven, as **environment** variables of
`hosted-demo` (Settings → Environments → hosted-demo → Environment variables),
not as repository variables and never as secrets — they are identifiers. Each
is checked against the shape of its source before any of them is used, and the
run stops naming any that is missing or malformed.

| environment variable | required | value |
| --- | --- | --- |
| `DEMO_AWS_REGION` | yes | the bootstrap's `aws_region`, e.g. `us-east-1` |
| `DEMO_DEPLOY_ROLE_ARN` | yes | the bootstrap's `deploy_role_arn` output |
| `DEMO_STATE_BUCKET` | yes | the bootstrap's `state_bucket` output |
| `DEMO_EXECUTION_ROLE_ARN` | yes | the bootstrap's `execution_role_arn` output |
| `DEMO_ORIGIN_ACCESS_CONTROL_ID` | yes | the bootstrap's `origin_access_control_id` output |
| `DEMO_CUSTOM_DOMAIN` | no | the bootstrap's `custom_domain`, or unset |
| `DEMO_ACM_CERTIFICATE_ARN` | with `DEMO_CUSTOM_DOMAIN` | the bootstrap's `acm_certificate_arn` output, or unset |

## The `hosted-demo` environment

Every run of the deploy workflow — `deploy`, `disable` and
`print-oidc-subject` alike — runs in the GitHub environment `hosted-demo` and
must wait for the owner's approval (R89). That is enforced by repository
settings, so these steps are **mandatory**, and the workflow checks them: the
first step of every job reads the environment through the GitHub API and fails
the run unless it shows a required-reviewers rule naming at least one reviewer
and a deployment-branch policy other than "all branches". An environment that
cannot be read fails the run too.

1. Settings → Environments → **New environment**, named exactly `hosted-demo`.
2. **Required reviewers**: add yourself (the owner). Leave **Prevent
   self-review** off — you dispatch the runs and approve them, and with it on
   no one could approve.
3. **Deployment branches and tags**: choose **Selected branches and tags** and
   add the branch rule `main`, and nothing else.
4. Add the environment variables above once the bootstrap has produced them
   (step 5 of the procedure).

Required reviewers on an environment are available for public repositories,
but for private repositories only on some paid GitHub plans — check yours. If
the repository cannot have them, the gate fails every run — by design, since an
unprotected environment would let a run deploy unapproved.

The workflow is dispatched by hand from the Actions tab (**deploy** → **Run
workflow**, branch `main`), then approved on the run's page (**Review
deployments**). It has no push, pull-request or schedule trigger.

## First deployment: the numbered procedure

The order is fixed by the custom hostname (R90): bootstrap → first deploy →
bootstrap again → second deploy. Without a custom hostname the same order still
applies, because the second application pins the deploy role to the
distribution (R92). Between the first deploy and the second application you
activate the cost tag by hand (R91); Terraform never touches it.

**1. Prerequisites.**

- Administrator credentials for the account, the AWS CLI v2, and Terraform
  1.12.2: the `infra` job in `ci.yml` pins Terraform 1.12.2, and so do the
  `deploy` and `disable` jobs in `deploy.yml`. (v1's separate `terraform` job
  pins 1.9.8, for the rendered deliverable skeletons only; it has nothing to do
  with these roots.)
- **The account's Lambda concurrency quota (Q6).** AWS keeps 100 concurrent
  executions unreserved, and the demo reserves 5 more out of the pool shared
  with your other functions. Read the account's settings:

  ```bash
  aws lambda get-account-settings --region us-east-1 \
    --query 'AccountLimit.[ConcurrentExecutions,UnreservedConcurrentExecutions]'
  ```

  `UnreservedConcurrentExecutions` must be at least 105 (100 kept unreserved
  plus the demo's 5), or the first apply fails when it sets the reservation.
  The default quota is 1,000, but newer accounts can start lower; if yours is,
  ask AWS for an increase first.
- **Your account-wide budget.** This project does not manage it, and until the
  demo's cost tag is active it is the only budget that can see the demo's
  spend (see [Budgets and the cost tag](#budgets-and-the-cost-tag)). Make sure
  it exists before you deploy.
- **Is GitHub's OIDC provider already in the account?** Another repository of
  yours may have created it, and an account holds only one:

  ```bash
  aws iam list-open-id-connect-providers
  ```

  If the answer names `token.actions.githubusercontent.com`, set
  `create_oidc_provider = false` in step 4, or the first application stops when
  it tries to create a second.
- Q4 decided (above).
- The two provider lock files (`infra/demo/.terraform.lock.hcl`,
  `infra/bootstrap/.terraform.lock.hcl`) are committed; the CI `infra` job
  refuses to pass without them.

**2. Create the `hosted-demo` environment** with yourself as required reviewer
and `main` as its only deployment branch, exactly as in
[the section above](#the-hosted-demo-environment). This is not optional: the
workflow refuses to run without it.

**3. Obtain the OIDC subject.** Dispatch the workflow with
`action=print-oidc-subject` from `main` and approve it. The job requests an
OIDC token for the audience `sts.amazonaws.com`, prints its `sub` claim and
nothing else, and assumes no role. Copy the line
`OIDC subject (github_oidc_subjects): …` — it ends `:environment:hosted-demo`
and, depending on when the repository was created, either names the
repository as `owner/name` or embeds GitHub's immutable owner and repository
ids. Use it verbatim.

**4. Apply the bootstrap — first application.** Keep the bootstrap's state and
its variables file out of the repository: work in a private copy of the root,
so that nothing you create sits in the working tree (the offline tests refuse
any file in a Terraform root that is not a `.tf` file).

```bash
mkdir -p ~/draftsmith-bootstrap
cp -R infra/bootstrap/. ~/draftsmith-bootstrap/
cd ~/draftsmith-bootstrap
cat > owner.tfvars <<'EOF'
github_oidc_subjects = ["<the subject from step 3>"]
demo_budget_amount   = <amount in USD per month>
budget_alert_email   = "<your address>"
# create_oidc_provider = false        # if the account already has GitHub's provider
# custom_domain        = "draftsmith.treyfletcher.com"   # optional
# route53_zone_name    = "treyfletcher.com"              # with custom_domain
EOF
terraform init
terraform apply -var-file=owner.tfvars
terraform output
```

A suggested starting value for `demo_budget_amount` is 5 USD a month — a
suggestion only; the amount is yours to choose. With your own administrator
credentials this creates: the OIDC provider (or looks it up), the deploy role
`draftsmith-demo-deploy` and the execution role `draftsmith-demo-exec` with
their inline policies, the state bucket `draftsmith-demo-tfstate-<account
id>`, the origin access control, the demo budget, and — with a custom
hostname — the ACM certificate in `us-east-1` and its DNS validation record,
waiting until the certificate is issued. If `route53_zone_name` names no public
hosted zone in the account, the plan fails before anything is created. The
deploy policy is in its first stage: it may create a distribution only if the
request carries the `project` tag, and act only on distributions that carry it.

**Keep this directory, and back it up.** `terraform.tfstate` in it is the only
record of what the bootstrap owns; without it the second application would try
to create everything again.

**5. Set the environment's variables** from the outputs: `DEMO_AWS_REGION`,
`DEMO_DEPLOY_ROLE_ARN`, `DEMO_STATE_BUCKET`, `DEMO_EXECUTION_ROLE_ARN`,
`DEMO_ORIGIN_ACCESS_CONTROL_ID`, and with a custom hostname
`DEMO_CUSTOM_DOMAIN` and `DEMO_ACM_CERTIFICATE_ARN`.

**6. First deploy.** Dispatch `action=deploy` from `main` — with
`custom_domain_dns_pending=true` if you configured a custom hostname, because
its DNS does not point at the distribution yet — and approve it. The run
builds and verifies the archive, applies `infra/demo`, invalidates
`/static/*`, and runs the live smoke check, L1–L6, against the distribution's
own domain. With `custom_domain_dns_pending=true` the smoke output's first line
says the custom hostname was **not** checked. Note the `distribution_id` from
the apply's outputs. Attach the run's log to the increment's test report
(AC32).

*If the first deploy's distribution create is refused* (an authorization
error on `CreateDistribution`, `CreateDistributionWithTags` or `TagResource`):
this is likely, and it fails safe. The deploy policy's
`TagDistributionOnCreate` statement grants nothing, because the condition key
it relies on, `cloudfront:CreateAction`, does not exist; if CloudFront
authorizes the tags of a create through `TagResource`, as published mappings of
the call say it does, the role cannot create a tagged distribution (R92, S56). **Never widen the deploy role to get past
it.** Do one of these instead:

- **Create the distribution once, with your own administrator credentials.** A
  refused create leaves no distribution behind: the tags travel in the same
  request. It does leave the table, the log group, the function and its URL,
  recorded in the state, and nobody can invoke the function yet, because its
  two permissions are created after the distribution. Set up a private copy as
  in [Running `infra/demo` yourself](#running-infrademo-yourself), then:

  ```bash
  terraform apply -var-file=demo.tfvars -target=aws_cloudfront_distribution.demo
  ```

  Read the plan before you type `yes`: it must create one distribution and
  destroy nothing. `-target` leaves the permissions out, so CloudFront cannot
  reach the function until the workflow has deployed an archive it verified.
  Then dispatch `deploy` again. The distribution was created with the
  `project=draftsmith-demo` tag and is in the state, so every deploy-role
  statement applies to it through `aws:ResourceTag`.
- **If a distribution of the demo exists that the state does not hold** (its
  comment is `draftsmith hosted demo (draftsmith-demo)`; check that before
  anything else), tag it and import it. The tag alone is not enough: the next
  deploy would not know the distribution and would try to create a second one.

  ```bash
  aws cloudfront tag-resource \
    --resource "arn:aws:cloudfront::<account id>:distribution/<its id>" \
    --tags 'Items=[{Key=project,Value=draftsmith-demo}]'
  terraform import -var-file=demo.tfvars aws_cloudfront_distribution.demo <its id>
  ```

- **Or ask for a new ruling** from the PM, quoting the actual error message.

**7. Activate the cost tag, by hand.** The first deploy put
`project=draftsmith-demo` on the demo's resources. Billing offers a new tag key
for activation only up to 24 hours after it first appears on a resource, so
this may have to wait a day. With your own credentials:

```bash
aws ce update-cost-allocation-tags-status   --cost-allocation-tags-status TagKey=project,Status=Active
aws ce list-cost-allocation-tags --tag-keys project
```

The second command must list the key `project` with `"Status": "Active"`. If
the first one is refused because Billing does not know the key yet, wait and
run both again. If the key is already active (other cost reports in the
account may use it), the first command changes nothing. Activation is an
account-wide Billing setting, which is why neither Terraform root manages it:
a Terraform-managed activation would be switched off whenever its resource was
destroyed (S52). See [Budgets and the cost tag](#budgets-and-the-cost-tag).

**8. Apply the bootstrap — second application.** In the same private copy.
Record the distribution's id **in `owner.tfvars`**, not on the command line: an
apply that omits it later would un-pin the deploy role and delete the
hostname's DNS records, without asking for anything but the usual `yes`. If
`infra/bootstrap` changed on `main` since step 4, refresh the copy first, from
the repository root — the whole directory, because `policies/` holds the deploy
role's policy; your state and `owner.tfvars` are not overwritten:

```bash
cp -R infra/bootstrap/. ~/draftsmith-bootstrap/
```

Then:

```bash
cd ~/draftsmith-bootstrap
echo 'distribution_id = "<the distribution_id output>"' >> owner.tfvars
terraform init
terraform apply -var-file=owner.tfvars
```

It looks the distribution up and refuses to continue unless it carries the
`project=draftsmith-demo` tag (and, with a custom hostname, lists it among its
aliases), so a mistyped id cannot pin the deploy role to someone else's
distribution. Then it **points DNS** — with a custom hostname, the A and AAAA
alias records for it, never overwriting an existing record — and **pins the
deploy policy** to that one distribution's ARN with no `CreateDistribution`.
It does not activate, change or deactivate the cost tag.

**9. Second deploy.** Dispatch `action=deploy` with the default inputs and
approve it. This shows the pinned policy suffices for an ordinary deploy and,
with a custom hostname, runs L1, L2 and L6 again against
`https://<custom_domain>` with ordinary certificate verification (L7). Attach
the log to the test report (AC37).

**10. A day or two after activation: check the cost tag took effect** (see
[Budgets and the cost tag](#budgets-and-the-cost-tag)) and record the result
with AC37.

### What each bootstrap application needs and produces

| | first application | second application |
| --- | --- | --- |
| needs | `github_oidc_subjects`, `demo_budget_amount`, `budget_alert_email`; optionally `custom_domain` and `route53_zone_name` | the same, plus `distribution_id` from the first deploy, kept in `owner.tfvars` from then on |
| produces | OIDC provider, both roles, state bucket, origin access control, budget; with a hostname the certificate and its validation record | with a hostname the A and AAAA alias records; the deploy policy pinned to the distribution's ARN (the cost tag is activated by hand, step 7, not by Terraform) |
| deploy role may | create a distribution only with the `project` tag; act on tagged distributions | act on that one distribution only (tag condition kept); not create one |

Re-apply the bootstrap unpinned (the `distribution_id` line removed from
`owner.tfvars`) only if the distribution must ever be replaced; until you do,
any change that would replace it fails with an authorization error. Un-pinning
also deletes the A and AAAA records, so the hostname stops resolving until you
pin the new distribution.

### Running `infra/demo` yourself

The workflow is the only thing that applies this root in normal operation. Your
own administrator credentials are needed for it when the first distribution
create was refused (step 6), a killed run left the state locked, or you are
[tearing the demo down](#tearing-the-demo-down). Make sure no run of the
workflow is queued, waiting for approval or in progress. From the repository
root, at the commit the workflow last ran:

```bash
python3 hosting/build_package.py
ARCHIVE="$PWD/dist/draftsmith-lambda.zip"
mkdir -p ~/draftsmith-demo-root
cp -R infra/demo/. ~/draftsmith-demo-root/
cd ~/draftsmith-demo-root
cat > demo.tfvars <<EOF
aws_region               = "us-east-1"
package_path             = "$ARCHIVE"
execution_role_arn       = "<DEMO_EXECUTION_ROLE_ARN>"
origin_access_control_id = "<DEMO_ORIGIN_ACCESS_CONTROL_ID>"
# custom_domain          = "<DEMO_CUSTOM_DOMAIN>"        # both, if they are set
# acm_certificate_arn    = "<DEMO_ACM_CERTIFICATE_ARN>"
EOF
terraform init -lockfile=readonly \
  -backend-config="bucket=<DEMO_STATE_BUCKET>" \
  -backend-config="key=demo/terraform.tfstate" \
  -backend-config="workspace_key_prefix=demo/workspaces" \
  -backend-config="region=us-east-1" \
  -backend-config="use_lockfile=true" \
  -backend-config="encrypt=true"
terraform state list
```

Each `<DEMO_…>` is the value of that environment variable. The backend
settings are the workflow's own, so this is the same state: `terraform state
list` must show the demo's resources. If it shows nothing after a deploy, stop:
you are looking at another state, and an apply would try to build a second demo.

**A state left locked.** A run that was cancelled or timed out can leave its
lock behind, and later runs then stop with `Error acquiring the state lock` and
the lock's id. Once you are sure no run is in progress, release it from this
directory with `terraform force-unlock <lock id>`, and dispatch again.

## Deploy, disable, re-enable

| action | what it does |
| --- | --- |
| `deploy` | gate → variable check → build (R71) → verify, V0–V7 (R72) → assume the deploy role → `terraform init` and `apply` with `demo_enabled=true` → invalidate `/static/*` and wait → fetch the deployed configuration read-only → live smoke check (R87). |
| `disable` | gate → variable check → build and verify (the root hashes the archive at plan time) → assume the role → `apply` with `demo_enabled=false`. It runs from the head of `main`: if `main` has moved since the last deploy, it applies that code and configuration too, throttled to zero. |
| `print-oidc-subject` | gate → print the job's OIDC `sub` claim. No role. |

**Disable — the kill switch (R79).** `demo_enabled=false` sets the function's
reserved concurrency to 0, so every invocation is throttled before any code
runs, and disables the distribution. Everything else stays, including the
table and its sessions until their TTL. Wait until the run has finished:
GitHub keeps only one waiting run in the shared queue, so a run dispatched
after yours takes its place. To stop the demo at once, use the two commands
below.

**Re-enable.** Dispatch `action=deploy`. It applies `demo_enabled=true` and runs
the full smoke check.

**What a run's log shows.** On a public repository anyone can read it. It holds
no credential, token, session id or visitor text, but it does show the
deployment's identifiers: Terraform prints the resources' names, the
distribution's id and the Function URL (which refuses everyone but CloudFront),
and GitHub prints each step's environment. The account id is masked only from
the role step on; the steps before it print it inside the role ARNs and the
bucket name. An account id is not a secret, but do not expect it to be hidden.

**A failed smoke check** leaves the new version live and the run red; there is
no automatic rollback. Read the failing lines, then either disable the demo or
deploy a fix. A failure in L3 (origin lock) or L4 (provider lock) means a
safety property is not in force: disable first.

### Stopping the demo without the pipeline

Both of these run with your own administrator credentials, need no approval
and no GitHub, and take effect at once. They are the only path that bypasses
the approval gate (R89). **First cancel any `deploy` run that is in progress,
queued or waiting for approval**: all runs share one queue, and a deploy that
finishes after these commands turns the demo back on.

1. **Throttle the function to zero.**

   ```bash
   aws lambda put-function-concurrency --region us-east-1 \
     --function-name draftsmith-demo --reserved-concurrent-executions 0
   ```

2. **Disable the distribution.** CloudFront takes the whole configuration back
   with the version tag it was read at:

   ```bash
   DIST=<distribution_id>
   aws cloudfront get-distribution-config --id "$DIST" > dist.json
   jq '.DistributionConfig.Enabled = false | .DistributionConfig' dist.json > disabled.json
   aws cloudfront update-distribution --id "$DIST" \
     --if-match "$(jq -r .ETag dist.json)" --distribution-config file://disabled.json
   ```

The first stops all function and table cost within seconds; requests still
reach CloudFront, which answers them with an error and still bills them. The
second stops the edge as well, once the change has propagated (minutes).
The next `deploy` undoes both, so dispatch one only when you mean to restart.

## Tearing the demo down

`disable` and the two commands above stop the demo; they delete nothing. To
remove it for good, use your own administrator credentials and keep this order.
**DNS goes first**: a record that still points at a deleted distribution lets
someone else serve content from your hostname. Reject or cancel every run of
the workflow, and dispatch none, before you start.

1. **Remove the DNS records and the pinning.** Delete the `distribution_id`
   line from `owner.tfvars`, then:

   ```bash
   cd ~/draftsmith-bootstrap
   terraform apply -var-file=owner.tfvars
   ```

   The plan must destroy the two alias records at most (none without a custom
   hostname) and change only the deploy role's policy. Check that the hostname
   no longer resolves before you go on.
2. **Destroy the demo.** Set up the private copy in
   [Running `infra/demo` yourself](#running-infrademo-yourself), then:

   ```bash
   cd ~/draftsmith-demo-root
   terraform destroy -var-file=demo.tfvars
   ```

   The plan must name the root's seven resources and nothing else. Disabling
   and deleting the distribution takes several minutes. Every stored session
   goes with the table.
3. **Empty the state bucket.** Terraform refuses to delete a bucket that holds
   objects, and this one keeps every version. In the S3 console, open
   `draftsmith-demo-tfstate-<account id>` and choose **Empty**. Do this only
   after step 2 has finished: the bucket holds the only record of what the demo
   root owns.
4. **Destroy the bootstrap.** If the bootstrap created GitHub's OIDC provider
   and **any other repository** deploys to this account through it, make
   Terraform forget the provider first, or that repository's deploys stop:

   ```bash
   cd ~/draftsmith-bootstrap
   terraform state rm 'aws_iam_openid_connect_provider.github[0]'
   ```

   Then, reading the plan before you type `yes`:

   ```bash
   terraform destroy -var-file=owner.tfvars
   ```

   This removes both roles, the state bucket, the origin access control, the
   demo budget, and the certificate with its validation record. It does not
   touch the hosted zone.
5. **On GitHub**, delete the `hosted-demo` environment and its variables; the
   workflow's gate then fails every run.

The `project` cost-allocation tag stays active: it is an account-wide setting
other reports may use.

## Cost and abuse ceilings

The hard limits are structural (R79): each is a Terraform variable whose
validation refuses a value outside its range, and the function's memory and
timeout are literals. Figures below are for the defaults over a 31-day month
(2,678,400 seconds), in billable units — multiply by your region's current
prices for an amount.

| resource | cap (default) | monthly ceiling at the cap, in billable units |
| --- | --- | --- |
| Lambda concurrent executions | 5 (reserved concurrency; variable bounded 1–10) | — |
| Lambda duration | 5 executions × 10 s timeout, 512 MB | 13,392,000 s = 6,696,000 GB-seconds |
| Lambda invocations | 10 per second per unit of concurrency = 50/s | 133,920,000 requests |
| DynamoDB writes | 25 write request units/s (bounded 1–100) | 66,960,000 write request units |
| DynamoDB reads | 50 read request units/s (bounded 1–100) | 133,920,000 read request units |
| DynamoDB storage | at most 1 KB per write unit, kept until TTL deletion | at most 2.16 GB per day of deletion lag (25 KB/s × 86,400 s) |
| CloudWatch Logs | nothing on the success path; one fixed line per failed store call (at most two per request) or per contained crash | bounded by the invocation ceiling |
| **CloudFront requests and data transfer** | **none** | **unbounded — the residual with no ceiling** |

Requests beyond a cap are throttled by AWS before the application runs (the
function) or answered `503 store_unavailable` (the table): visitors see errors
and the bill stops growing — everywhere except at the edge. Three limits of
the design, stated rather than hidden:

- **No per-client limit.** One client can occupy all five executions and deny
  the demo to everyone else.
- **CloudFront is uncapped.** It bills every request and byte it serves. The
  cacheable responses are cached and all are small, but a sustained flood is
  paid for until you act. The budget alarm exists for this case; AWS refreshes
  budget data only a few times a day, so it can be up to about a day late. The
  remedy is the kill switch. Closing the gap needs a WAF rate rule or a
  CloudFront flat-rate plan, both owner decisions with their own costs (Q4);
  the distribution ignores changes to its web ACL association, so a later
  deploy should not remove one attached by hand. Whether the deploy role can
  still update the distribution then is unverified, so run a deploy straight
  after attaching one (S63).
- **The ceilings hold against visitors, not against whoever controls the
  deploy role** ([below](#what-the-deploy-role-can-do)).

Reserved concurrency also cuts the other way in a shared account: the demo's
five executions come out of the pool your other functions use, and a flood of
the demo can never take more than those five from them.

## Budgets and the cost tag

**The demo budget** (R85) is a monthly cost budget named `draftsmith-demo`, in
the bootstrap so the deploy role can neither delete nor raise it. It is
filtered by the cost allocation tag `project=draftsmith-demo` and notifies
`budget_alert_email` at 50 % and 100 % of actual spend and at 100 % of
forecast spend. Its amount is yours (5 USD a month is only a suggested
starting value) and is never committed. It is a detector, not a limit.

**The tag must be activated** before the budget sees anything (R91). Every
taggable resource of both roots carries `project = draftsmith-demo` through
provider default tags. Two waits apply: a new tag key becomes available for
activation in Billing up to **24 hours** after it is first applied to a
resource, and activation then takes up to **24 hours** more. Activation is not
retroactive. You activate it by hand after the first deploy (step 7 of the
procedure) and confirm it:

```bash
aws ce update-cost-allocation-tags-status \
  --cost-allocation-tags-status TagKey=project,Status=Active
aws ce list-cost-allocation-tags --tag-keys project   # must show Status Active
```

Neither Terraform root creates, changes or destroys the activation: it is an
account-wide setting other cost reports may rely on.

**Check that it took effect** a day or two after activation: in
Cost Explorer, group or filter by the tag key `project` and confirm the value
`draftsmith-demo` appears **with non-zero usage**. Until it does, the demo
budget reports nothing and cannot alarm — and a blind budget looks exactly like
a quiet one. Record the result with AC37.

**What the tag filter never sees:** charges incurred before activation;
charges AWS does not attribute to a tagged resource; the shared hosted zone and
its queries; anything you attach by hand without the tag (a WAF, a flat-rate
plan); taxes and support; and any resource whose tag has been removed or
changed — which the deploy role is able to do.

**Your account-wide budget** — which you keep, and which this project does not
manage — sees all of it. Until the tag check above has passed it is the only
control that can detect the demo's spend, and it remains the backstop for the
uncapped edge afterwards.

## What is stored, for how long, and what is logged

**Stored.** Only what a visitor types as interview answers, inside one
DynamoDB item per session: the session as JSON, a version number, the expiry
time and a "deliverables generated" flag (R57). At most three answers of at
most 4,000 characters each; the largest possible item is about 53 KB, a typical
one under 5 KB. No IP address, user agent, header, prompt, raw model payload or
deliverable bytes are stored. The page tells visitors not to enter confidential
information and that what they type is stored temporarily (R50).

**For how long.** A session expires one hour after its last write (at most six
writes, so about five hours at the very most). The app refuses to serve an
expired item at once; DynamoDB's TTL sweep deletes it physically, typically
within a few days. There are no backups (point-in-time recovery is off). Anyone
who holds a session's id can read it until it expires; ids are server-generated
UUID4s and are never logged.

**Logged.** On the success path, nothing (R65). The application emits only
three fixed warning or error lines — a failed store call, an invalid stored
item, and a contained crash with its status, class name and code locations —
never a request body, transcript text, session id, path, header or exception
message. The function's log level is `WARN` for both application and platform
records (R76); the log group `/aws/lambda/draftsmith-demo` keeps records for
14 days. There are no CloudFront or access logs: during an attack there is no
request-level record, only CloudWatch metrics.

## What the deploy role can do

The workflow assumes `draftsmith-demo-deploy` through OIDC; its trust policy
admits only a job of this repository, in the `hosted-demo` environment, on
`main` (R82), for at most one hour, and every such job waits for your approval.
Its permissions (R83, R92) are confined to the demo's own resources by name or
ARN, and the distribution by the `project` tag and — after the second
bootstrap application — by its ARN. Before pinning it may create a
distribution only if the distribution is born with the `project` tag and no
other tag key. It may change the tags of a distribution that already carries
the demo's tag, and can never add that tag to one that does not (R92).

**It can:** read and write the Terraform state under `demo/` in the state
bucket; create, update and delete the demo function `draftsmith-demo`; create
and update its Function URL **only with `AWS_IAM` authorization**, and add
resource-policy permissions to it **only for the CloudFront service
principal** (R83, S54); set its reserved concurrency; create,
update and delete the table `draftsmith-demo-sessions` and its TTL (but read
no item); create and delete the log group `/aws/lambda/draftsmith-demo` and
set its retention (but read no log event); pass the execution role to Lambda
and read it; read the origin access control and, with a custom hostname, the
certificate; read the metadata of the account's CloudFront cache,
origin-request and response-headers policies and the names of its log groups;
create (before pinning only),
update, delete, tag and invalidate the demo's distribution.

**It can also reserve the account's shared Lambda concurrency.** IAM cannot
bound the value `PutFunctionConcurrency` sets, so the role can reserve for the
demo's function anything up to the account's unreserved pool, leaving your
other functions starved of concurrency (S54). The `reserved_concurrency`
validation (1–10) binds Terraform, not the role; L5 reports a deployed value
outside 1–10.

**It cannot:** make the Function URL public (an auth type other than `AWS_IAM`
or a permission for any principal but CloudFront is refused); change any DNS record, the zone or the domain; request, import
or delete a certificate; create, change or delete any origin access control;
touch any other function, table, log group or distribution (once pinned, any
distribution but the demo's); invoke anything; create or modify any IAM
principal or policy, or pass any role but the execution role; read the table
or the logs without first deploying code; reach any S3 object outside the
state prefix; alter either budget; or call Bedrock or any service outside its
list.

One gap remains in the permission grant (R83): no condition key exposes the
source ARN on `AddPermission`, so the role could grant the CloudFront service
principal *without* this distribution's ARN, which another account's
distribution could then use. L3 checks the deployed policy on every deploy and
fails on exactly that.

**The residual, restated (the account is shared).** Whoever can push to `main`
**and** obtain your approval — in practice, whoever controls your GitHub
account — holds this role in the account that also runs your other workloads.
With it they can replace the function's code and so run arbitrary code with the
execution role (read, alter and exfiltrate every stored session, serve
arbitrary content from the demo's hostname, make outbound connections AWS will
attribute to your account); raise the function's concurrency, memory and
timeout and the table's maxima, removing the ceilings above and, because the
concurrency pool is shared, starving your other functions; delete the demo's
resources; remove or change the cost tag, blinding the demo budget (the
account-wide budget still sees the spend); and, before the second bootstrap
application only, create further tagged distributions. That is why the
pinning follows the first deploy as soon as the distribution exists, why the
approval gate is mandatory, and why the demo's hostname — a sibling of your
site — must never be trusted by cookies scoped to the parent domain. Abuse of
the demo is abuse from your account as a whole.

## Regenerating the locks

**The function's dependency lock**, `hosting/requirements.lock` (R70), is the
hash-pinned closure of `draftsmith[hosted]` for CPython 3.12 on manylinux
x86_64. Regenerate it with the command its header records, from the
repository root, moving `--exclude-newer` to the date you resolve on:

```bash
uv pip compile pyproject.toml --extra hosted --python-version 3.12 \
  --python-platform x86_64-manylinux_2_17 --only-binary :all: --generate-hashes \
  --exclude-newer <YYYY-MM-DD>T00:00:00Z --output-file hosting/requirements.lock
```

Then run `python hosting/build_package.py` and
`python hosting/verify_package.py dist/draftsmith-lambda.zip`; CI's `package`
job does the same on every pull request.

**The Terraform provider locks** (`.terraform.lock.hcl` in each root) are
generated, never hand-written, by someone with access to the Terraform
registry, with the Terraform version the `infra` job pins (1.12.2), in each
root:

```bash
terraform providers lock -platform=linux_amd64 -platform=darwin_arm64
```

`linux_amd64` is CI's and the deploy workflow's platform, `darwin_arm64` the
owner's machine for the bootstrap; add a platform rather than replace one. Do
it again whenever the provider constraint changes.

## What only the live check verifies

The offline suite, the browser tree, the DynamoDB Local job, the `package`
job and the `infra` job verify everything that can be verified without an AWS
account. These properties can only be shown by the smoke check against a real
deployment (R87; AC32, AC37):

- that CloudFront's signature is accepted and **unsigned direct requests to the
  Function URL are refused** with 403, and that the deployed resource policy
  has exactly the two CloudFront statements (L3);
- that POSTs carrying the signed-payload header are accepted, with and without
  a body (L1);
- that real Function URL events match the canned ones the offline suite uses
  (L1, L6);
- that the edge caches `/static/*` and nothing else (L2, with its control);
- that the real DynamoDB API accepts the store's expressions (L1);
- that TTL, the concurrency cap and the throughput maxima are in force as
  configured, and the function's environment and role are as built (L4, L5);
- with a custom hostname: that the zone was where you believed, the
  certificate was issued, CloudFront accepted the alias before DNS pointed at
  it, and the hostname serves the demo with a valid certificate (L7);
- that the pinned deploy policy and the tag conditions behave as R92 assumes
  (the second deploy succeeding), and that the cost tag, once activated by hand,
  is seen by Cost Explorer (step 10).

### Reading the smoke output

`hosting/smoke.py` prints one line per check — `PASS` or `FAIL`, the check,
the URL it ran against and, for a failure, every problem it found — and never a
session id, transcript text or response body. It exits non-zero naming every
failed check. When the run was dispatched with `custom_domain_dns_pending=true`
its first line says the custom hostname was not checked.

| check | what it asserts |
| --- | --- |
| L1 walkthrough | `GET /` shows the hosted banner and not the localhost one; create, three answers, choose, generate and three downloads succeed with the pinned stage progression; `terraform.zip` unpacks to its three files; `architecture.md` carries the demo disclosure. |
| L2 never cached | every non-static response is `no-store` and not an edge hit; `architecture.md` is 409 before generation and 200 after; each new stage is visible at once. Control: a repeated `/static/styles.css` becomes an edge hit within five tries, or the check fails. |
| L3 origin lock | unsigned direct GET and POST to the Function URL are 403; its auth type is `AWS_IAM`; its policy is exactly two statements for CloudFront with this distribution's ARN. |
| L4 provider lock | the function's environment is exactly `DRAFTSMITH_SESSIONS_TABLE`; its role is the bootstrap's execution role. |
| L5 ceilings | reserved concurrency (1–10), the table's two maxima, TTL on `expires_at` and the log retention equal what was applied. |
| L6 assets and headers | both fonts have the repository files' SHA-256; every response carries the CSP byte for byte, `nosniff` and HSTS. |
| L7 custom hostname | L1, L2 and L6 again against `https://<custom_domain>`, failing if the name does not resolve or the certificate does not validate. |
