# Review: `feature/ds-i7` — Lambda packaging and Terraform (R70–R85, R90–R92, T21–T24, AC27–AC29, AC34, AC36)

> **This review was done after merge.** PR #10 was merged by the owner
> (merge commit `eef4551`) before it was reviewed. This is the review it
> should have had. The verdict below is the one I would have given before
> merge. My fixes are on `review/ds-i7`, which starts from `eef4551` plus the
> PM's S49–S51 ruling (`eabd84b`), and will become a small follow-up PR.

Reviewer: pr-reviewer-agent
Date: 2026-12-21
Diff reviewed: `git diff eb5a0e8 df0134f` (44 files, +13,944 / −28, about 1,150 new tests). The four increment-6 review commits it carried were reviewed then; I read them here as context only.
Final state at the branch head: **5,295 collected; 5,285 passed, 6 skipped, 4 deselected** on Python 3.11, 3.12 and 3.13 · browser 74 passed · `ruff check .` clean · `mypy` strict clean (38 source files) · `python -m mypy --strict hosting/build_package.py hosting/verify_package.py` clean.

Nothing is deployed yet; the first deploy follows increment 8. This
increment decides what that deploy may do, so most of my time went to the
deploy role in a shared account, the ceilings and the kill switch, DNS and
the certificate, and the verifier, which is the last thing between the build
and Lambda. I also sampled the ~1,150 new tests, looking for checks that pass
whether or not the code is right.

## Verdict

**REQUEST CHANGES** (before merge). After my fixes, one [BLOCKER] is still
open, and it needs a PM decision.

- **Application and infrastructure code.** The Terraform is close to the spec
  everywhere I checked: every ARN format, every action name and the GitHub
  `ref` condition key match AWS's service authorization reference. I could
  not make the demo root create IAM, DNS or certificate resources. I could
  not get a `"*"` principal or an unauthenticated Function URL into the
  root. I could not set a ceiling outside its bounds with a variable.
- **Verifier — two [BLOCKER]s, both fixed.** These are the PM's S49 and S50
  rulings. Before the fix:
  - V0's verdict depended on which Python ran it. A Unicode Path extra field
    made 3.12 judge, and in V7 extract, a member under a different name from
    the one 3.11 judged.
  - An archive whose local header disagreed with its central directory ended
    the verifier in a traceback instead of a named rule line.
- **Bootstrap — one [BLOCKER], open.** It manages the cost-allocation tag in
  a way that switches the tag **off for the whole account** when the owner
  follows R92's own procedure: re-applying unpinned to replace the
  distribution. After that the demo budget sees nothing, without any
  warning. It is not fixed because every fix is a design choice the spec
  does not make (**S52**).
- **Two deploy-viability risks to settle before the first deploy.** Neither
  can be verified without AWS. Both fail closed: the deploy is refused, and
  nothing gets more access than it should. See **S53** and
  "Before the first deploy".

> **Disclosure: I edited a test the tester wrote.** One commit (`79ecc59`)
> edits `tests/test_r74_r92_absences.py`. It fixes a real defect in
> `root_file_problems`, which let both roots hold each other's directories,
> against S51. The edit narrows the allowed set and keeps every existing
> assertion. Below I show the two cases it let through. No other
> tester-written file was touched; every other test I added is in a new file.

## Summary by tag

| Tag | Count | Items |
| --- | --- | --- |
| [BLOCKER] | 3 | V0 verdict depends on the interpreter (S49) ✅; the verifier ends in a traceback, and misses local/central name mismatches and a file that is also a directory (S50) ✅; un-pinning deactivates the account's `project` cost-allocation tag (S52) — **open** |
| [IMPROVE] | 4 | AC28's 2026-12-21 samples were missing `README.md` ✅; `root_file_problems` allows each root the other's directory ✅; `CreateDistribution` takes no resource ARN, and tag-on-create may be refused (S53) — open, settle before the first deploy; the deploy role could make the Function URL public, a condition-key question for the owner (S54) — open |
| [NIT] | 4 | the builder's pip reads ambient pip configuration; `judge_v7` prefix test has no separator; the `package` job's mypy is unpinned; destroying the bootstrap deletes the account's GitHub OIDC provider |
| [PRAISE] | 5 | the rendering rule and its cross-check against `iam.tf`; an evaluator that refuses what it cannot follow; V7 fails rather than skips; the deploy policy's ARNs and the `ref` key are right; the record guard counts its records |

