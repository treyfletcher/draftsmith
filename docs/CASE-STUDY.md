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

Twenty real defects were found and fixed before anything reached `main`.
None were found by running the app; all came from a gate.

| Found by | Defect | Why it matters |
|---|---|---|
| Tester (1) | The error taxonomy did not enforce its own single-line contract | Containment was accidental; the real adapters were exactly where multi-line provider text would arrive |
| Tester (1) | A validator message with newlines forged extra bullets and a second header **inside the repair prompt** | Prompt injection into the very prompt asking the model to correct itself |
| Reviewer (1) | The same hole reachable through a hostile *field name*, via `extra="forbid"` | The reported vector was one of two |
| Tester (1) | A deeply nested payload escaped as `RecursionError` instead of failing closed | Would have become a 500 with a traceback once the web layer landed |
| Tester (2) | `count = 10**400` made the cost estimator raise `decimal.InvalidOperation` | A model-valid payload could kill the estimate |
| Tester (2) | Negative usage values priced to negative dollars and offset the total | A crafted design could mask real cost under a total |
| Reviewer (2) | The eval harness compared a repair scenario's stage order as a **set** | A stage-ordering regression was invisible to the harness; the tester had flagged the checker as loose, not as order-blind |
| Tester (3) | A single-instance component emitted `count.index` with no `count` | `terraform validate` rejected it — and the fixture set had no `count == 1` case, so CI structurally could not see it |
| Tester (3) | `re.match` accepted a trailing newline in an HCL identifier | `$` matches before a trailing newline; the guard did not do what it existed to do |
| Reviewer (3) | The same `re.match` bug at a **second** call site, the region token | That one was live: `us-east-1\n}` could have reached an HCL value |
| Reviewer (3) | Two tests passed when the behaviour they claimed to protect was mutated away | Vacuous pins: a green check that cannot fail |
| Tester (4) | `python-hcl2` was never installed by CI, so **148 tests silently skipped** | Every CI run since increment 3 was green on a suite missing the entire Terraform-injection property |
| Tester (4) | A 422 reflected a client-supplied field name | Broke the "never echo input" posture the error layer claimed |
| Tester (5) | The adapter class-name guard accepted an AWS access key id | An access key id is 20 uppercase alphanumerics — a valid identifier — so "it looks like a class name" admitted exactly the shape a credential takes |
| Tester (5) | The public `classify_failure` interpolated its exception name without sanitizing it | The R42 guarantee was a property of one call path rather than of the function that builds the message |
| Reviewer (5) | Tightening that guard silently demoted `ProfileNotFound` to a retryable transport error | The name is both matched against our tables and printed; sanitizing before the match broke classification for every botocore class without an `Error` suffix |
| Reviewer (5) | The R18 live replay graded every run against a call log nothing wrote to | Its assertion could never pass, and nothing noticed because the test skips unless you hold credentials |
| Reviewer (5) | The same replay graded a real model against the fixture script's quirks | A provider that answered correctly first time would have been failed for not needing a repair |
| Reviewer (5) | The class-name guard still passed an AWS access key id with `Error` appended, into a rendered 502 | The suffix test was a necessary condition mistaken for a sufficient one; found by probing the surface a user sees, not the exception |
| Reviewer (5) | This case study's own numbers and three of its attributions were wrong | The document invites verification; see below |

Plus one ruling rather than a bug: overlapping requests on a single session could
lose an update. Low severity under a localhost, one-user posture — but the
reviewer built the race, reproduced a silently dropped answer, and fixed it with
a per-session lock, because "your message was accepted" followed by "your message
is gone" is a correctness fault, not a concurrency nicety.

The two most instructive entries are from increments 3 and 4, because they are
the same failure twice: **a check that reports success while structurally unable
to fail.** First a Terraform validation job whose fixtures never exercised the
broken branch; then a test dependency CI never installed, so 148 tests collected
zero and the run stayed green. Neither is a bug in the feature code. Both would
have shipped a security property that was never actually verified. The fixes
were made at the cause — a coverage skeleton with every component kind and both
count branches; a declared dependency plus a module-level import that turns
absence into a loud collection error.

The bug that best justifies the whole design, though, is the repair-prompt
injection: user- and model-derived text flowing unsanitized into the prompt that
asks the model to fix itself. Every other guard in the system assumes model
output is untrusted. That one place assumed our own scaffolding was safe.

The last two rows are the ones I would keep if I could keep only two, because
they are about the gates rather than the code.

