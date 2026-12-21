## Review: increment 7 — Lambda packaging and Terraform (R70–R85, R90–R92) ❌ Request changes

> **Done after merge.** PR #10 was merged (`eef4551`) before review. This is the review it should have had. The fixes are on `review/ds-i7`, for a follow-up PR.

Full review: [`docs/reviews/feature-ds-i7.md`](docs/reviews/feature-ds-i7.md)

**3 [BLOCKER] (2 fixed, 1 open) · 4 [IMPROVE] (2 fixed, 2 open) · 4 [NIT] · 5 [PRAISE]**, in 4 `review:` commits. **5,285 passed, 0 failed** on 3.11, 3.12 and 3.13 · browser 74 · ruff, mypy strict, and the two-script strict mypy all clean.

The Terraform matches the spec everywhere I checked, including every ARN format, every action name and the GitHub `ref` condition key. Each of these was checked against AWS's service authorization reference. The open items are about what happens around the first deploy.

### Fixed

- **V0's verdict depended on the Python version (S49).** I ran the merged verifier on an archive whose member `pkg/a.py` carries a Unicode Path field naming `draftsmith/__init__.py`.
  - 3.11 judged the stored name.
  - 3.12, the CI and deploy platform, judged the field's name, and V7 extracted the member as `draftsmith/__init__.py`.
  - Now V0 reads both raw records and refuses any `0x7075` field. Every rule judges the stored name, and the result is identical on 3.11, 3.12 and 3.13.
- **The verifier ended in a traceback (S50).** A local-header name that differs from the central directory's made the merged verifier raise `BadZipFile` out of `main()` whenever V2, V4 or V6 read that member.
  - Now V0 names the mismatch, byte for byte and with the same UTF-8 flag.
  - V0 also refuses a file `pkg/x` beside `pkg/x/y.py`, while a directory entry `pkg/x/` passes.
  - Every unreadable member is a named rule line.
- **AC28's `README.md` sample was missing (S51).** It is added, with the two `.tfvars.json` forms, in a new test file.
- **`root_file_problems` let each root hold the other's directory.** A `tests/` in the bootstrap passed, and so did a `policies/` in the demo. The allowed directories are now set per root.

> ⚠️ **Disclosure:** the last fix edits the tester's `tests/test_r74_r92_absences.py`. It narrows the check and every original assertion is kept.

### Open — must be settled before the first deploy

- **[BLOCKER] S52: un-pinning switches off the account's `project` cost tag.** `aws_ce_cost_allocation_tag.project` has `count = pinned`. At provider 6.75.0, destroying it sets the key `Inactive` for the whole account. R92's "re-apply unpinned" therefore blinds the demo budget without any warning, and possibly the owner's other `project` reports too. It also adopts an activation that already existed, contrary to R81. I recommend taking activation out of Terraform (an R88 step plus a read).
- **S53: `CreateDistribution` has no resource-level permission.** As written, the create statement on `distribution/*` likely grants nothing. Tag-on-create may also be refused by the `aws:ResourceTag` condition on `TagResource`. Either way the deploy fails closed. ⚠️ Whoever rules: a `TagResource` on `distribution/*` conditioned only on the request tag would let the role tag, and then take over, the owner's other distributions.
- **S54, for the owner:** two condition keys, `lambda:FunctionUrlAuthType` and `lambda:Principal`, would stop a compromised deploy role from making the Function URL public and bypassing CloudFront.
- **Owner checks:**
  - us-east-1 certificates and dangling CloudFront records in the zone: the deploy role can attach any unclaimed alias that a certificate in the account covers;
  - the concurrency quota: the role can reserve the account's pool;
  - whether `project` is already an active cost tag.

### For the PM

**S55** — please ratify my readings:
- S50 (a) compares the UTF-8 flag as well as the name bytes.
- An archive that some `zipfile` cannot open gives one V0 line, and V1–V6 do not run on it.

**CI has not run on the review commits. Push `review/ds-i7`, confirm the jobs, and rule on S52 and S53 before the bootstrap's second application and the first deploy.**