Four `review:` commits, one concern each, each with its own tests:

```
d321b09 review: V0 refuses a Unicode Path extra field, the same on 3.11-3.13 (S49)
b330480 review: V0 names a local/central name mismatch and a file that is a directory (S50)
bfb0c51 review: AC28's 2026-12-21 samples for R80 (e) (S51)
79ecc59 review: R80 (e) allows each root only its own directory (S51)
```

A fifth commit holds this document and its PR-comment version.

---

## [BLOCKER] findings

### B1 ✅ V0's verdict depended on the interpreter (S49) — `hosting/verify_package.py:195` (as merged)

**Issue.** On every interpreter, `check_v0` judged `orig_filename`, but V1–V6
judged `ZipInfo.filename`. From Python 3.12, `zipfile` replaces `filename`
with the name held in an Info-ZIP Unicode Path extra field (`0x7075`). 3.11
ignores that field. I reproduced it with the merged verifier: an archive
with one member stored as `pkg/a.py` whose field holds
`draftsmith/__init__.py`.

- **3.11:** V0 is clean. V2 reports nothing about the member.
- **3.12:** V0 is clean. V2 reports `not in the working tree:
  draftsmith/__init__.py`, and V7 goes on to extract the member **as
  `draftsmith/__init__.py`**.

CI builds and verifies on 3.12, so the deploy platform is the one that
follows the field.

**Fix (`d321b09`), as the PM ruled.**

- V0 walks the raw extra-field bytes as (id, length) records in both
  records, and refuses any `0x7075` field whatever name it holds. The
  central-directory record is read from `ZipInfo.extra`; the local header is
  read from the raw file at `header_offset`. The result is one V0 line
  naming the stored name.
