# draftsmith

An AWS solutions-architect chatbot you run on your own machine. It interviews
you about a system you want to build, reasons through a fixed sequence of
structured LLM stages, and hands you three files:

| File | What it is |
| --- | --- |
| `architecture.md` | The design: requirements, assumptions, the options considered, a component table, and a Well-Architected review across all five pillars |
| `cost-estimate.md` | A monthly USD estimate priced from a bundled pricing snapshot, with everything it *cannot* price listed and explained |
| `terraform.zip` | A Terraform skeleton — `versions.tf`, `variables.tf`, `main.tf` — rendered from deterministic per-kind templates |

The full requirements live in [`docs/specs/draftsmith-v1.md`](docs/specs/draftsmith-v1.md);
how it was built is in [`docs/CASE-STUDY.md`](docs/CASE-STUDY.md).

## Quickstart — no API keys, no AWS account

The default provider is a built-in demo model. It contacts nothing, needs no
credentials, and always offers the same two sample architectures — a classic
three-tier design and a serverless one — which is enough to see the whole
pipeline end to end.

```bash
python3 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/python -m draftsmith.web
```

Open <http://127.0.0.1:8000>, answer three questions with anything at all, pick
one of the two candidate architectures, and download the three files.

The page is laid out as a workbench: a rail on the left shows which of the four
steps you are on (interview, options, design, deliverables), the work for that
step is in the centre, and the interview transcript stays on the right. Once
the files are generated the cost estimate opens in place, and **New design**
starts the interview over. In a narrow window it folds to one column.

The demo model does not read your answers — it says so, in the transcript and
in the documents it produces, so a demo artifact can never be mistaken for a
real one. It *does* honour your choice: pick the serverless option and the
design, the cost estimate and the Terraform are the serverless sample; pick
three-tier and they are the three-tier one. The sizes and request volumes in
either are fixed illustrative figures. For a design of *your* system, point
draftsmith at a real provider.

## Running against a real provider

Two are supported. Both read their credentials from the environment or the
standard AWS chain: draftsmith has **no key parameter, no key flag and no
config file**, and no route or form accepts a credential.

### Amazon Bedrock

```bash
pip install -e ".[aws]"
export DRAFTSMITH_PROVIDER=bedrock
export DRAFTSMITH_MODEL=anthropic.claude-3-5-sonnet-20241022-v2:0
export AWS_REGION=us-east-1
python -m draftsmith.web
```

Credentials come from the standard chain — environment variables, the shared
config, SSO, an instance or task role — resolved at startup. Attach
[`docs/iam-policy-bedrock.json`](docs/iam-policy-bedrock.json) to the role: it
grants `bedrock:InvokeModel` on one model ARN and nothing else, which is the
entire API surface the adapter can reach. Before attaching it:

- replace the region and model id with your `AWS_REGION` and `DRAFTSMITH_MODEL`;
- do not widen `Resource` to `foundation-model/*` — Bedrock bills per token, and
  a wildcard lets anything holding the role invoke models you are not watching;
- if `DRAFTSMITH_MODEL` names an *inference profile* (an id with a region
  prefix, e.g. `us.anthropic.…`), add both the `inference-profile/<id>` ARN and
  the `foundation-model/…` ARN in every region the profile can route to — the
  profile invokes the model on your behalf. Granting only the profile fails with
  `AccessDeniedException`, which draftsmith maps to a non-retryable error so it
  fails loudly rather than retrying.

A completed session makes at most 11 model calls (up to 8 interview turns plus
candidates, selection and design), each of which may be retried once if the
model returns an invalid payload — so 22 calls is the hard ceiling per session.

### Anthropic API

```bash
pip install -e ".[anthropic]"
export DRAFTSMITH_PROVIDER=anthropic
export DRAFTSMITH_MODEL=claude-sonnet-4-5
export ANTHROPIC_API_KEY=sk-ant-...
python -m draftsmith.web
```

draftsmith checks only that `ANTHROPIC_API_KEY` is *set*; the SDK reads the
value itself, so the key never passes through draftsmith's own code.

### Configuration

| Variable | Values | Notes |
| --- | --- | --- |
| `DRAFTSMITH_PROVIDER` | `fixture` (default), `bedrock`, `anthropic` | |
| `DRAFTSMITH_MODEL` | a model id | Required for `bedrock` and `anthropic` |
| `AWS_REGION` | an AWS region | Read by the AWS chain, for `bedrock` |