The `ProfileNotFound` regression was introduced *by a fix*, in the same commit
that closed a real security hole, and it was caught by a test written for the
fix rather than by the fix's own reasoning. `exception_name` was doing two jobs
— matched against our tables, and printed into a message — and only the second
one leaks. Hardening the parameter at the top of the function looked like
defence in depth and was actually a silent behaviour change: a dead AWS profile
started reporting as a retryable network failure. Security fixes get the same
regression scrutiny as features, or they buy safety with correctness.

And this document was wrong about itself. Its "By the numbers" section was
written before the final increment's tests existed, so the headline test count
was ~19% low and the closing "0 known bugs at release" was published while two
strict `xfail` markers named two open defects. Three rows of the defect table
credited the reviewer with bugs the tester had found and reported — the error
ran in the flattering direction, in the artifact meant to be the public record.
The pipeline caught it because the tester's increment-5 suite asserts the
document's claims against the repository: the stated test count is compared to a
real `--collect-only`, and "0 known bugs" is checked by scanning the suite for
strict `xfail`s naming a bug. A published claim that no test can check is a
claim nobody is checking, and a case study about verification gates has no
business being the one document exempt from them.

## What running it found, after v1.0.0

The sentence above — *none were found by running the app* — was true when it
was written and is the reason this section exists. Every one of those twenty
defects came from a gate, because during the build nobody ran the app: the
suite drives the API through a test client, and the tests were green. Three
months after the tag, the quickstart was run in a browser for the first time
and three defects turned up in a few minutes.

| Found by | Defect | Why the suite could not see it |
|---|---|---|
| Running it | The "Working…" spinner was on screen at every stage, idle included | `app.js` set `hidden` correctly; `.spinner { display: flex }` overrode the browser's `[hidden]` rule. No test loaded the stylesheet |
| Running it | The answer box stayed live after the interview ended, so the page could send a message the server answers with 409 | The same CSS rule, on `.composer`. The server was right, and the API tests asserted exactly that — on the server |
| Running it | The demo offered two architectures and designed the same one whichever was chosen, while its own rationale said the choice "is carried through to the design" | The quickstart test picked the second candidate and asserted that three non-empty files came back |

The first two are one missing *kind* of check: nothing executed the page.
`tests_browser/` now does, in its own blocking CI job, asserting on computed
styles rather than on what the script intended. The third is the project's
characteristic defect once more — a check that reports green while unable to
fail — in a fixture rather than a test: the demo satisfied every contract the
SELECTION stage has while erasing the one distinction the stage exists to
carry. Its tests now assert on what the choice changes: the components, the
Terraform resources and the cost.

Two smaller things the fix turned up are worth recording because they are the
same shape again. The first draft of the browser tests waited with
`wait_for_function`, which polls by evaluating inside the page; the page's own
`default-src 'self'` policy forbids that, so those waits only passed when the
condition was already true on the first look. And the suite's own
`importorskip` scan was a text match that could not tell a call from a
mention — it flagged a module for listing the word among the things it
forbids. It reads the syntax tree now.

The page was then redesigned (a stage rail, the work in the centre, the
transcript beside it), and the browser tree grew from 14 tests to 51 to hold
it. The redesign is also the first time `web/static/` holds anything the R38
text scans cannot read: two bundled font files, because the page's own
`default-src 'self'` policy rules out a font host. R38 says "no external
resources, and no third-party JS", and they are neither, but they are
third-party bytes in a directory whose whole defence was being readable. So
the directory is now a closed set: three scanned page files, and four font
and licence files pinned by SHA-256.

## By the numbers

Measured at the last commit of increment 8, the hosted demo's final
increment. Three of these figures are checked by the suite on every run: the
test count against what the repository collects, the defect count against the
table above, and the acceptance-criteria count against v1's spec. The rest were
measured once, at that commit; the commit message says how.

~9,600 lines of Python (7,214 in the `draftsmith` package, 2,342 in
`hosting/`) plus ~1,800 lines of prompts, pricing data and page files,
~1,200 lines of Terraform and policy templates and ~740 lines of GitHub
Actions workflow, guarded by ~43,900 lines of tests (the Python under
`tests/`, `tests_browser/` and `tests_dynamodb/`, and the `terraform test`
files under `infra/demo/tests/`): **5,881 tests, running offline and
credential-free in about three and a half minutes (218 seconds)** on Python 3.13, covering
all 15 acceptance criteria of v1 (the hosted demo's own criteria are tracked in its
spec and test reports; two of them can only be met by the first live
deploys). 226 commits across 8 increments; 11 pull requests merged
and the twelfth, increment 8, open. Strict mypy and ruff clean throughout. 20
pre-merge defects, 0 known bugs at release — the hosted demo's own defects
(BUG-12 to BUG-17) were found and fixed before each merge, and no strict
`xfail` marker names an open bug.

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
