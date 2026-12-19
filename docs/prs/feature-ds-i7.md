# PR: draftsmith increment 7 — packaging and Terraform (R70–R85, R90–R92, T21–T24)

Branch: `feature/ds-i7` → `main`, stacked on `feature/ds-i6` (reviewed head `20c4770`)
Spec: `docs/specs/draftsmith-hosted-demo.md` (increment 7, as amended 2026-12-18)

## Summary

The deployable shape of the hosted demo, with nothing deployed. CI can now
build the exact archive the function would run and check it before anything
leaves the repository. Both Terraform roots exist and have CI checks that need
no credentials. The owner has a bootstrap to apply by hand. Nothing in this PR
touches an AWS account, and no file under `draftsmith/` changed.

New: `hosting/requirements.lock`, `hosting/build_package.py`,
`hosting/verify_package.py`, `infra/demo/`, `infra/bootstrap/` (with
`policies/*.json.tftpl`), the CI jobs `package` and `infra`. Changed:
`.github/workflows/ci.yml` (two jobs added, nothing else touched), `.gitignore`.

**Read this before the coverage table: what is missing, what is unverified, and
what was ruled on since this PR was first written.**

- **Terraform never ran.** The HashiCorp release host and the provider
  registry are blocked from the build sandbox. Nothing in either root has been
  through `fmt`, `init`, `validate` or `plan`. I checked it two other ways
  instead: `python-hcl2` parses every file, and a scratch approximation of
  `terraform fmt`'s indentation and alignment rules finds no difference. Both
  are weaker than the real tools.
- **The two `.terraform.lock.hcl` files are not committed** (R74, R80 (b)).
  A lock file holds provider hashes that only the registry can supply, and I
  will not invent them. Someone with registry access must run
  `terraform providers lock -platform=linux_amd64 -platform=darwin_arm64` in
  `infra/demo` and in `infra/bootstrap` and commit the two files. Until then
  the `infra` job fails at `init -lockfile=readonly`, as intended.
- **The `infra` job also fails until the tester's `infra/demo/tests/*.tftest.hcl`
  exist.** It refuses to pass with no test file or no `run` block.