- Every later rule now judges the stored name (`orig_filename` cut at a NUL,
  which is exactly 3.11's `filename`). Members are read by `ZipInfo`, not by
  name. Nothing after V0 reads `filename`.
- 3.12+ refuses to open an archive with a malformed `0x7075` payload (too
  short, or a CRC-matched name that is not UTF-8); 3.11 opens it. The
  verifier now refuses that archive on both, with the same single line. An
  archive whose central directory `zipfile` cannot read at all becomes a V0
  line instead of a traceback.

**Tests.** They are in `tests/test_r72_v0_raw_records.py`. CI runs them under
3.11 and 3.12 with identical assertions, and I ran them under 3.11, 3.12 and
3.13. They cover:

- the field in the local header, the central directory and both;
- six things the field can hold: another name, a traversal, the same name,
  an empty name, a package file, and a CRC that matches nothing;
- a premise test stating which `zipfile` behaviour the running interpreter
  has, so a green matrix shows that both behaviours give the same verdict;
- the field cannot hide a `.env` from V4;
- malformed payloads;
- the CLI exits 1 with no traceback;
- V7 refuses to extract;
- another extra field, as the passing control.

**Mutants killed:**

- local-header walk removed: 6 failures;
- central walk removed: 7;
- 3.11 parity check removed: 2 on 3.11;
- `member_name` reverted to `filename`: 3 on 3.12/3.13;
- V7's V0 gate removed: 2.

### B2 ✅ The verifier ended in a traceback; V0 missed name mismatches and file/directory clashes (S50) — `hosting/verify_package.py:477-482` (as merged)

**Issue.** I reproduced this with the merged verifier on 3.11 and 3.12. I
changed the local-header name of `botocore/cacert.pem` to
`botocore/cacert.PEM`, leaving the central directory unchanged. The run
ends in:

```
zipfile.BadZipFile: File name in directory 'botocore/cacert.pem' and header b'botocore/cacert.PEM' differ.
```

It raises from `archive.read()` inside V4, out of `main()`. Any member that
V2, V4 or V6 reads does the same. So does a bad CRC, an unsupported
compression method or encryption, and in V7 an extraction failure.

`zipfile` also compares only *decoded* names. The same bytes under a
different UTF-8 flag pass it, and an extractor that reads local headers
would then write a different file.

**Fix (`b330480`), as the PM ruled, judged from the raw records without
decompressing anything:**

- **(a)** Each local-header name must equal the central-directory name
  byte for byte. I also compare the UTF-8 flag (see S55). A missing or
  truncated local header is a V0 line.
- **(b)** A file whose path is a proper prefix directory of another member's
  path is refused: `pkg/x` beside `pkg/x/y.py`. A directory entry `pkg/x/`
  beside its contents passes.
- V2, V4 and V6 now report a member they cannot read as a line of their own
  rule.
- V7 reports `the archive cannot be extracted` instead of raising.

**Tests:**

- each mismatch on a member nobody reads, and on the member each of V2, V4
  and V6 reads, through the CLI: exit 1, the V0 line, no traceback;
- the flag-only mismatch, with `zipfile` accepting it as the premise;
- a missing local header;
- every member stored with method 99, so V0 provably decompresses nothing
  and finds nothing, while V2, V4 and V6 each name what they could not read;
- a corrupt-data archive in V7;
- five prefix cases, with four controls.

**Mutants killed:**

- name compare removed: 5 failures;
- flag compare removed: 1;
- prefix rule removed: 5;
- off-by-one in the prefix walk: 5;
- each of the V2, V4 and V6 read guards removed: 3, 2 and 2;
- the V7 extraction guard removed: 1.

### B3 — open: un-pinning switches off the account's `project` cost-allocation tag (S52) — `infra/bootstrap/billing.tf:51-56`

**What happens.**

```hcl
resource "aws_ce_cost_allocation_tag" "project" {
  count   = local.pinned ? 1 : 0
  tag_key = local.cost_tag_key
  status  = "Active"
}
```

At the locked provider version (6.75.0,
`internal/service/ce/cost_allocation_tag.go:96-106`), destroying this
resource calls `UpdateCostAllocationTagsStatus` with `Inactive`. The status
applies to the tag key across the whole account.

The resource is destroyed whenever `distribution_id` goes back to `""`. That
is the step R92 prescribes for replacing the distribution ("re-applies the
bootstrap unpinned"). A `terraform destroy` of the bootstrap does the same.

**Consequences.**

1. **The demo budget goes blind without any warning.** This is R85's
   "a blind budget looks exactly like a quiet one". It stays blind until the
   owner re-pins and waits up to another 24 hours, and activation is not
   retroactive.
2. **Wider than the demo.** `project` is a generic key. If the owner already
   uses it in this shared account, the second application *adopts* an
   activation that existed before (R81: "it adopts nothing that already
   exists"). Un-pinning then switches it off for the owner's other cost
   reports and budgets too.

The plan shows a destroy of `aws_ce_cost_allocation_tag.project[0]`, but
nothing says what that destroy does.

**Why I did not fix it.** Each fix is a design decision the spec does not
make:

- (a) Take activation out of Terraform. R88 would get a manual
  `aws ce update-cost-allocation-tags-status` step, and the bootstrap would
  check the status with a read. This also answers the adoption point.
- (b) Give activation its own variable that is not cleared when un-pinning.
- (c) Add `lifecycle { prevent_destroy = true }` and document the
  `terraform state rm` needed to un-pin.

I recommend (a). It must be settled before the bootstrap's second
application.

---

## [IMPROVE] findings

### I1 ✅ AC28's samples lacked `README.md` (S51) — `tests/test_r74_r92_absences.py:422`

The 2026-12-21 AC28 names four samples. Two of them, the `.tfvars.json` forms
and the `types:` filter, were already samples:

- `FILE_SAMPLES`;
- `WORKFLOW_BREAKS["pull-request-types"]`, which fails all three workflow
  guards.

`README.md` was not a sample. **Fix (`bfb0c51`):** a new
`tests/test_r80_s51_root_files.py` refuses `README.md`,
`terraform.tfvars.json` and `x.auto.tfvars.json` by name in each root. The
repository's own roots are the passing control. The `types:` sample is
cited, not repeated.

### I2 ✅ `root_file_problems` let each root hold the other's directory (S51) — `tests/test_r74_r92_absences.py:401` (tester-written; disclosed above)

The allowed set was `{"tests", "policies", ".terraform"}` for **both**
roots. A `tests/` in the bootstrap passed, and so did a `policies/` in the
demo. S51 allows the demo's `tests/` and, by R81, the bootstrap's
`policies/`.

**Fix (`79ecc59`):** a per-root set, with `.terraform/` still allowed as the
git-ignored cache. New tests check that each root refuses the other's
directory, with each root's own directory as the control. Against the old
helper, 2 of the new cases fail.

### I3 — open: `CreateDistribution` takes no resource ARN, and tag-on-create may be refused (S53) — `infra/bootstrap/policies/deploy-role.json.tftpl:141-151`

**The resource ARN.** I checked AWS's service authorization reference,
through the `iann0036/iam-dataset` scrape. It is current: it lists 2025
dependent actions such as `cloudfront:CreateConnectionGroup`. It gives
`cloudfront:CreateDistribution` **no resource type**, the same as
`ListDistributions`, with condition keys `aws:RequestTag/${TagKey}` and
`aws:TagKeys`.

An action with no resource-level permission is authorized only by a
statement whose `Resource` is `"*"`. So `CreateTaggedDistribution`, scoped
to `distribution/*`, very likely grants nothing. The first deploy would then
stop at the distribution with `AccessDenied`. That fails closed.

**Tag-on-create.** The provider creates the distribution with
`CreateDistributionWithTags`, which needs `cloudfront:TagResource` as well.
The only `TagResource` grant is conditioned on `aws:ResourceTag/project`. A
distribution being created has no tags yet, so that grant may also refuse.

**Why I did not change it.** R83 forbids the coder or reviewer from widening
a statement. Moving to `"*"` is a widening in form, even though it is not
one in effect.

**A warning for whoever rules.** Do **not** fix the tag-on-create half with
a `TagResource` on `distribution/*` conditioned only on
`aws:RequestTag/project`. That grant would let the deploy role tag the
owner's *other* distributions with `project = draftsmith-demo`, which brings
them into reach of `UpdateDistribution` and `DeleteDistribution`. That is
exactly what R92 exists to prevent. A `Null` condition on the resource tag
has the same hole for any distribution without a `project` tag.

A safe answer probably comes from the first deploy's actual error. Do not
guess.

### I4 — open: the deploy role can make the Function URL public (S54) — `deploy-role.json.tftpl:52-78`

As the policy stands, a compromised deploy role can do two things that
undo R77:

- `UpdateFunctionUrlConfig` with `AuthType = NONE`;
- `AddPermission` for principal `"*"`.

The Function URL then bypasses CloudFront, its headers policy and any WAF
the owner attaches. The service authorization reference documents two
condition keys that would stop this without removing an action:

- `lambda:FunctionUrlAuthType`, on `CreateFunctionUrlConfig`,
  `UpdateFunctionUrlConfig` and `AddPermission`;
- `lambda:Principal`, on `AddPermission`.

A deploy within the spec needs `AWS_IAM` and `cloudfront.amazonaws.com`
only. Adding these conditions narrows R83's ceiling. That is an owner
decision, because a condition AWS does not populate would fail the deploy.

---

## [NIT] findings

- **N1** `hosting/build_package.py:70-92` — the pip call is not `--isolated`,
  so `PIP_INDEX_URL`, `PIP_EXTRA_INDEX_URL` or a `pip.conf` on the build
  machine decides where wheels come from. `--require-hashes` still pins the
  bytes, so the only effect is on availability. Adding `--isolated` makes
  CI's build independent of the runner's configuration.
- **N2** `hosting/verify_package.py` `judge_v7` —
  `str(location).startswith(root)` without a trailing separator would also
  accept `…/archive2/…`. This cannot happen in the isolated subprocess.
  Compare with `root + os.sep`.
- **N3** `.github/workflows/ci.yml` `package` job —
  `pip install "mypy >= 1.10"` floats. A new mypy release can fail the
  blocking job without any change in the repository. Pin it, as Terraform
  is pinned to 1.12.2 in the same file.
- **N4** `infra/bootstrap/iam.tf:5-10` — with `create_oidc_provider = true`
  (the default), a `terraform destroy` of the bootstrap deletes the
  account's only GitHub OIDC provider, which other roles may come to trust.
  Worth a sentence in R88's procedure.

## [PRAISE]

- **P1** R81's rendering rule (substitute, then drop by `Sid`) is written
  once in the spec. The test side builds it independently in
  `tests/policy_rules.py`, and it is checked against `iam.tf`'s own
  expressions in all four stages. `iam.tf` and the tests cannot drift apart
  without one of them failing.
- **P2** `tests/hcl_eval.py` raises `Unsupported` for every construct it
  does not model, and I found no `except` anywhere that turns `Unsupported`
  into a pass. This is the right shape for an offline stand-in for
  Terraform, and CI's real `infra` job (fmt, init with the committed locks,
  validate both roots, 16 `terraform test` runs) backs it.
- **P3** V7 *fails* off-platform and treats missing evidence as a failure.
  No rule here can pass on silence.
- **P4** Every ARN format in the three policies matches the service
  authorization reference: function, table, both log-group forms,
  origin access control, distribution, certificate, state bucket and
  prefix. `token.actions.githubusercontent.com:ref` is a documented
  `AssumeRoleWithWebIdentity` condition key, so R82's `ref` condition will
  be honoured, not silently unmatched.
- **P5** The R90 record guard asserts the literal `false` on every
  `aws_route53_record` *and* that there are exactly three of them, so a
  fourth record cannot dodge it by being missed.

---

## Where I looked hardest

### IAM: what could a compromised deploy role do?

The role can be assumed only from a job in environment `hosted-demo` on
`main`. That needs `StringEquals` on `aud`, `sub` and `ref`, with no
wildcards anywhere. Here is what it could do in the shared account, given
the policy as written, ranked by how far it reaches beyond the demo:

1. **Starve the owner's other Lambda functions.** `PutFunctionConcurrency`
   on the demo function can reserve concurrency up to the account's
   unreserved pool minus 100. Every other function in the account is then
   throttled. R83 lists the action, and R79's ceilings bind anonymous
   visitors, not the deploy role.
2. **Serve another hostname.** This needs a certificate in the account that
   covers a name whose DNS already points at CloudFront but that no
   distribution claims, a "dangling" record. `UpdateDistribution` (and
   `CreateDistribution`, before pinning) can then attach that alias and
   certificate. CloudFront has no IAM condition key for aliases.
   **For the owner:** before the first deploy, check
   `aws acm list-certificates --region us-east-1` and the zone for CloudFront
   records with no distribution behind them.
3. **Bypass CloudFront**, as in I4.
4. **Lift the demo's own ceilings.** Timeout up to 900 s, memory up to
   10 GB, table maxima, log retention removed. **Blind its budget** by
   removing the tag, as the spec already says.
5. **Read every log-group name** in the region (`DescribeLogGroups` on
   `*`, which R83 allows). This exposes names, not contents.

It **cannot**:

- create or change IAM: only `GetRole`, and `PassRole` to Lambda, on the
  execution role;
- touch Route 53 or issue a certificate;
- read the table's items or the logs' contents;
- write outside `demo/` in the state bucket, or delete object versions;
- reach a distribution not tagged `project = <name_prefix>`;
- once pinned, reach any distribution but the demo's.

The tag condition cannot be bootstrapped onto another distribution: both
`TagResource` and `UntagResource` require the tag already to be present.
Do not break this with S53's ruling.

**The execution role** has exactly R84's five actions on the table ARN and
on the log group's streams. It has no `bedrock` action and no
`CreateLogGroup`.

### Cost ceilings and the kill switch

- Memory and timeout are literals: 512 MB, 10 s.
- `reserved_concurrent_executions = demo_enabled ? reserved_concurrency : 0`
  is never unset.
- Concurrency, the two throughput maxima and log retention are each bounded
  by a `validation` block.
- `demo_enabled = false` gives concurrency 0 and a disabled distribution.
  The real `kill_switch_r79` run asserts both.
- Nothing in the demo root can lift a bound without a reviewed change.

Only the deploy role can lift them (item 4 above). Its ceilings belong in
R88's "what the deploy role can do".

### DNS and certificate (R90)

- All three records set the literal `allow_overwrite = false`.
- The zone lookup is a data source with `private_zone = false`, so a missing
  zone errors at plan time, and nothing is substituted for it.
- The certificate names exactly `custom_domain`, in `us-east-1`, with DNS
  validation.
- The alias records exist only when both inputs are set, and only after the
  distribution lookup's two postconditions: the tag, and the alias.

The order R90 fixes works:

1. bootstrap → certificate;
2. deploy with DNS pending;
3. bootstrap with `distribution_id` → records and pinning;
4. deploy again.

**Owner note.** Un-pinning (R92) also destroys both alias records. The
custom hostname stops resolving until the bootstrap is pinned again. That
is consistent with the spec, but nothing says it. Put it beside B3 in R88.

### The archive

- The lock is 22 distributions, all hash-pinned, with no VCS, URL or path
  entry, and no `anthropic`.
- The builder installs with
  `--require-hashes --no-deps --only-binary=:all:` for the function's
  platform. It refuses a dependency that would shadow `draftsmith/` or the
  entry module. It writes deterministically.
- The verifier shares no code with the builder. With B1 and B2 fixed, I
  could not find an archive that ends it in a traceback or gets past V0
  differently on different interpreters.

### The tests

I sampled for absence assertions without controls, and for comparisons
that pass on empty input:

- `policy_rules.py`: the judges are typed from the spec and each is run
  against violating documents.
- `record_problems`, which counts its records.
- The `infra` job guard, which runs the steps against a stub that can fail.
- `root_file_problems`, where I found I2.
- The R79 runs.

Every check I opened has a failing sample beside it, except the per-root
directory case I fixed.

## Before the first deploy (must be settled)

1. **S52 (B3)** — cost-tag lifecycle, before the bootstrap's second
   application.
2. **S53 (I3)** — `CreateDistribution` on `"*"` and tag-on-create, before
   the first deploy. Otherwise the first deploy is refused at the
   distribution. Heed the warning in I3.
3. **S54 (I4)** — the owner decides on the two Lambda condition keys.
4. **Owner** — check `us-east-1` certificates and dangling CloudFront
   records in the zone (IAM item 2). Check that the account's Lambda
   concurrency quota leaves room (R88 already lists this). Check whether
   `project` is already an active cost-allocation tag in the account (B3).
5. **Already recorded in the spec (Assumptions, 2026-12-19)** — the S3
   backend's `env:/` listing (increment 8 sets `workspace_key_prefix` under
   `demo/`), and whether the log-group actions authorize against the bare
   ARN or the `:*` form.

## Spec flags

- **S52** — `aws_ce_cost_allocation_tag` is destroyed, which deactivates the
  account-wide key, whenever `distribution_id` is cleared, as R92 prescribes
  for replacing the distribution. It also adopts an activation that already
  exists, contrary to R81. Options (a), (b) and (c) are under B3; I
  recommend (a). For the PM, with the owner.
- **S53** — the service authorization reference gives `CreateDistribution`
  no resource type. As written, `CreateTaggedDistribution` likely grants
  nothing, and tag-on-create may be refused by the `aws:ResourceTag`
  condition on `TagResource`. Any ruling must not let `TagResource` reach
  distributions that are not already tagged (I3). For the PM.
- **S54** — narrow R83 with `lambda:FunctionUrlAuthType = AWS_IAM` and
  `lambda:Principal = cloudfront.amazonaws.com` (I4). Also state in R88 that
  the deploy role can reserve the account's concurrency (IAM item 1). For
  the owner.
- **S55** — my readings of the 2026-12-21 rulings, for the PM to ratify:
  - S50 (a) compares the UTF-8 flag as well as the bytes, because both
    together are what "the local-header name" declares.
  - An archive that some `zipfile` cannot open is reported as a single V0
    line ("the central directory cannot be read"), and V1–V6 do not run on
    it. V0's "the other rules still run" cannot hold for an archive no rule
    can read.
  - V7 lines still differ between 3.11 and 3.12, by design: V7 runs only on
    3.12.

## Out-of-scope observations

- `tests/test_r74_r92_absences.py` was loose in one place (I2). I did not
  find the same pattern elsewhere in the sample I read.
