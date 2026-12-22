## Review: increment 8 — deploy pipeline, smoke check, runbook (R86–R89) ✅ Approve, with fixes made

Full review: [`docs/reviews/feature-ds-i8.md`](docs/reviews/feature-ds-i8.md)

**1 [BLOCKER] · 5 [IMPROVE] — all fixed · 3 [NIT] · 4 [PRAISE]**, in 6 `review:` commits. **5,871 passed, 0 failed** on 3.11, 3.12 and 3.13 · browser 74 · ruff and strict mypy clean.

I found no way for the workflow to deploy without approval, from another branch, or with input text reaching a shell. `deploy.yml` is unchanged by this review.

### Fixed

- **[BLOCKER] The remedy for a refused first create could not work** — `4307d99`. The first deploy will probably be refused when it creates the distribution (S56). The runbook said to tag what the failed run left, but a refusal leaves nothing, and a tag alone does not put a distribution in Terraform's state. The runbook now has exact commands on the workflow's own state.
- **Step 8 did not stay pinned** — `a241164`. A later bootstrap apply would have un-pinned the deploy role and deleted the hostname's DNS records. The refresh also left the old `policies/` in place.
- **The workflow's arguments were untested** — `5951d72`. 17 of my 22 mutants of `deploy.yml` passed, including a `disable` that reads another state and so stops nothing. Every `terraform` and `aws` command is now pinned whole and held against the deploy role. Two harmless mutants still pass.
- **No teardown, and a stop that a running deploy undoes** — `0312900`.
- **The smoke check could end in a traceback** instead of naming the failed check — `04b1fee`. It never exited 0.
- **A quoted `#` hid options from the workflow scan** — `9f44800`.

> ⚠️ **Disclosure:** `9f44800` fixes a defect in the tester's `tests/test_r86_r89_deploy_workflow.py`; the scan now sees more, and no assertion changed. Two other tester files only gained tests.

### Deploy role

It grants every call the workflow makes, before and after pinning, except tagging the distribution in the create call (S56).

### Flags

- **S60** — the spec's tagging remedy also needs an import.
- **S61** — ratify the teardown section.
- **S62** — the build steps share a job that can request the OIDC token.
- **S63** — check that a deploy still works right after a WAF is attached by hand.

### Before the first deploy

- Decide Q4 and check Q6.
- Look for an existing GitHub OIDC provider in the account.
- Expect the distribution create to be refused, and have "Running `infra/demo` yourself" in `docs/HOSTED.md` ready.

**CI has not run on this branch, and neither Terraform nor AWS was available here. Push it and confirm the jobs.**
