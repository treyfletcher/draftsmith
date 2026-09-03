# Case study: draftsmith

*How I directed a four-agent AI development pipeline to ship an LLM-driven AWS
architecture assistant that never lets the model write the artifacts — and what
five rounds of review gates caught on the way.*

## The problem

"Design me something on AWS" is a question a language model answers fluently and
unreliably. It will happily produce a plausible architecture, an invented price,
and a block of Terraform that does not parse — and the three failures look
identical on screen. The fluency is the hazard: an architecture document that is
80% right and confidently wrong about the 20% is worse than no document, because
someone will build from it.

draftsmith is a localhost chatbot that interviews you about a system, then
produces three artifacts: an architecture document, a monthly cost estimate, and
a Terraform skeleton. The interesting constraint is what the model is *not*
allowed to do. It never writes a line of Markdown that reaches a document, never
writes a line of HCL, and never states a price. It fills in closed, validated
data structures; deterministic Python code renders everything a human reads.

## What makes the design worth reading

**The model chooses *what*; code decides *how*.** Every stage output is a
pydantic-validated tool call against a closed schema — a five-member stage enum,
a ten-member component-kind union with typed sizing fields, a fixed five-pillar
review. Costs are computed by nine hard-coded formulas over a vendored pricing
snapshot; the model supplies sizes, never dollars. Terraform is rendered from a
per-kind template registry, and model text reaches HCL only as a slugged
identifier asserted against `^[a-z][a-z0-9_]{0,62}$` or as a sanitized `#`
comment. A hostile or hallucinating model can at worst produce ugly escaped text
or a clean error — it has no path to a link, a heading, a resource attribute, or
a DOM node.

**Fail closed, with exactly one second chance.** An invalid payload buys one
repair attempt built from a pinned template that names the schema violations and
nothing else. A second failure is a `StageError`, and the engine's
commit-on-success discipline means the stored session is byte-for-byte what it
was before the request — mid-chain failures included — so the client's contract
is simply "send the identical request again." That rollback is asserted by
comparing serialized sessions before and after an injected failure, not by
inspection.

**Nothing is silently dropped, anywhere.** A component that cannot be priced
appears in an `unpriced` list with exactly one reason from a closed enum,
assigned by a documented priority order. A design in an unsupported region still
renders a cost document — honestly marked, every component unpriced. The spec's
"Out of scope" section is longer than most of its requirement sections, on
purpose.

**Offline determinism as a first-class requirement.** The entire suite —
including a four-scenario eval harness and a full end-to-end web session — runs
with no network, every credential unset, and neither provider SDK installed. CI
enforces it by scrubbing the environment before pytest. The two real adapters
import their SDKs lazily and are the only modules allowed to touch them, which
an AST test over every module asserts alongside the rest of the layering rules.
The three deliverables are byte-identical across runs and processes: no
timestamps, no randomness, fixed zip metadata.

**Layered sanitization, deliberately split.** Shape is enforced at the boundary
(the error taxonomy flattens every message to one line; the HTTP layer caps
length), and *content* is enforced at the source: an adapter never interpolates
provider text into a message at all. Every adapter error is assembled from
module constants plus, at most, the exception's class name and an integer HTTP
status — so request bodies, prompts, headers, keys and environment values have
no path in. That split was made explicit because increment 4's review pointed
out that the boundary check alone guarantees nothing about content.

## How it was built

I designed a four-agent pipeline — PM/planner, coder, tester, PR reviewer — with
the role boundaries of a real team, and directed it through five increments, one
branch and one PR each:

- The **PM agent** turned the brief into a spec: 46 numbered requirements, 15
  Given/When/Then acceptance criteria, a security section where every line is a
  testable claim, and module boundaries written as rules rather than advice.
- The **coder** implemented each increment, forbidden from writing tests or
  editing the spec. Every ambiguity became a numbered, argued assumption in the
  PR description — escalated to me in writing, never silently resolved.
- The **tester** wrote suites against the acceptance criteria and the code as
  written, forbidden from patching application code. A defect became a strict
  `xfail` marker plus a bug report — never a quiet fix.
- The **PR reviewer** reviewed each diff against the spec, empowered to commit
  fixes for confirmed blockers, each pinned by a test in the same commit.