These three are the only environment variables draftsmith reads to choose and
configure a provider, and it reads them in one module
([`draftsmith/web/provider.py`](draftsmith/web/provider.py)); the Anthropic
adapter also checks that `ANTHROPIC_API_KEY` is set, as above. That is the
whole of the `draftsmith` package's contact with the environment. The hosted
demo's entry module, [`hosting/lambda_handler.py`](hosting/lambda_handler.py),
sits outside the package and reads one more, `DRAFTSMITH_SESSIONS_TABLE` (see
[Hosted demo](#hosted-demo)).
A provider selected with its SDK, credentials or model id missing **fails at
startup**, printing one line naming what is missing and exiting 2 — never
halfway through an interview:

```
$ DRAFTSMITH_PROVIDER=bedrock DRAFTSMITH_MODEL=… python -m draftsmith.web
draftsmith: DRAFTSMITH_PROVIDER=bedrock: the bedrock provider needs the 'boto3' package: pip install 'draftsmith[aws]'
$ echo $?
2
```

To serve on a different port, point uvicorn at the same factory:

```bash
uvicorn --factory draftsmith.web.provider:create_app_from_env --host 127.0.0.1 --port 8080
```

## Security posture: localhost only

**v1 has no authentication, no authorization, no rate limiting and no TLS. It
is a tool you run on your own machine, and the port must never be exposed
beyond loopback.** That is a decision, not an omission — see the spec's "Out of
scope". The single control that makes "no auth" acceptable is a socket nothing
else can reach, so `serve()` refuses any non-loopback host outright rather than
merely defaulting to `127.0.0.1`.

What the design does defend against, given that it feeds LLM output and your
own text into Markdown, HCL and a web page:

- **Markdown injection.** Every engine-derived string in either Markdown file
  passes through one shared escape function (`& < > | ` [ ]` plus control-character
  replacement), so a crafted component name cannot forge a table, a heading, a
  link or an image beacon.
- **Terraform injection.** No LLM ever writes HCL. Model text reaches the
  skeleton only as an identifier produced by a slug pipeline that is asserted
  against `^[a-z][a-z0-9_]{0,62}$` before rendering, or as a sanitized,
  truncated, single-line `#` comment. Nothing else is interpolated into a
  resource name or an attribute value.
- **The browser.** The chat page is one vanilla-JS file with no build step and
  no third-party code; every dynamic string reaches the DOM through
  `textContent`. Nothing is fetched from another origin: its two typefaces
  (Inter and JetBrains Mono, OFL-1.1) are files in the package, and every file
  in that directory is pinned by SHA-256 in `tests/test_static_page_assets.py`.
  Every response carries
  `Content-Security-Policy: default-src 'self'; frame-ancestors 'none'; form-action 'self'`
  and `X-Content-Type-Options: nosniff`.
- **Key hygiene.** Credentials come only from the environment and the IAM
  chain. Adapter and startup error messages are assembled from fixed strings —
  they never contain a request body, a response body, prompt text, a header, a
  credential, or the value of an environment variable — and the session view the
  API returns never contains a prompt template or a raw model payload.
- **Sessions.** Server-generated UUID4 ids, a one-hour TTL, a 100-session cap
  that answers 429, a 32 KB body cap and a 4000-character message cap.
- **Prompt injection containment.** A hostile model response is never executed,
  never becomes HCL outside a comment, never renders as HTML, and only ever
  validates through closed pydantic models. At worst it produces ugly escaped
  text or a clean stage error that rolls the session back.

## Limitations — read before you trust a number

- **Costs come from a snapshot, not from AWS.** Rates were hand-curated from
  public pricing pages on the date recorded in
  `draftsmith/pricing/data/pricing_snapshot.json` (`meta.snapshot_date`) and
  **will drift**. Treat the estimate as an order-of-magnitude sanity check, not
  a quote. There is no live pricing API.
- **The estimate is deliberately incomplete, and says so.** Three regions
  (`us-east-1`, `us-west-2`, `eu-west-1`) and ten component kinds are priced.
  S3 requests and data transfer, NAT data processing, load-balancer capacity
  units, CloudWatch usage, provisioned-capacity DynamoDB, Savings Plans, RIs and
  spot are all excluded, and **every free tier is ignored** — so a small system
  will be quoted higher than you will actually be billed. Anything unpriceable
  is listed with a reason rather than dropped.
- **A design outside the snapshot still renders.** Pick a region or an instance
  type the snapshot does not know and the cost document is produced anyway, with
  those components in the unpriced list. Nothing is silently omitted.
- **The Terraform is a skeleton, not a deployment.** It is deterministic
  boilerplate per component kind, with placeholder variables (AMI id, subnet
  ids) you must fill in. It formats and validates; it has never been applied.
  Components of kind `other` render as a marked stub comment, not a resource.
- **No streaming.** Every stage is a blocking request; the page shows a spinner
  and disables input. A long design call simply takes a while.
- **Sessions are in memory.** They do not survive a process restart, and
  they expire after an hour. (The hosted demo keeps them in DynamoDB instead;
  see [Hosted demo](#hosted-demo).)
- **One design per session, one region per design.** You cannot edit a past
  turn, branch a conversation, resume after completion, or ask for a
  multi-region architecture.
- **The interview is capped at 8 turns.** On the 8th turn draftsmith force-
  completes, records that it did so, and adds an explicit assumption saying the
  unresolved details follow AWS defaults.
- **No diagram**, no CLI, and no live AWS reads of any kind.

## Hosted demo

The same application also runs as a public portfolio demo on AWS — a separate
**hosted mode** that changes nothing above. It is built by its own factory,
`create_hosted_app`, which runs the built-in demo model only: no provider can
be selected, no API key is held, and the deployment archive does not even
contain the adapters. One Lambda function behind CloudFront serves it,
sessions live in a DynamoDB table with a one-hour expiry, and cost under abuse
is bounded by hard caps on concurrency and table throughput — with one stated
exception, CloudFront itself. There is no login; the page says so, and tells
visitors not to enter anything confidential.

The infrastructure is Terraform under `infra/`, deployed only by a manually
dispatched GitHub Actions workflow (`.github/workflows/deploy.yml`) that
assumes a narrowly scoped role through OIDC, waits for the owner's approval on
every run, and ends with a live smoke check. Everything about operating it —
the one-time bootstrap, deploying, the kill switch, the cost ceilings, what is
stored and logged, and what only the live check can prove — is in
[`docs/HOSTED.md`](docs/HOSTED.md). Localhost mode is unchanged by any of it:
`python -m draftsmith.web` still binds loopback only, and the security posture
above still applies to it.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check .
.venv/bin/python -m mypy
.venv/bin/python -m pytest
```

The whole suite runs **offline with every credential unset and neither provider
SDK installed** — CI enforces exactly that, scrubbing `AWS_*` and
`ANTHROPIC_API_KEY` before pytest and always deselecting the `live_eval`
marker. The fixture client is pure Python, so a test that tried to reach the
network would fail rather than quietly succeed.

### The second tree: `tests_browser/`

`tests/` drives the API through FastAPI's `TestClient`. It never loads the chat
page, never applies the stylesheet and never runs `app.js` — so it could not
see that `.spinner { display: flex }` was overriding the `hidden` attribute the
script sets, which left the spinner on screen while idle and the answer box
live after the interview had ended. The page's behaviour is tested in a real
engine instead:

```bash
.venv/bin/pip install playwright && .venv/bin/playwright install chromium
.venv/bin/python -m pytest tests_browser
```

Besides those two defects it covers the layout itself: which step the rail
marks at each stage, the three columns and their one-column fold, that the
bundled typefaces are the ones the glyphs are drawn in, the deliverable
previews, that **New design** leaves nothing of the last design behind, and
that markup or a 400-character word in a session view creates no element and
does not widen the page.

It is a separate tree with its own blocking CI job, not a marker, because the
offline suite must pass with only the `dev` extra installed. That job deselects
nothing, and `tests/test_browser_suite_wiring.py` fails the offline suite if
the job or the tree is removed or narrowed.

One thing to know before adding to it: the page is served with
`default-src 'self'`, which forbids in-page `eval`, and Playwright's
`wait_for_function` polls by evaluating in the page. It appears to work when
its condition is already true on the first look and fails otherwise. Wait with
`expect(locator)` instead.

Optional live replays of the eval scenarios against a real provider run only
when `DRAFTSMITH_LIVE_EVALS=1`, credentials are present and
`DRAFTSMITH_PROVIDER` names a real provider. They never run in CI and a live
failure never blocks it.

The pricing snapshot is vendored from the sibling project spend-sentinel and
extended; provenance is in [`NOTICE`](NOTICE).

## Not in v1

Diagram generation, streaming/SSE, a persistent session store, authentication
and public-hosting hardening, a CLI, a shared pricing package, live pricing,
component kinds beyond the closed ten, multi-region designs, and LLM-generated
HCL under any circumstances. The spec's "Out of scope" section is the complete
list.
