## Review: increment 7 — Lambda packaging and Terraform (R70–R85, R90–R92) ❌ Request changes (as it stood before merge) → all findings now fixed

> **Done after merge.** PR #10 was merged (`eef4551`) before review. This is the review it should have had. The fixes are on `review/ds-i7`, for a follow-up PR. **Updated 2026-12-21:** the PM ruled on S52, S53 and S55, and the owner said yes to S54 (`ec4448d`). All of them are implemented.

Full review: [`docs/reviews/feature-ds-i7.md`](docs/reviews/feature-ds-i7.md)

**3 [BLOCKER] · 4 [IMPROVE] — all fixed · 4 [NIT] · 5 [PRAISE]**, in 7 `review:` commits. **5,334 passed, 0 failed** on 3.11, 3.12 and 3.13 · browser 74 · ruff, mypy strict, and the two-script strict mypy all clean.

The Terraform matches the spec everywhere I checked, including every ARN format, every action name and the GitHub `ref` condition key. Each was checked against AWS's service authorization reference.

### Fixed

- **V0's verdict depended on the Python version (S49)** — `d321b09`. With the merged verifier, 3.12 (the CI and deploy platform) followed a Unicode Path field, judged the member under another name, and extracted it as `draftsmith/__init__.py`; 3.11 did not. Now V0 reads both raw records and refuses any `0x7075` field, and the result is identical on 3.11, 3.12 and 3.13.
- **The verifier ended in a traceback (S50)** — `b330480`. A local/central name mismatch raised `BadZipFile` out of `main()`. Now it is a named V0 line, compared byte for byte and with the same UTF-8 flag. A file `pkg/x` beside `pkg/x/y.py` is refused, and every unreadable member is a named rule line.
- **AC28's `README.md` sample (S51)** — `bfb0c51`. **Per-root directories in `root_file_problems`** — `79ecc59`.
- **[BLOCKER] Un-pinning switched off the account's `project` cost tag (S52)** — `6ea7324`. The activation resource is gone, and a permanent `removed { … destroy = false }` makes Terraform forget it instead. The provider (v6.75.0) has no data source for the tag's status, so R88's CLI step is the only check.
- **`CreateDistribution` on `"*"`, and tagging on create only (S53)** — `7dc41c4`. Create is on `"*"` under the request-tag and tag-key conditions. A separate `TagDistributionOnCreate` adds `cloudfront:CreateAction`. Both are dropped when pinned. No `TagResource` exists without a resource-tag or create-action condition, and there is no `Null` condition on the resource tag.
- **The deploy role cannot make the Function URL public (S54)** — `278a2f7`. URL create and update require `lambda:FunctionUrlAuthType` = `AWS_IAM`. `AddPermission` requires `lambda:Principal` = `cloudfront.amazonaws.com` plus the auth type with IfExists. Each sits in a statement of its own.

> ⚠️ **Disclosure:** `79ecc59` fixes a defect in the tester's `tests/test_r74_r92_absences.py`. To follow the rulings, I also changed three tester-written files: `test_r81_r92_bootstrap_root.py`, `policy_rules.py` and `test_r81_r84_policies.py`. The judgement now enforces the new rules exactly, and no earlier rule is relaxed. Each new rule has violating samples, and I mutated each one away to confirm a test fails.

### New flag

- **S56** — the service authorization reference lists **no `cloudfront:CreateAction` key**. CloudFront has only the three global tag keys. `TagDistributionOnCreate` is implemented as ruled and grants nothing, so if `CreateDistributionWithTags` authorizes through `TagResource`, the first create is refused. That fails closed. Rule from the actual error. Keep in mind that no key limits `TagResource` to tags supplied with a create.

### Before the first deploy

- The first deploy is the real test of S53's three unverified points. All fail closed.
- The `infra` job's `validate` is the first real check of the `removed` block. It needs Terraform 1.7 or later; CI pins 1.12.2.
- **Owner checks:**
  - activate `project` by hand and confirm it (R88);
  - us-east-1 certificates and dangling CloudFront records in the zone;
  - the Lambda concurrency quota.

**CI has not run on the review commits. Push `review/ds-i7` and confirm the jobs.**