- The `package` job's V4 conflict over `botocore/cacert.pem` was ruled on
  (A-n1, the PM's fifth set). V4 now exempts that one path, and only while
  its content is a certificate bundle with nothing else in it.
- The archive itself was built and verified here end to end, and passes all
  seven rules (exit 0). That includes V7, which ran the archive's handler on
  CPython 3.12 x86_64. Every rule was also shown failing on a deliberately
  broken archive.

## Requirements coverage

| Req | Where | Notes |
| --- | --- | --- |
| R70 | `hosting/requirements.lock` | 22 distributions, the closure of `draftsmith[hosted]` resolved by `uv pip compile` (uv 0.11.32) **for** CPython 3.12 / `x86_64-manylinux_2_17`, whatever machine runs it, with `--only-binary :all:` and `--generate-hashes` (182 hashes). It has no VCS, URL or path entry and no `anthropic`. The header comment is uv's own and records the exact command, including an `--exclude-newer 2026-12-19T00:00:00Z` cut-off so that the command regenerates this file exactly (A-n3). |
| R71 | `hosting/build_package.py::build`, `pip_install_command`, `package_entries`, `third_party_entries`, `write_archive` | pip runs `--require-hashes --no-deps --only-binary=:all: --platform manylinux2014_x86_64 --implementation cp --python-version 3.12 --no-compile --target …`. The working tree supplies `draftsmith/` (minus the two adapters and bytecode) and `lambda_handler.py` at the root. Deterministic: the second build was byte-identical. It writes `dist/draftsmith-lambda.zip` (3,496 files, 22.3 MB zipped, 36.5 MB unzipped). It omits pip's `bin/` launchers (A-n2), and refuses a dependency that would shadow `draftsmith/` or `lambda_handler.py`. |
| R72 | `hosting/verify_package.py` — `check_v1` … `check_v6`, `ca_bundle_problem`, `static_violations`, `check_v7`, `judge_v7`, `verify`, `main` | It shares no code with the builder. V1–V6 are pure functions over member names and bytes. V4 exempts exactly `botocore/cacert.pem`, judged on its content by `ca_bundle_problem`: ASCII; at least one `CERTIFICATE` block; every `-----BEGIN `/`-----END ` line a matching `CERTIFICATE` marker; no `PRIVATE KEY`; every block closed; nothing outside blocks but empty lines and `#` comments. V7 extracts the archive and runs `python -I -S -c V7_PROGRAM`, so the import path is the archive plus the standard library. It checks that `lambda_handler`, `draftsmith`, `pydantic_core` and `mangum` were all loaded from the archive, then judges the JSON report with the pure `judge_v7`. On any interpreter other than CPython 3.12 on x86_64 Linux, V7 **fails** and says why; it never skips. Exit status: 1 with one `Vn:` line per violation, 2 on a usage error. |
| R73 | `.github/workflows/ci.yml` job `package` | Blocking, Python 3.12 on `ubuntu-latest`. First `python -m mypy --strict hosting/build_package.py hosting/verify_package.py`, then the build, then the verifier on the file the build wrote. The job installs `mypy >= 1.10` (the `dev` extra's bound) for that step, because it installs nothing else. The guard is the tester's. |
| R74 | `infra/demo/versions.tf`, `variables.tf`, `main.tf`, `outputs.tf` | `required_version >= 1.11, < 2.0.0`, `hashicorp/aws ~> 6.0`, an empty `backend "s3" {}` (the init-time values are in a comment), and `default_tags` with `project = var.name_prefix`. Exactly the seven resources plus four managed-policy data sources. All twelve variables with R74's defaults and validations; the eight outputs. **Lock file not done** (see above). |
| R75 | `infra/demo/main.tf::aws_dynamodb_table.sessions` | `<prefix>-sessions`, hash key `session_id` (S) only, `PAY_PER_REQUEST`, `on_demand_throughput` from the two variables, TTL on `expires_at`, PITR off, deletion protection off. |
| R76 | `aws_lambda_function.demo`, `aws_cloudwatch_log_group.function` | `python3.12`, `x86_64`, `lambda_handler.handler`, `filename` and `source_code_hash` from `package_path`. `memory_size = 512` and `timeout = 10` are literals. Concurrency is `var.demo_enabled ? var.reserved_concurrency : 0`. The environment has one key. Logging is JSON at WARN/WARN into the log group, which the function references, so the group is created first. No layer, VPC, tracing or DLQ. |
| R77 | `aws_lambda_function_url.demo`, `aws_lambda_permission.cloudfront_invoke_url`, `…cloudfront_invoke_function`; `origin.origin_access_control_id = var.origin_access_control_id` | `AWS_IAM`, `BUFFERED`, no CORS. Two permissions, both for `cloudfront.amazonaws.com` with `source_arn` set to the distribution. The URL permission also sets `function_url_auth_type = "AWS_IAM"` (A-n7). No origin access control is declared in this root. Neither `NONE` nor `"*"` appears in it. |
| R78 | `aws_cloudfront_distribution.demo` + the four `data` sources | One origin (the Function URL host, `https-only`, `TLSv1.2`). Default behaviour: CachingDisabled, AllViewerExceptHostHeader, SecurityHeadersPolicy, seven methods, redirect-to-https, compress. `/static/*`: GET and HEAD with CachingOptimized and the same two policies. `PriceClass_100`, IPv6, `enabled = var.demo_enabled`, no logging. The default certificate and no alias unless `custom_domain` is set; then exactly that alias with `acm_certificate_arn`, `sni-only`, `TLSv1.2_2021`. `lifecycle.ignore_changes = [web_acl_id]`. |
| R79 | `infra/demo/variables.tf` | Whole-number ranges 1–10 and 1–100, retention in {1,3,5,7,14,30}, `nullable = false`. Memory and timeout are literals. The kill switch is `demo_enabled = false`. |
| R80 | (b) `ci.yml` job `infra` | (a), (c), (d) and the job guard are the tester's. The job first fails if any AWS credential variable is set. Then it runs `fmt -check -recursive infra`, `init -backend=false -lockfile=readonly` and `validate` for both roots, and `terraform test` in `infra/demo`. It fails if there is no test file, if there is no `run` block, or if fewer runs passed than `run` blocks are declared. Terraform is pinned to 1.12.2 (A-n10). |
| R81 | `infra/bootstrap/{versions,variables,main,iam,state,edge,billing,outputs}.tf`, `policies/*.json.tftpl`; `.gitignore` | The closed inventory: the OIDC provider (`count` on `create_oidc_provider`, with a `data` lookup otherwise), both roles and their inline policies, the state bucket and its four companion resources (versioning, SSE-S3, public-access block, TLS-only policy), the origin access control, the budget, and the conditional R90 and R91 resources. Variables and outputs are exactly R81's. `.gitignore` gains `.terraform/`, `*.tfstate*` and `*.tfvars`; the lock files are not ignored. **Lock file not done.** |
| R82 | `policies/deploy-trust.json.tftpl`; `variables.tf::github_oidc_subjects`; `aws_iam_role.deploy` | `sts:AssumeRoleWithWebIdentity` for the provider only, `StringEquals` on `aud`, `sub` (the whole list) and `ref = refs/heads/main`; no `StringLike` anywhere. The variable has no default; validation requires a non-empty list, each element beginning `repo:` and containing no `*` or `?`. `max_session_duration = 3600`. |
| R83 | `policies/deploy-role.json.tftpl` | Every action in R83's list and nothing else: 64 actions before pinning, 63 after (plus the two ACM reads with a custom hostname). Each statement names the demo's own ARN — function, table, log group, execution role, state prefix, origin access control, certificate — except the four R83 marks unscoped (`GetCallerIdentity`, `DescribeLogGroups`, the six managed-policy reads). Policy size is 3.5–3.9 KB, under the 10,240-byte inline limit. A-n4, A-n5, A-n6. |
| R84 | `policies/execution-role.json.tftpl`; `aws_iam_role.execution` | Trusted by `lambda.amazonaws.com` only (inline `jsonencode`, because R81 names three templates). Exactly `dynamodb:GetItem/UpdateItem/DeleteItem` on the table ARN and `logs:CreateLogStream/PutLogEvents` on `log-group:/aws/lambda/<prefix>:*`. |
| R85 | `infra/bootstrap/billing.tf::aws_budgets_budget.demo` | Named `<prefix>`, `COST`, `MONTHLY`, `limit_amount` from `demo_budget_amount` (a number with no default, which must be > 0). `cost_filter` is `TagKeyValue` = `user:project$<prefix>`, built with `join("$", …)` so HCL cannot read the `$` as interpolation. Three notifications: 50 % ACTUAL, 100 % ACTUAL, 100 % FORECASTED. `budget_alert_email` has no default. |
| R90 | `infra/bootstrap/edge.tf`; `variables.tf::custom_domain`, `route53_zone_name`, `distribution_id` | Everything has `count` 0 when `custom_domain` is empty. The validation rejects a domain given without a zone, the zone apex, and a name outside the zone. `data.aws_route53_zone.demo` takes a public zone by name and has a postcondition, with no fallback. `aws_acm_certificate.demo` on the us-east-1 alias covers exactly `custom_domain`, validated by DNS, with no SAN. `aws_route53_record.certificate_validation`, then `aws_acm_certificate_validation.demo` waits for issuance. On the second application, `data.aws_cloudfront_distribution.demo` carries postconditions on the tag and the alias, followed by the `alias_a` and `alias_aaaa` records. Every `aws_route53_record` has `allow_overwrite = false`. |
| R91 | both roots' `provider "aws"` `default_tags`; `billing.tf::aws_ce_cost_allocation_tag.project` | `project = var.name_prefix` on both providers of the bootstrap and on the demo's provider. Activation (`status = "Active"`) happens only when `distribution_id` is set. |
| R92 | `iam.tf` locals `deploy_policy_template`, `deploy_policy_dropped_sids`, `deploy_policy` | Before pinning: `CreateTaggedDistribution` (CreateDistribution on `distribution/*`, `aws:RequestTag/project`) and `TaggedDemoDistribution` (nine actions on `distribution/*`, `aws:ResourceTag/project`). After pinning, the create statement is dropped and the distribution resource is `distribution/<distribution_id>`, with the tag condition kept. A-n4. |

## Assumptions (flagged)

- **A-n1 (V4 against the archive R71 builds)** — *ruled 2026-12-19 (fifth
  set): exempt exactly `botocore/cacert.pem`, checked on its content; see the
  R72 row. The original flag follows.* V4 forbids `*.pem`, and
  `botocore/cacert.pem` (126 CA certificates, no private key) is in every
  archive the lock produces. botocore uses that file for TLS whenever
  `certifi` is absent (`botocore/httpsession.py`, `DEFAULT_CA_BUNDLE`), and
  `certifi` is not in the closure. Dropping the file would therefore break
  the function's TLS to DynamoDB. The verifier reports `V4: PEM file:
  botocore/cacert.pem` and the `package` job is red. Options, each one line:
  1. Exempt exactly `botocore/cacert.pem`.
  2. Exempt PEM files that contain only `CERTIFICATE` blocks.
  3. Leave V4 as it is and accept that the job is red, which blocks merge.

  I recommend option 1: it stays pinned to one dependency's known file, and a
  key anywhere else still fails.
- **A-n2 (which V4 patterns apply where)** — *ruled 2026-12-19: now the
  requirement*: the tree names (`tests/`,
  `tests_browser/`, `tests_dynamodb/`, `docs/`, `infra/`) are matched at the
  archive root, where the repository's own trees would land. Read literally
  as "anywhere", they reject `boto3/docs/` and `botocore/docs/`, which are code
  that `boto3` and `botocore` import, so no archive R71 can build would pass.
  `.git*`, `.env*`, `*.pem`, `*.tfstate*` and `*.tfvars` are matched against
  every member, wherever it is.
- **A-n3 (the lock)**: uv was chosen over pip-tools because it resolves for a
  named platform rather than for the machine it runs on. `--exclude-newer`
  makes the recorded command reproduce this file; a refresh moves the date.
  The closure includes `uvicorn`, `click` and `h11`, because `uvicorn` is a
  base dependency of `draftsmith` and R70 asks for the closure. The function
  never imports them.
- **A-n4 (two renderings from one template)**: R81 wants templates that are
  valid JSON once their placeholders are replaced. Terraform's `%{ if }`
  directives would break that, so the deploy template contains every
  statement and has only identifier placeholders, all inside JSON strings.
  `iam.tf` drops statements by `Sid`: `CreateTaggedDistribution` when
  `distribution_id` is set, and `DemoCertificateRead` when there is no custom
  hostname. The distribution resource is
  `distribution/${distribution_id}`, rendered with `*` before pinning.
  Rendering is therefore: substitute, then drop those Sids. The trust
  template's `${github_oidc_subjects}` is the one placeholder outside a
  string; it takes a JSON array.
- **A-n5 (the state prefix)**: `s3:ListBucket` is conditioned
  `StringLike s3:prefix ["demo/", "demo/*"]`, as R83 says. Whether
  `terraform init` also lists the workspace prefix (`env:/`) and fails under
  that condition is not verified. If it does, increment 8's init can pass
  `-backend-config="workspace_key_prefix=demo/env"`, which keeps every listing
  inside `demo/` without widening the policy.
- **A-n6 (the log group's two ARN forms)**: the deploy role's log-group
  statement names `log-group:/aws/lambda/<prefix>` and
  `…/aws/lambda/<prefix>:*`. Some CloudWatch Logs actions are authorized
  against the `:*` form. Both name only the demo's group and its streams.
- **A-n7 (the two Lambda permissions)**: the `InvokeFunctionUrl` permission
  sets `function_url_auth_type = "AWS_IAM"`. The `InvokeFunction` one is
  exactly what R77 lists (principal and source ARN). It does not use the
  newer "invoked via function URL" condition, because the spec does not ask
  for it and I could not check the provider's argument name.
- **A-n8 (the distribution lookup)**: the bootstrap's second application
  requires the looked-up distribution to carry the `project` tag whenever
  `distribution_id` is set, not only when a hostname is configured, so a
  wrong id cannot pin the deploy role to someone else's distribution. The
  alias postcondition applies only with a custom hostname.
- **A-n9 (identifier formats)**: `origin_access_control_id` and
  `distribution_id` are validated as `^[A-Z0-9]{1,64}$`. That is the shape of
  CloudFront ids as I know them, not as I checked them. A wrong pattern fails
  the plan loudly; it cannot pass silently.
- **A-n10 (versions not checked here)**: Terraform 1.12.2 in the `infra` job,
  `hashicorp/setup-terraform@v3` by tag (as `ci.yml`'s other jobs use; R86's
  SHA pins apply to `deploy.yml`), and the provider 6.x argument names. All
  are from memory, and any one of them that is wrong fails the job rather than
  passing it.
- **A-n11 (mypy scope)** — *ruled 2026-12-19*: `pyproject.toml` is
  unchanged, because an increment-6 test pins `[tool.mypy] files`. The
  `package` job type-checks the two scripts strictly in its own step before
  building (R73).
- **A-n12 (V7 platform)**: run on any interpreter but CPython 3.12 on x86_64
  Linux, V7 reports `V7: needs CPython 3.12 on x86_64 Linux …` and the
  verifier exits 1. There is no option to skip it.

## What the tester needs

**Verifier** — `hosting/verify_package.py`. `hosting/` is not a package;
import it the way `lambda_handler` is imported (`syspath_prepend`).

```python
check_v1(names) -> list[str]
check_v2(read: Callable[[str], bytes], names, source_root: Path) -> list[str]
check_v3(names) -> list[str]
check_v4(read: Callable[[str], bytes], names) -> list[str]
v4_reason(name) -> str | None                   ca_bundle_problem(data: bytes) -> str | None  # pure
check_v5(zip_bytes, members, *, max_zip_bytes=…, max_unzipped_bytes=…) -> list[str]
check_v6(read_header: Callable[[str], bytes], names) -> list[str]
v6_reason(name, header: bytes) -> str | None    elf_is_x86_64_linux(header) -> bool
static_violations(zip_path, source_root=REPO_ROOT, *, max_zip_bytes=…, max_unzipped_bytes=…)
check_v7(zip_path, source_root=REPO_ROOT)       judge_v7(report, root, expected_fonts)  # pure
verify(zip_path, source_root=REPO_ROOT)         main(argv) -> 0 | 1 | 2
```

Every message begins with its rule (`"V4: …"`). `Member(name, size)`,
`expected_package_files(source_root)`, `font_digests(source_root)`,
`V7_PROGRAM`, `HOSTED_POSTURE_ELEMENT`, `OMITTED_MODULES`,
`FORBIDDEN_ROOT_DIRS`, `EXEMPT_CA_BUNDLE`, `CERTIFICATE_BEGIN` / `CERTIFICATE_END`, `MAX_ZIP_BYTES` / `MAX_UNZIPPED_BYTES` (50 and 250 MiB)
and `ALLOWED_EXTENSION_TAGS` are public. The size limits are parameters, so an
"oversize" case needs no 250 MB file. `judge_v7` takes the subprocess's JSON
report, so every V7 judgement can be tested without an archive.

**Builder** — `hosting/build_package.py`: `pip_install_command(lock, target)`,
`package_entries(package_dir)`, `third_party_entries(target)`,
`check_no_collision(own, third_party)`, `zip_members`, `write_archive`, and
`build()`, which needs network access to PyPI. `BuildError`, `OMITTED_MODULES`
and the `PIP_*` constants are public.

**Lock**: 22 `name==version \` entries, each followed by `--hash=sha256:`
continuation lines, the format pip reads. One logical line per requirement.

**Policies**: rendered as in A-n4. These are the values the bootstrap
supplies, and every placeholder is an identifier:

- `deploy-role`: `partition, region, account_id, name_prefix, state_bucket,
  execution_role_arn, origin_access_control_id, certificate_arn,
  distribution_id`.
- `deploy-trust`: `oidc_provider_arn, github_oidc_subjects` (JSON array).
- `execution-role`: `partition, region, account_id, name_prefix`.

**Terraform test files** (`infra/demo/tests/`):

- `source_code_hash = filebase64sha256(var.package_path)` reads the file at
  plan time, so `package_path` must name a file that exists (a small fixture
  will do).
- The four `data` sources and the Function URL need mock values; the origin
  host is `trimsuffix(trimprefix(function_url, "https://"), "/")`.
- Which variable carries which validation:
  - The domain/certificate **pairing** rule is on `var.custom_domain`, so
    both "domain without certificate" and "certificate without domain" fail
    on `var.custom_domain`. The second case needs a well-formed us-east-1
    ARN to isolate it.
  - The **us-east-1** rule is on `var.acm_certificate_arn`.
- The `infra` job counts `run` blocks with `^run[[:space:]]+"`, at column 0
  as `fmt` writes them, and parses `N passed` from the summary line.

**Offline scans**:

- The bootstrap's TLS-only bucket policy has `Principal = "*"` on a **Deny**,
  and `Action = "s3:*"`. The R77 forbidden-string scan must be scoped to
  `infra/demo` as R77 says, and the R83 wildcard rule applies to the deploy
  policy only.
- The R81 inventory as declared: `aws_iam_openid_connect_provider.github`,
  `aws_iam_role.deploy`, `aws_iam_role_policy.deploy`,
  `aws_iam_role.execution`, `aws_iam_role_policy.execution`,
  `aws_s3_bucket.state`, `aws_s3_bucket_versioning.state`,
  `aws_s3_bucket_server_side_encryption_configuration.state`,
  `aws_s3_bucket_public_access_block.state`, `aws_s3_bucket_policy.state`,
  `aws_cloudfront_origin_access_control.function`,
  `aws_acm_certificate.demo`, `aws_route53_record.certificate_validation`,
  `aws_acm_certificate_validation.demo`, `aws_route53_record.alias_a`,
  `aws_route53_record.alias_aaaa`, `aws_budgets_budget.demo`,
  `aws_ce_cost_allocation_tag.project`.
- Data sources: `aws_caller_identity.current`, `aws_partition.current`,
  `aws_iam_openid_connect_provider.github`, `aws_route53_zone.demo`,
  `aws_cloudfront_distribution.demo`.

**Bookkeeping**: the new scripts add no parametrized case, so the collected
count is unchanged (4,090 passed, 6 skipped, 4 deselected).

## Seams left for increment 8

- The interfaces frozen here are the archive path (`dist/draftsmith-lambda.zip`),
  the eight demo outputs and the five bootstrap outputs.
- The demo root's backend values are written out in `infra/demo/versions.tf`.
  See A-n5 for `workspace_key_prefix`.
- `aws_region` must be equal in both roots, because the deploy and execution
  policies name the function, table and log group by region. Each variable's
  description says so.

## How to run

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check .                     # clean
.venv/bin/python -m mypy                   # clean (strict, 38 files)
.venv/bin/python -m pytest -m "not live_eval"
# 4090 passed, 6 skipped, 4 deselected

# The archive (needs PyPI; V7 needs CPython 3.12 on x86_64 Linux)
python3.12 hosting/build_package.py
python3.12 hosting/verify_package.py dist/draftsmith-lambda.zip
# verify_package: V1-V7 hold   (exit 0)
python3 -m mypy --strict hosting/build_package.py hosting/verify_package.py

# Provider locks (registry access needed; not yet done)
(cd infra/demo && terraform providers lock -platform=linux_amd64 -platform=darwin_arm64)
(cd infra/bootstrap && terraform providers lock -platform=linux_amd64 -platform=darwin_arm64)
```

## Verified by hand

- **Build.** `python3.12 hosting/build_package.py` installed the 22 locked
  wheels and wrote 3,496 files (22,278,617 bytes). A second build was
  byte-identical (`sha256 9475db0e…`).
- **Verifier on the real archive, under 3.12.** `verify_package: V1-V7 hold`,
  exit 0. Under 3.11 and 3.13 the only line is V7 refusing the interpreter.
- **The V4 exemption** (scratch copies of the real archive):

  | Case | Result |
  | --- | --- |
  | `cacert.pem` with a `PRIVATE KEY` block appended | V4 (contains PRIVATE KEY) |
  | `cacert.pem` with a `BEGIN RSA PUBLIC KEY` block | V4 (not a CERTIFICATE marker) |
  | `cacert.pem` with stray text outside a block | V4 (text outside a block) |
  | `cacert.pem` with a non-ASCII comment | V4 (not ASCII) |
  | `cacert.pem` with no certificate block | V4 (no certificate block) |
  | `cacert.pem` with an unclosed block | V4 (block not closed) |
  | the valid bundle at `other/cacert.pem` | V4 (PEM file) |
  | the valid bundle at `botocore/data/cacert.pem` | V4 (PEM file) |
  | a certificates-only `botocore/extra.pem` | V4 (PEM file) |
  | control: `boto3/docs/x.py` added | passes, exit 0 |
  | control: root-level `docs/x.md` | V4 |
  | control: `pkg/.env` | V4 |
  | control: `pkg/.git/config` | V4 |

  Every failing case reports V4 and nothing else.
- **The mypy step.** The step's exact command passes on the scripts as
  committed. On a scratch copy with one function returning `int` where `str`
  is declared, and another left unannotated, it reports 5 errors and exits 1.
- **V7, run here on CPython 3.12.3 x86_64.**
  - The import path was the archive and the standard library only.
    `lambda_handler`, `draftsmith`, `pydantic_core` and `mangum` were all
    loaded from the archive.
  - `GET /` was 200 with the R50 element.
  - Both fonts were 200 with the working tree's SHA-256.
  - `POST /api/sessions` over a client that always raises was 503
    `store_unavailable`.
  - `import draftsmith.adapters.bedrock` raised `ModuleNotFoundError`.
  - Control: `judge_v7` given the same report with the banner changed
    returns `V7: GET / does not carry the R50 banner`.
- **Each rule failing.** These are scratch copies under `/tmp`, made from the
  real archive minus `botocore/cacert.pem`; that copy passes V1–V7 with exit 0.

  | Broken archive | Rules reported |
  | --- | --- |
  | `lambda_handler.py` removed | V1 (and V7) |
  | `draftsmith/__init__.py` removed | V1, V2, V7 |
  | a font removed | V2, V7 |
  | a font with one byte flipped | V2, V7 |
  | an extra file under `draftsmith/` | V2 |
  | bytecode under `draftsmith/` | V2 |
  | `adapters/bedrock.py` added | V2, V3, V7 (the import then succeeds) |
  | a compiled adapter added | V2, V3 |
  | a top-level `anthropic/` | V3 |
  | `.env` | V4 |
  | `draftsmith/.env.production` | V2, V4 |
  | `tests/x.py` | V4 |
  | `infra/demo/main.tf` | V4 |
  | `.git/config` | V4 |
  | a private-key `.pem` | V4 |
  | `terraform.tfstate.backup` | V4 |
  | a `.tfvars` file | V4 |
  | a 251 MiB member | V5 |
  | a 51 MiB incompressible member | V5 |
  | a `cpython-311` extension | V6 |
  | an aarch64 ELF named `abi3` | V6 |
  | a `.pyd` | V6 |
  | an untagged `.so` | V6 |
  | `mangum/` removed | V7 only |
  | the pydantic core `.so` removed | V7 only |

- **The `infra` job's steps, run against a stub `terraform`.** It passes with
  3 run blocks and 3 passed. It fails with no test files, with a test file
  with no `run` block, with 0 of 3 passed, with 2 of 3 passed (non-zero exit),
  with no summary line, and with 4 blocks across two files but 3 passed. The
  credential step fails when `AWS_ACCESS_KEY_ID` or `AWS_PROFILE` is set.
- **Policies, rendered in all four stages** (pinned or not × hostname or not)
  and held to R83, R84 and R92:
  - Every action is within R83 and none is forbidden.
  - Every distribution statement carries its tag condition, and the pinned
    renderings have no create and no wildcard distribution.
  - The ACM statement appears exactly when a hostname is configured.
  - The trust policy uses only `StringEquals`, on `aud`, `sub` and `ref`; the
    execution policy has exactly the five actions.
  - Each violating sample is rejected by the same check: an untagged
    `UpdateDistribution` on `*`, a pinned rendering with create, an added
    `route53:ChangeResourceRecordSets`, `iam:CreateRole` or `dynamodb:Scan`,
    and `*` on the Lambda statement.
- **No secret committed.** `grep -rE '[0-9]{12}|@[a-z]+\.'` over `infra/`,
  `hosting/*.py` and `.github/` finds nothing.
- **Suites, all unedited.** The offline suite gives 4,090 passed, 6 skipped,
  4 deselected on Python 3.11.18, 3.12.3 and 3.13.18. `tests_browser/` gives
  74 passed. ruff and mypy are clean.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01B5czSz3uY2q2uiiJiCC3iT