I sat above the pipeline: approving the spec, splitting increment 1 so the LLM
layer could be judged before the rest was committed to, ruling on escalated
questions (where to fix a Decimal overflow; whether a localhost-only race is
worth a lock), ratifying a spec amendment when the coder proved a field was
unpopulatable, and holding the merge decision. Every stage left an artifact —
spec, PR description, test report, review — preserved in `docs/`.

## What the process caught

Twelve real defects were found and fixed before anything reached `main`. None
were found by running the app; all came from a gate.

| Found by | Defect | Why it matters |
|---|---|---|
| Reviewer (1) | The error taxonomy did not enforce its own single-line contract | Containment was accidental; the real adapters were exactly where multi-line provider text would arrive |
| Tester (1) | A validator message with newlines forged extra bullets and a second header **inside the repair prompt** | Prompt injection into the very prompt asking the model to correct itself |
| Reviewer (1) | The same hole reachable through a hostile *field name*, via `extra="forbid"` | The reported vector was one of two |
| Tester (1) | A deeply nested payload escaped as `RecursionError` instead of failing closed | Would have become a 500 with a traceback once the web layer landed |
| Tester (2) | `count = 10**400` made the cost estimator raise `decimal.InvalidOperation` | A model-valid payload could kill the estimate |
| Tester (2) | Negative usage values priced to negative dollars and offset the total | A crafted design could mask real cost under a total |
| Reviewer (2) | The eval harness compared a repair scenario's stage order as a **set** | A stage-ordering regression was invisible to the harness |
| Reviewer (3) | A single-instance component emitted `count.index` with no `count` | `terraform validate` rejected it — and the fixture set had no `count == 1` case, so CI structurally could not see it |
| Reviewer (3) | `re.match` accepted a trailing newline in the region token | `us-east-1\n}` could have reached an HCL value |
| Reviewer (3) | Two tests passed when the behaviour they claimed to protect was mutated away | Vacuous pins: a green check that cannot fail |
| Reviewer (4) | `python-hcl2` was never installed by CI, so **148 tests silently skipped** | Every CI run since increment 3 was green on a suite missing the entire Terraform-injection property |
| Reviewer (4) | A 422 reflected a client-supplied field name | Broke the "never echo input" posture the error layer claimed |

Plus one ruling rather than a bug: overlapping requests on a single session could
lose an update. Low severity under a localhost, one-user posture — but the
reviewer built the race, reproduced a silently dropped answer, and fixed it with
a per-session lock, because "your message was accepted" followed by "your message
is gone" is a correctness fault, not a concurrency nicety.

The two most instructive entries are the last two of increment 3 and 4, because
they are the same failure twice: **a check that reports success while
structurally unable to fail.** First a Terraform validation job whose fixtures
never exercised the broken branch; then a test dependency CI never installed, so
148 tests collected zero and the run stayed green. Neither is a bug in the
feature code. Both would have shipped a security property that was never
actually verified. The fixes were made at the cause — a coverage skeleton with
every component kind and both count branches; a declared dependency plus a
module-level import that turns absence into a loud collection error.

The bug that best justifies the whole design, though, is the repair-prompt
injection: user- and model-derived text flowing unsanitized into the prompt that
asks the model to fix itself. Every other guard in the system assumes model
output is untrusted. That one place assumed our own scaffolding was safe.

## By the numbers

~5,600 lines of Python plus ~1,050 lines of prompts, pricing data and frontend,
guarded by ~12,300 lines of tests: **1,966 tests, running offline and
credential-free in under 20 seconds**, covering all 15 acceptance criteria. 65
commits across 5 increments and 5 PRs. Strict mypy and ruff clean throughout. 12
pre-merge defects, 0 known bugs at release.

## What v2 looks like

A live pricing adapter behind the existing `PricingSource` protocol, with the
snapshot as fallback. Streaming stage progress — the web layer is already
request-atomic, so progress events are additive. A persistent session store
behind the existing four-method `SessionStore` protocol. More component kinds
(the union, the pricing formulas and the template registry are three parallel
registries keyed by one enum) and more regions (one snapshot edit). A diagram
renderer taking the same finished `FinalDesign` the other three renderers take.

Each lands behind an interface that already exists — which was the point of
drawing the boundaries where they are, and of enforcing them with a test that
walks every module's imports.
