# draftsmith — AWS solutions-architect chatbot (v1)

## Context

Trey's third portfolio project, built by his four-agent dev pipeline (PM → coder → tester → PR reviewer). A web chatbot that interviews the user about the system they want, reasons through **structured multi-stage LLM calls**, and produces three deliverables: an architecture doc, a monthly cost estimate, and a Terraform skeleton. Goal: Staff-level signal — typed LLM orchestration with an eval harness, provider-agnostic adapters, and the same offline-testable, security-first discipline as spend-sentinel. New repo `draftsmith` under `~/coding`, shipped as real GitHub PRs (one per increment) like spend-sentinel round two.

## Owner decisions (fixed)

- Name: **draftsmith**; package `draftsmith`, Python 3.11+, hatchling, ruff, mypy strict, pytest — spend-sentinel toolchain.
- **Provider-agnostic LLM layer**: `LLMClient` protocol + two adapters (AWS Bedrock converse w/ IAM auth; Anthropic API) + deterministic `FixtureLLMClient`. Whole suite runs offline with all keys unset (CI scrubs `AWS_*` and `ANTHROPIC_API_KEY`).
- **Structured multi-stage reasoning**, not freeform chat: INTERVIEW (multi-turn, max 8 turns, forced-complete with recorded assumptions) → CANDIDATES (2–3 options w/ tradeoffs) → SELECTION (user picks; LLM writes rationale) → DESIGN (final design + Well-Architected 5-pillar self-review) → COMPLETE. Each stage = prompt template (package data) + pydantic-validated tool-use output; one repair-retry on validation failure, then fail-closed `StageError` (session not corrupted).
- Deliverables: architecture doc (md), cost estimate (reusing spend-sentinel's pricing snapshot — **vendored**, not a package dep — and **extended with ~5 serverless tables**: Lambda, DynamoDB, S3, SQS, CloudWatch), Terraform skeleton (**deterministic templates per service kind**, never LLM-generated HCL). **No diagram in v1.**
- Web UI v1: FastAPI app factory + vanilla-JS single-page chat (no build step), in-memory `SessionStore` (protocol-backed, TTL + session cap), deliverable downloads. Core engine UI-independent. **Localhost-only demo** (bind 127.0.0.1, no auth, documented). No streaming in v1 (spinner; SSE stage-progress is future work).
- Non-blocking `terraform fmt -check` + `validate` CI job on rendered fixture skeletons (hashicorp/setup-terraform).

## Architecture (from the design pass)

```
draftsmith/
  llm/        client.py (LLMClient protocol, LLMRequest/Response/ToolSpec, error taxonomy)
              structured.py (schema→tool spec, validate, repair-retry)   fixture.py (offline client)
  core/       models.py (Session, StageId, RequirementsSpec, CandidateSet, Selection, FinalDesign,
              WellArchitectedReview, ArchitectureComponent w/ CLOSED kind enum + typed sizing fields)
              engine.py (stage state machine)   errors.py
  stages/     base.py, interview.py, candidates.py, selection.py, design.py, prompts/*.md
  pricing/    source.py (copied verbatim from spend-sentinel), snapshot.py (vendored loader),
              data/pricing_snapshot.json (vendored + extended; provenance in meta + NOTICE)
  deliverables/ archdoc.py (escaping per spend-sentinel render/markdown.py), cost.py (deterministic
              component→price-key mapping; typed unpriced reasons), terraform.py (kind→template
              registry, free text only in sanitized comments), bundle.py (zip)
  adapters/   bedrock.py, anthropic.py (ONLY modules importing boto3/anthropic)
  web/        app.py (create_app(llm_client, store)), store.py, api.py, static/
```

Import rules (pinned by a test): core→llm only; stages→core.models+llm; deliverables→core.models+pricing protocol; nothing imports adapters except web wiring; nothing imports web. LLM never invents price keys — design-stage prompt enumerates allowed component kinds and snapshot instance types generated from the snapshot at prompt-build time.

Key security items: escape all user/LLM-derived strings in rendered md (spend-sentinel `_escape` table); TF identifiers slugified server-side (fail-closed regex), free text only in stripped comments; frontend uses `textContent` only + CSP `default-src 'self'`; keys via env/IAM chain only, sanitized single-line adapter errors; UUID4 sessions, TTL, cap, body-size limits; no outbound calls except the fixed LLM endpoints.

API surface: `POST /api/sessions`, `GET /api/sessions/{id}`, `POST .../messages`, `POST .../select`, `POST .../deliverables`, `GET .../deliverables/{architecture.md,cost-estimate.md,terraform.zip}`, static chat page. Errors 404/409/502(retryable StageError).

Reference files for the pipeline agents (read-only house style): `/home/claude/spend-sentinel/spend_sentinel/pricing/source.py`, `pricing/snapshot.py`, `pricing/fixture_client.py`, `render/markdown.py`, `.github/workflows/ci.yml`.

## Execution — 5 increments through the dev pipeline, each a GitHub PR

Same machinery as spend-sentinel round two: agents build/test/review in the cloud repo (coder in worktrees, tester+reviewer trailing by one increment where parallel); each finished increment syncs to Trey's Mac via git bundle and pushes/opens a PR with `gh`; reviewer summaries posted as real PR review comments. New commits carry the session attribution trailer. Trey merges each PR.

1. **Scaffold + LLM protocol + interview stage** — pyproject/CI, llm/ (protocol, StructuredCaller w/ repair-retry, fixture client), core models + engine with INTERVIEW only. Tests: retry paths, turn cap, import boundaries, CI posture.
2. **Remaining stages + eval harness** — candidates/selection/design (incl. pillar self-review), full state machine, 3–4 golden scenarios with structural assertions (offline, pytest; env-gated live replay excluded from CI).
3. **Deliverables** — vendored+extended pricing snapshot (coder curates serverless rates; Trey sanity-checks at checkpoint), cost mapper w/ typed unpriced reasons (`service_not_in_snapshot | rate_not_in_snapshot | usage_dependent | region_not_in_snapshot`), archdoc renderer, TF template registry (~6–8 kinds; kinds without templates emit marked stubs), zip bundle. Golden-file tests compute expected values FROM the snapshot; hostile-string security tests; non-blocking terraform validate CI job.
4. **Web app** — app factory, InMemorySessionStore (TTL/cap), all routes, static chat page. Full API flow tests via TestClient + fixture LLM; 404/409/502; CSP/header assertions.
5. **Real adapters + polish** — bedrock.py + anthropic.py (request-build/response-parse tests on canned payload dicts, both success and malformed), provider selection via env/flags, sanitized errors, opt-in live smoke evals, README + docs/CASE-STUDY.md, Bedrock IAM policy doc.

Checkpoints with Trey after each increment's review (his standing cadence), plus the increment-3 snapshot-rates sanity check.

## Setup prerequisites (before increment 1)

- Trey creates the empty `draftsmith` GitHub repo (the PAT can't create repos); existing token/credential-helper flow on his Mac handles pushes and `gh`. Token expiry may need a bump if it was set short.
- Init repo in cloud workspace + `~/coding/draftsmith` gets the final deliverable copies via the established bundle flow.

## Verification

- Every increment: full pytest offline with all credentials unset (CI-enforced), ruff, mypy strict; tester writes per-increment reports, reviewer verdicts in docs/reviews/ + PR review comments.
- End-to-end (increment 4+): scripted TestClient session — create → interview to completion → select → generate → download all three deliverables; assert every FinalDesign component appears priced or unpriced; unzip and terraform-validate the skeleton in CI (non-blocking).
- Manual demo check at the end: `uvicorn` on localhost with the fixture client (no keys needed) and, optionally, a live run with Trey's Bedrock/Anthropic credentials outside CI.

## Open items deferred (documented, not built)

Diagram generation, streaming/SSE progress, persistent session store, public hosting hardening (auth + rate limit), CLI front end, spend-sentinel↔draftsmith shared pricing package.
