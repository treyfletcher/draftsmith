# Spec: draftsmith v1 — AWS solutions-architect chatbot

Status: APPROVED — increment 1 split: R1–R6 (LLM layer) handed to tester before R7–R16 (stages & engine)
Branch strategy: one branch + PR per increment (feature/ds-i1 … feature/ds-i5), each targeting main

## Summary

draftsmith is a localhost web chatbot that interviews the user about a system they want to build on AWS, reasons through a fixed sequence of structured LLM stages (INTERVIEW → CANDIDATES → SELECTION → DESIGN → COMPLETE), and produces three downloadable deliverables: an architecture document (Markdown), a monthly cost estimate (Markdown, priced from a vendored + extended pricing snapshot), and a Terraform skeleton (zip of deterministic per-kind templates — never LLM-generated HCL). Every stage output is a pydantic-validated tool call with exactly one repair retry, then a fail-closed `StageError` that leaves the session uncorrupted. The LLM layer is provider-agnostic: an `LLMClient` protocol with AWS Bedrock and Anthropic API adapters plus a deterministic `FixtureLLMClient`, so the entire test suite — including an eval harness of golden scenarios and a full TestClient web-session flow — runs offline with all credentials unset (CI-enforced). v1 is a localhost-only demo (bind 127.0.0.1, no auth, documented), no streaming, no diagram. Delivered as five increments, one PR each.

## Requirements

Each requirement is verifiable offline with the `FixtureLLMClient` (and fixture data) unless noted. "Engine-derived string" below means any string originating from user input or an LLM response.

### LLM layer

- R1: `draftsmith/llm/client.py` defines the provider-agnostic contract: an `LLMClient` `typing.Protocol` with a single method `complete(request: LLMRequest) -> LLMResponse`, plus frozen pydantic models `LLMRequest` (system prompt, message list of `{role: "user"|"assistant", content}` turns, `tools: list[ToolSpec]`, `tool_choice` naming one required tool, `max_tokens`), `ToolSpec` (name, description, JSON-schema dict `input_schema`), and `LLMResponse` (optional text, `tool_calls: list[ToolCall]` where `ToolCall` = name + raw `input` dict, `stop_reason`). No provider SDK types appear anywhere in this module's signatures.
- R2: `llm/client.py` also defines the error taxonomy, all single-line-message exceptions: `LLMError` (base) with subclasses `LLMTransportError` (network failure, timeout, HTTP 5xx, throttling — `retryable=True`), `LLMAuthError` (missing/invalid credentials — `retryable=False`), and `LLMResponseError` (provider returned a payload the adapter cannot parse — `retryable=True`). Adapters may raise only these from `complete`.
- R3: `llm/structured.py` provides `StructuredCaller.call(client, request_parts, output_model: type[BaseModel]) -> output_model`, which builds a `ToolSpec` from `output_model.model_json_schema()`, forces that tool via `tool_choice`, and validates the response: it requires exactly one tool call whose name matches the spec and whose `input` validates against `output_model`. Extra tool calls, a missing tool call, a wrong tool name, or pydantic validation failure are all treated as validation failure.
- R4 (repair retry — pinned): On the first validation failure, `StructuredCaller` makes exactly one repair attempt: it appends the model's failing assistant turn to the message list, followed by a user turn built from this template (normative content; whitespace may vary):

  ```
  Your previous response did not produce a valid <tool_name> tool call.
  Problems:
  - <problem line>
  - <problem line>
  Call the <tool_name> tool again with a corrected payload that satisfies its
  input schema. Do not include any other content.
  ```

  Problem lines are, for pydantic failure, one line per validation error formatted `<dotted.loc>: <msg>`; for a missing/extra/wrong-name tool call, the single line `expected exactly one <tool_name> tool call`. The repair request is otherwise identical (same system prompt, same tool spec, same `tool_choice`).
- R5 (fail closed — pinned): If the repair attempt also fails validation, `StructuredCaller` raises `StageError(stage, detail, retryable=True)` (defined in `core/errors.py`). `LLMTransportError`/`LLMResponseError` from the client propagate wrapped in `StageError(retryable=True)` without consuming the repair attempt budget for a *future* call (each `call()` invocation has its own single-repair budget); `LLMAuthError` wraps as `StageError(retryable=False)`. `StructuredCaller` never returns a partially valid object and never mutates session state — commit semantics live in the engine (R16) and web layer (R37).
- R6: `llm/fixture.py` provides `FixtureLLMClient`, a deterministic offline `LLMClient` in the style of spend-sentinel's `FixturePricingClient`: constructed from an ordered script of canned responses and/or errors (`list[LLMResponse | LLMError]`), it returns them in sequence, records every request in `self.calls` for assertions, and supports an optional `on_call` hook. A script entry that is an exception instance is raised. Exhausting the script raises `AssertionError` (test bug, not product behavior). Helpers build a valid `LLMResponse` from a pydantic payload dict in one line so eval scenarios stay readable.

### Stages & engine

- R7: `core/models.py` defines `StageId` as a closed enum: `INTERVIEW`, `CANDIDATES`, `SELECTION`, `DESIGN`, `COMPLETE`. The only legal transitions, enforced by `core/engine.py`, are INTERVIEW→CANDIDATES (interview complete), CANDIDATES→SELECTION (candidate set produced), SELECTION→DESIGN (user choice recorded + rationale produced), DESIGN→COMPLETE (final design produced). Any other transition attempt raises a programming-error exception (not `StageError`).
- R8: Each stage's prompt is a Markdown template shipped as package data under `draftsmith/stages/prompts/` and filled deterministically (no timestamps, no randomness). The DESIGN prompt embeds, generated from the pricing snapshot at prompt-build time: the closed component-kind list (R14), the allowed EC2 `instance_type` values, EBS volume types, RDS `engine:instance_class` pairs, load-balancer types, and the snapshot's supported regions — all sorted so the prompt is byte-stable for a given snapshot. The INTERVIEW prompt enumerates the snapshot's supported regions and instructs the model to establish exactly one target region from that list and report it in `InterviewTurn.region` (R9) as soon as it is known; the accumulated `RequirementsSpec.region` (R10) is then supplied to the DESIGN prompt as the intended region.
- R9 (InterviewTurn — pinned): The INTERVIEW stage's output model is:

  ```python
  class InterviewTurn(BaseModel):
      notes: list[str] = []        # new requirement facts learned this turn
      assumptions: list[str] = []  # assumptions the model is making explicit
      question: str | None         # next question for the user
      complete: bool               # interview finished
      region: str | None = None    # target AWS region, once established (amendment 2026-08-28)
  ```

  with a model validator enforcing XOR: valid iff (`complete is False` and `question` is a non-empty string) or (`complete is True` and `question is None`). A violation is a validation failure and goes through the R4 repair path. `region` participates in **no** XOR rule and may be set (or omitted) on any turn, including the completing turn; it is free-string at model time and is **not** validated against the snapshot's supported regions in the stage layer — consistent with `FinalDesign.region` (R15), validation against supported regions happens at cost time (R24). A turn omitting `region` is always valid.
- R10: The engine accumulates interview state across turns: each successful `InterviewTurn` appends its `notes` and `assumptions` (in order, duplicates preserved) to the session's growing `RequirementsSpec` (`notes: list[str]`, `assumptions: list[str]`, `region: str | None`, `forced_complete: bool`). Region accumulation (amendment 2026-08-28): the **last non-null** `InterviewTurn.region` across the interview wins, so a later turn may correct an earlier answer; a turn with `region=None` leaves the accumulated `RequirementsSpec.region` unchanged (it never resets it to `None`). The full transcript (user and assistant messages) is replayed to the LLM on every interview call.
- R11 (turn cap — pinned): The interview allows at most 8 LLM interview turns (one per user message processed in INTERVIEW, the session-creation opening turn included). If the 8th turn's `InterviewTurn` still has `complete=False`, the engine force-completes: it discards the pending `question`, keeps the turn's `notes`/`assumptions`, sets `forced_complete=True`, appends the exact assumption string `"Interview reached the 8-turn limit; unresolved details are assumed to follow AWS defaults."`, and transitions to CANDIDATES. The LLM is never asked to "confirm" the forced completion.
- R12: The CANDIDATES stage produces `CandidateSet` containing 2–3 `CandidateOption`s (`id`, `title`, `summary`, `tradeoffs: list[str]` with ≥1 entry) where `id` values are unique and match `^[a-z][a-z0-9_-]{0,31}$`; a set with 0, 1, or >3 options, or duplicate/invalid ids, is a validation failure (R4 repair path).
- R13: The SELECTION stage takes a user-chosen `candidate_id` that must exist in the stored `CandidateSet` (checked by the engine before any LLM call), then calls the LLM to produce a `Selection` (`candidate_id` echoing the choice — mismatch is validation failure — plus `rationale: str`).
- R14 (component kinds — pinned): `ArchitectureComponent` uses a closed kind enum with exactly these members and typed sizing fields (a discriminated union on `kind`; unknown kinds or missing/extra sizing fields fail validation):

  | kind | sizing fields |
  | --- | --- |
  | `ec2_instance` | `instance_type: str`, `count: int` (≥1, default 1) |
  | `ebs_volume` | `volume_type: Literal["gp2","gp3","io1","io2","st1","standard"]`, `size_gb: int` (≥1), `count: int` (≥1, default 1) |
  | `rds_instance` | `engine: Literal["postgres","mysql"]`, `instance_class: str`, `multi_az: bool`, `storage_type: Literal["gp2","gp3","io1"]`, `allocated_storage_gb: int` (≥1) |
  | `nat_gateway` | `count: int` (≥1, default 1) |
  | `load_balancer` | `lb_type: Literal["application","network"]` |
  | `lambda_function` | `memory_mb: int` (128–10240), `est_invocations_per_month: int | None`, `avg_duration_ms: int | None` |
  | `dynamodb_table` | `est_reads_per_month: int | None`, `est_writes_per_month: int | None`, `est_storage_gb: int | None` |
  | `s3_bucket` | `est_storage_gb: int | None` |
  | `sqs_queue` | `queue_type: Literal["standard","fifo"]`, `est_requests_per_month: int | None` |
  | `other` | `description: str` (required, non-empty) — always unpriced (R23) and stub-templated (R30) |

  Every component additionally has `name: str` (non-empty, ≤100 chars, free text — sanitization happens at render time, never at model time) and `summary: str`.
- R15: The DESIGN stage produces `FinalDesign`: `title`, `overview`, `region: str` (free-string at model time; validated against the snapshot at cost time per R24), `components: list[ArchitectureComponent]` (≥1), and `well_architected: WellArchitectedReview` — a model with exactly five required pillar entries (`operational_excellence`, `security`, `reliability`, `performance_efficiency`, `cost_optimization`), each a `PillarReview` (`notes: str`, `risks: list[str]`).
- R16 (commit-on-success — pinned): The engine mutates a session only after a stage's structured call fully succeeds; a `StageError` at any point leaves the stored session exactly as it was before the triggering request (stage, transcript, accumulated data all unchanged), so the identical request can be retried. This is implemented by operating on a deep copy of the session and swapping it in only on success (see R37 for the HTTP-level contract), and is asserted by tests that inject a failure and compare the stored session before/after.

### Eval harness

- R17: `tests/evals/` contains 3–4 golden scenarios, each an ordered `FixtureLLMClient` script plus structural assertions, run as ordinary offline pytest tests: (a) a classic three-tier web app (load balancer + EC2 + RDS), (b) a serverless API (Lambda + DynamoDB + S3 + SQS), (c) a vague-user interview that hits the 8-turn forced-complete path, (d) a repair-retry scenario where one stage first returns an invalid payload. Assertions are structural, not string-equality on prose: stage sequence traversed, candidate count within 2–3, every `FinalDesign` component kind in the closed enum, region in the snapshot, every component either priced or listed unpriced with a reason, all three deliverables render without error.
- R18: Live-replay evals (same scenarios against a real provider) exist behind the pytest marker `live_eval` and run only when `DRAFTSMITH_LIVE_EVALS=1` and provider credentials are set; CI always deselects the marker. A live failure never blocks CI.

### Pricing & cost

- R19: `draftsmith/pricing/source.py` is copied verbatim from spend-sentinel (`PricingSource` protocol: `get_rate(region, service_key, price_key) -> Decimal | None`), and `pricing/snapshot.py` is the vendored `SnapshotPricingSource` loader adjusted only for package paths (`draftsmith`, `pricing/data/pricing_snapshot.json`). A repo-root `NOTICE` file records the vendoring provenance (source project, commit/date, what was extended). spend-sentinel is not a package dependency.
- R20 (snapshot extension — pinned): The vendored snapshot keeps spend-sentinel's existing tables and keys verbatim (`aws_instance` hourly per instance type; `aws_ebs_volume` GB-month per volume type; `aws_db_instance.instance` hourly per `engine:class`; `aws_db_instance.storage` GB-month per storage type; `aws_nat_gateway` key `hourly`; `aws_lb` hourly per `application`/`network`) for regions `us-east-1`, `us-west-2`, `eu-west-1`, and adds exactly five serverless tables in every region, with these service_key/price_key pairs and units:

  | service_key | price_key | unit |
  | --- | --- | --- |
  | `aws_lambda` | `gb_second` | USD per GB-second of execution |
  | `aws_lambda` | `requests_per_million` | USD per 1M invocations |
  | `aws_dynamodb` | `read_per_million` | USD per 1M on-demand read request units |
  | `aws_dynamodb` | `write_per_million` | USD per 1M on-demand write request units |
  | `aws_dynamodb` | `storage_gb_month` | USD per GB-month |
  | `aws_s3` | `standard_gb_month` | USD per GB-month (S3 Standard, first tier) |
  | `aws_sqs` | `standard_per_million` | USD per 1M requests |
  | `aws_sqs` | `fifo_per_million` | USD per 1M requests |
  | `aws_cloudwatch` | `logs_ingested_gb` | USD per GB ingested |
  | `aws_cloudwatch` | `logs_storage_gb_month` | USD per GB-month stored |

  Rates are curated by the coder from public AWS pricing pages (Trey sanity-checks at the increment-3 checkpoint); `meta.version`, `meta.snapshot_date`, `meta.sources` record provenance. Free tiers are ignored everywhere (documented in the cost doc's "Not included" section, R26).
- R21 (cost mapping — pinned): `deliverables/cost.py` maps each `FinalDesign` component to a monthly USD `Decimal` using only `PricingSource.get_rate` and these formulas (730 hours/month; `M` = 1,000,000):
  - `ec2_instance`: rate(`aws_instance`, instance_type) × 730 × count
  - `ebs_volume`: rate(`aws_ebs_volume`, volume_type) × size_gb × count
  - `rds_instance`: rate(`aws_db_instance.instance`, f"{engine}:{instance_class}") × 730 × (2 if multi_az else 1) + rate(`aws_db_instance.storage`, storage_type) × allocated_storage_gb
  - `nat_gateway`: rate(`aws_nat_gateway`, "hourly") × 730 × count (data processing not priced)
  - `load_balancer`: rate(`aws_lb`, lb_type) × 730 (LCU charges not priced)
  - `lambda_function`: (memory_mb / 1024) × (avg_duration_ms / 1000) × est_invocations_per_month × rate(`aws_lambda`, "gb_second") + (est_invocations_per_month / M) × rate(`aws_lambda`, "requests_per_million")
  - `dynamodb_table`: (est_reads_per_month / M) × rate(read_per_million) + (est_writes_per_month / M) × rate(write_per_million) + est_storage_gb × rate(storage_gb_month)
  - `s3_bucket`: est_storage_gb × rate(`aws_s3`, "standard_gb_month") (requests and data transfer never priced)
  - `sqs_queue`: (est_requests_per_month / M) × rate(`aws_sqs`, f"{queue_type}_per_million")
- R22: Cost math is deterministic Decimal end to end: each component's monthly cost is computed as `Decimal` and rounded half-up to cents at the component level; the total is the sum of the rounded component values. Floats never enter the computation; rendering formats with exactly two decimals.
- R23 (unpriced taxonomy — pinned): No component is ever silently dropped. A component that cannot be priced appears in the estimate's `unpriced` list with its name, kind, and exactly one reason from the closed enum `service_not_in_snapshot | rate_not_in_snapshot | usage_dependent | region_not_in_snapshot`, assigned by these rules in priority order: (1) `region_not_in_snapshot` when `FinalDesign.region` is absent from the snapshot's regions (applies to every otherwise-priceable component of that design); (2) `service_not_in_snapshot` for kind `other` (always); (3) `usage_dependent` when any usage field required by the R21 formula for that kind (`est_*`, `avg_duration_ms`) is `None`; (4) `rate_not_in_snapshot` when `get_rate` returns `None` for any key the formula needs (e.g. an instance type outside the snapshot).
- R24: Region is constrained twice: the INTERVIEW/DESIGN prompts enumerate only the snapshot's supported regions (R8), and `cost.py` independently validates `FinalDesign.region` against `SnapshotPricingSource.supported_regions` at estimate time, applying R23 rule (1) rather than raising — the cost deliverable always renders, honestly marked.

### Architecture doc

- R25: `deliverables/archdoc.py` renders `architecture.md` from the session's models only (no LLM call, no business logic beyond formatting), with this fixed section order: title (H1 from `FinalDesign.title`); Overview; Requirements (the accumulated notes as a bullet list); Assumptions (accumulated assumptions, incl. the forced-complete string when present, or "None recorded"); Considered options (each candidate's title, summary, tradeoffs, with the selected one marked and the `Selection.rationale` quoted); Components (a table: name, kind, sizing summary); Well-Architected review (five pillar H3 subsections in the fixed R15 order, each with notes and risks); a footer line naming the draftsmith version, pricing snapshot version/date, and region. No wall-clock timestamps anywhere (R46).
- R26: Every engine-derived string placed into `architecture.md` or `cost-estimate.md` passes through an `_escape` function equivalent to spend-sentinel's `render/markdown.py` table: `& < > | ` [ ]` are entity-escaped and non-printable characters replaced with spaces, so a crafted component name or LLM string cannot inject tables, HTML, links/images, or spoof headings. `cost-estimate.md` contains: a components cost table (name, kind, monthly USD), the total, the unpriced list with reasons (when non-empty), a fixed "Not included" section (S3 requests & data transfer, NAT data processing, LCUs, CloudWatch usage, all free tiers, provisioned-capacity DynamoDB), and the snapshot version/date/region footer.

### Terraform skeleton

- R27: `deliverables/terraform.py` holds a registry `dict[ComponentKind, TemplateFn]` mapping each kind to a deterministic pure-Python template function. HCL is never produced by an LLM and never interpolates engine-derived free text outside comments (R29). Kind `other` renders a clearly marked stub comment block (no `resource` block). The rendered skeleton for any valid `FinalDesign` is a fixed function of the design model alone.
- R28 (identifier slugging — pinned, fail closed): Terraform identifiers derive from component names via: lowercase; every character outside `[a-z0-9]` becomes `_`; consecutive `_` collapse; leading/trailing `_` stripped; if the result is empty or does not start with `[a-z]`, it becomes `c_<result>` (or `c_<index>` when empty); truncate to 63 chars; deduplicate within a design by appending `_2`, `_3`, … in component order. The final identifier MUST match `^[a-z][a-z0-9_]{0,62}$`, asserted before rendering — a non-match raises a `DeliverableError` rather than emitting the identifier (fail closed; unreachable by construction, enforced anyway).
- R29: Engine-derived free text appears in the skeleton only inside `#` comments, after sanitization: non-printable characters stripped, newlines replaced with spaces, truncated to 200 chars, and the whole line emitted as a single `# `-prefixed comment. No engine-derived text ever appears in resource names, attribute values, or string literals except the slugged identifier of R28 and snapshot-enumerated values (instance types etc.) that already validated against the closed model.
- R30: The skeleton zip (`terraform.zip`) contains `terraform/versions.tf` (pinned `required_version` and `aws` provider constraint), `terraform/variables.tf` (incl. `region` with the design's region as default, plus placeholder variables the templates need, e.g. AMI id, subnet ids), and `terraform/main.tf` (all component resources in component order). Rendered output is pre-formatted so `terraform fmt -check` passes, and `terraform validate` passes on the fixture-rendered skeletons — checked by a **non-blocking** CI job using `hashicorp/setup-terraform` (the job may fail without failing the workflow).
- R31: `deliverables/bundle.py` produces the three artifacts and the zip with deterministic bytes: fixed entry order, fixed zip metadata (DOS timestamp 1980-01-01 00:00:00, no extra fields, fixed compression settings). Same session state → byte-identical `architecture.md`, `cost-estimate.md`, `terraform.zip` on every call (R46, AC6).

### Web app

- R32: `web/app.py` exposes `create_app(llm_client: LLMClient, store: SessionStore) -> FastAPI`; the core engine and deliverables modules never import anything from `web` and are fully exercisable without it. Default production wiring (module `__main__` / documented uvicorn factory) binds `127.0.0.1` only.
- R33: `web/store.py` defines a `SessionStore` protocol (`get`, `put`, `delete`, `purge_expired`) and `InMemorySessionStore` with per-session TTL (default 3600 s, constructor-configurable) and a session cap (default 100). `get` on an expired or unknown id returns `None` (expired entries are purged). When `put` of a new session would exceed the cap after purging expired sessions, the store refuses and the API returns 429. Session ids are UUID4 strings generated server-side.
- R34 (routes — pinned): The API surface is exactly:
  - `POST /api/sessions` → 201: creates a session and runs the opening INTERVIEW turn (first LLM call) so the response carries the first question; on `StageError` nothing is stored and the error maps per R37.
  - `GET /api/sessions/{id}` → 200 session view | 404.
  - `POST /api/sessions/{id}/messages` body `{"message": str}` → 200: valid only in stage INTERVIEW (else 409 `wrong_stage`). Runs the interview turn; when the interview completes (LLM `complete` or R11 forced), the same request chains the CANDIDATES stage and returns the session in stage SELECTION with the candidate set.
  - `POST /api/sessions/{id}/select` body `{"candidate_id": str}` → 200: valid only in stage SELECTION (else 409 `wrong_stage`); an id not in the candidate set → 409 `unknown_candidate` (no LLM call made). Chains SELECTION rationale + DESIGN and returns the session in stage COMPLETE.
  - `POST /api/sessions/{id}/deliverables` → 200: valid only in stage COMPLETE (else 409 `wrong_stage`); generates and caches the three artifacts on the session (idempotent — repeat calls return the identical byte content).
  - `GET /api/sessions/{id}/deliverables/{name}` for exactly `architecture.md`, `cost-estimate.md`, `terraform.zip` → 200 with correct Content-Type and Content-Disposition; any other `name` → 404; deliverables not yet generated → 409 `not_generated`.
  - `GET /` serves the static chat page.
- R35: The session view returned by every 2xx session response contains: `session_id`, `stage`, the transcript (role + text), and stage-appropriate data (current question during INTERVIEW; candidate set in SELECTION; selection + final design summary and deliverable names in COMPLETE). It never contains prompt templates, raw LLM payloads, or stack traces.
- R36 (error semantics — pinned): Error responses use the body shape `{"error": {"code": str, "message": str, "retryable": bool}}`. Mapping: unknown/expired session → 404 `unknown_session`; wrong-stage and unknown-candidate and not-generated → 409 (codes above, `retryable: false`); store at cap → 429 `session_limit`; request body over 32 KB → 413; `message` over 4000 chars or schema-invalid body → 422; `StageError` → 502 with code `stage_error`, the stage name in `message` (sanitized, single line, no LLM payload echo), and `retryable` copied from the error. A 502 with `retryable: true` invites the client to repeat the identical request.
- R37 (StageError vs session state — pinned): Each engine-invoking request operates on a deep copy of the stored session; the copy replaces the stored session only when the request's entire stage chain succeeds. On `StageError` (502) the stored session is byte-for-byte what it was before the request — including a mid-chain failure (e.g. interview completed but CANDIDATES failed: the interview completion is also rolled back, and re-sending the same message replays it against the fixture/provider).
- R38: The static chat page is a single vanilla-JS/HTML/CSS page with no build step, no external resources, and no third-party JS. All dynamic content is inserted via `textContent` (or equivalent DOM text nodes) — `innerHTML`, `outerHTML`, `insertAdjacentHTML`, and `document.write` never appear in `web/static/` (grep-asserted by a test). While a request is in flight the UI shows a spinner and disables input (no streaming in v1); a 502 `retryable` response renders a retry affordance.
- R39: Every HTTP response carries `Content-Security-Policy: default-src 'self'; frame-ancestors 'none'; form-action 'self'` and `X-Content-Type-Options: nosniff` (middleware; asserted in tests on both API and static responses).

### Adapters

- R40: `adapters/bedrock.py` implements `LLMClient` over the Bedrock `converse` API using the standard IAM credential chain (no key parameters, no key flags); `adapters/anthropic.py` implements it over the Anthropic Messages API using `ANTHROPIC_API_KEY` from the environment only. These are the only two modules in the package importing `boto3` / `anthropic` respectively (import-boundary test, R44), and both import their SDK lazily inside the module so the rest of the package works with neither extra installed.
- R41: Each adapter factors request-building and response-parsing into pure functions testable on canned payload dicts with no network and no SDK client: tests cover a successful tool-use round-trip (LLMRequest → provider request dict; provider response dict → LLMResponse) and malformed responses (missing tool input, unexpected stop reason, empty content) mapping to `LLMResponseError`. Provider throttling/5xx map to `LLMTransportError`; auth/credential errors map to `LLMAuthError`.
- R42: Adapter exception messages are sanitized single lines: exception class + short human summary; they never include request/response bodies, prompt text, headers, or credential material, and never echo environment variable values.
- R43: Provider selection is wiring-only, in the web entry point: `DRAFTSMITH_PROVIDER` ∈ `fixture` (default) | `bedrock` | `anthropic`, with `DRAFTSMITH_MODEL` naming the model id for real providers (and `AWS_REGION` per the AWS chain for Bedrock). A real provider selected with its credentials/SDK missing fails at startup with a sanitized one-line error naming what is missing — never at mid-session request time.

### Cross-cutting: offline & security guarantees

- R44 (import boundaries — pinned by a test): A test walks the AST of every module under `draftsmith/` and asserts: `llm` imports no other draftsmith subpackage; `core` imports only `llm` (and `core`); `stages` imports only `core.models`, `llm` (and `stages`); `pricing` imports no other draftsmith subpackage; `deliverables` imports only `core.models` and `pricing` (protocol + snapshot); `adapters` imports only `llm`; nothing imports `adapters` except `web`; nothing imports `web`. `boto3` appears only in `adapters/bedrock.py`; `anthropic` only in `adapters/anthropic.py`.
- R45: The entire test suite passes with no network access and all credentials unset. CI runs pytest with `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`, `AWS_DEFAULT_REGION`, `AWS_REGION`, `AWS_PROFILE`, and `ANTHROPIC_API_KEY` unset (spend-sentinel `env -u` pattern), on Python 3.11 and 3.12, alongside `ruff check` and strict `mypy`. The `live_eval` marker is always deselected in CI (R18). The default fixture-wired app makes no outbound calls of any kind; real adapters call only their provider's fixed endpoint.
- R46 (determinism — pinned): Given identical session state (or an identical fixture script driving identical state), the three deliverables are byte-identical across runs and processes: no wall-clock timestamps, no randomness, no dict-ordering dependence (sorted where order isn't model-given), fixed zip metadata (R31). Asserted by AC6.

## Out of scope

Explicitly deferred (documented in README as future work; the coder builds none of it):

- Diagram generation (any format).
- Streaming / SSE stage-progress; WebSockets. v1 is request/response with a spinner.
- Persistent session store (Redis/SQLite/disk); sessions do not survive process restart.
- Public hosting hardening: authentication, authorization, rate limiting, TLS, CORS beyond same-origin. v1 is localhost-only by decision, not omission.
- CLI front end.
- A shared spend-sentinel↔draftsmith pricing package; v1 vendors (R19).
- Pricing beyond R20/R21: S3 request/transfer pricing, NAT data processing, LCUs, Lambda/DynamoDB/SQS free tiers, provisioned-capacity DynamoDB, Savings Plans/RI/spot, S3 storage classes beyond Standard, regions beyond the three bundled.
- A `cloudwatch` component kind (the pricing table ships per owner decision; monitoring components land in `other` — see A1).
- Component kinds beyond the R14 closed enum; multi-region designs; LLM-generated HCL under any circumstances; snapshot refresh tooling.
- Editing past turns, branching sessions, multiple designs per session, resuming the interview after COMPLETE.
- Live pricing API integration.

## Dependencies

- External (pinned in `pyproject.toml`, hatchling build backend, Python 3.11+ with CI matrix 3.11/3.12):
  - `pydantic >= 2.7, < 3` — all models and validation.
  - `fastapi >= 0.111, < 1` and `uvicorn >= 0.30, < 1` — web app.
  - Optional extras: `[aws]` → `boto3 >= 1.34, < 2`; `[anthropic]` → `anthropic >= 0.30, < 1`. Neither is required for the offline suite (R40, R45).
  - Dev: `pytest >= 8, < 9`, `pytest-cov`, `ruff >= 0.5`, `mypy >= 1.10`, `httpx >= 0.27, < 1` (FastAPI TestClient).
- Internal: greenfield repo; package root `draftsmith/`; prompts as package data `draftsmith/stages/prompts/*.md`; snapshot as package data `draftsmith/pricing/data/pricing_snapshot.json`; repo-root `NOTICE` (R19).
- Ordering: T1 blocks everything. T2–T3 (llm) block T4 (engine) and T5 (stages). T4 blocks T5; T5 blocks T6 (evals) and T11 (web routes). T7 (snapshot) blocks T8 (cost) and the R8 prompt enumerations in T5 only via a stub-snapshot seam — T5 may build prompts against the vendored base snapshot landing in T7; increment 2 uses the base tables, increment 3 adds the serverless tables. T8–T10 (deliverables) block T12's download tests. T11–T12 block T13's wiring tests only nominally (adapters are unit-tested standalone). T14 trails everything.

## Task breakdown

Increment 1 — feature/ds-i1 (scaffold + LLM protocol + interview):

- T1: Repo scaffold — `pyproject.toml` (deps/extras/pins above), package layout per Modularity notes, ruff + strict-mypy config, pytest wiring with the `live_eval` marker registered, CI workflow with env-scrubbed test job (R45) and a placeholder for the terraform job. (Supports all Rs.)
- T2: LLM contract — `llm/client.py` models + protocol + error taxonomy; `llm/fixture.py` FixtureLLMClient with call recording and error injection. Unit tests: protocol satisfaction, script sequencing, error raising. (R1, R2, R6.)
- T3: StructuredCaller — schema→ToolSpec, validation, the R4 repair message, R5 fail-closed behavior. Table-driven tests: success first try, repair success, repair failure → StageError, transport/auth wrapping, repair-message content assertions. (R3–R5.)
- T4: Core models + engine (INTERVIEW only) — `Session`, `StageId`, `InterviewTurn` XOR validator, `RequirementsSpec`, `ArchitectureComponent` discriminated union (full R14 enum, models only), `core/errors.py`; engine interview loop with notes accumulation, 8-turn forced-complete, commit-on-success; AST import-boundary test. (R7–R11, R14, R16, R44.)

Increment 2 — feature/ds-i2 (remaining stages + eval harness):

- T5: CANDIDATES/SELECTION/DESIGN stages + full state machine — `CandidateSet`/`Selection`/`FinalDesign`/`WellArchitectedReview` models, prompt templates as package data, snapshot-derived prompt enumerations (against the base snapshot), stage chaining, transition enforcement. (R7, R8, R12, R13, R15.)
- T6: Eval harness — golden scenarios (a)–(d) with structural assertions; `live_eval`-marked replay variants gated by `DRAFTSMITH_LIVE_EVALS`. (R17, R18.)

Increment 3 — feature/ds-i3 (deliverables):

- T7: Vendored + extended snapshot — copy `source.py`/`snapshot.py`, curate the five serverless tables per R20 in all three regions, `meta` provenance, `NOTICE`. Snapshot-shape tests (every table present in every region; rates parse as Decimal). Owner rate sanity-check at this increment's checkpoint. (R19, R20.)
- T8: Cost mapper + cost renderer — R21 formulas, R22 Decimal rounding, R23 unpriced taxonomy with priority order, R24 region validation, `cost-estimate.md` renderer with escaping and the fixed "Not included" section. Golden-file tests computing expected cents FROM the snapshot; hostile-string tests. (R21–R24, R26.)
- T9: Architecture doc renderer — R25 section order, escaping shared with T8 (single `_escape` module). Golden-file + injection tests. (R25, R26.)
- T10: Terraform registry + bundle — per-kind templates, R28 slugging with dedup, R29 comment sanitization, `versions.tf`/`variables.tf`/`main.tf`, deterministic zip; non-blocking `terraform fmt -check` + `validate` CI job on rendered fixture skeletons. (R27–R31, R46.)

Increment 4 — feature/ds-i4 (web app):

- T11: Store + app factory + API routes — `SessionStore` protocol, `InMemorySessionStore` (TTL/cap/UUID4), `create_app`, all R34 routes with R35 views, R36 error mapping, R37 deep-copy commit, size limits. Route unit tests with fixture LLM incl. every 4xx/5xx path. (R32–R37.)
- T12: Static chat page + security headers + end-to-end tests — vanilla-JS page (spinner, retry affordance), CSP/nosniff middleware, textContent-only grep test, full TestClient session flow incl. downloads and determinism assertions. (R38, R39, R46; AC5, AC6.)

Increment 5 — feature/ds-i5 (real adapters + polish):

- T13: Bedrock + Anthropic adapters + provider wiring — pure request-build/response-parse functions with canned-payload tests (success + malformed), lazy SDK imports, sanitized errors, `DRAFTSMITH_PROVIDER`/`DRAFTSMITH_MODEL` startup wiring with fail-fast credential checks; opt-in live smoke evals. (R40–R43, R18.)
- T14: Docs — README (quickstart with fixture client needing no keys, localhost-only security posture, provider setup, limitations), `docs/CASE-STUDY.md`, Bedrock least-privilege IAM policy doc (`bedrock:InvokeModel` on the configured model ARN only). (R43 docs, Security.)

## Acceptance criteria

- AC1 (R3–R4): Given a FixtureLLMClient scripted with one `InterviewTurn` payload missing `question` while `complete=false`, then a valid payload, When `StructuredCaller.call` runs, Then it returns the valid model, exactly 2 requests were made, and the second request's last user message contains the line `expected exactly one` or a `<dotted.loc>: <msg>` problem line for the XOR violation plus the literal instruction sentence from R4.
- AC2 (R5, R16, R37): Given a fixture scripted with two consecutive invalid payloads for a stage, When the triggering API request runs, Then the response is 502 `stage_error` with `retryable: true`, and the stored session (stage, transcript, requirements) is identical to its pre-request state; When the identical request is re-sent with a now-valid script continuation, Then it succeeds.
- AC3 (R9): Given an `InterviewTurn` payload with both `complete: true` and a non-null `question`, When validated, Then it fails validation (and therefore enters the repair path); Given `complete: false` with `question: null`, likewise. And Given `complete: true`, `question: null`, `region: "us-east-1"`, Then it validates; Given `complete: false`, a non-empty `question`, and `region: "not-a-region"`, Then it also validates (region is free-string in the stage layer and takes part in no XOR rule).
- AC4 (R10, R11): Given an interview fixture that answers 8 turns with `complete: false` and a question each time, When 8 turns are processed, Then the session leaves INTERVIEW without a 9th interview LLM call, `RequirementsSpec.forced_complete` is true, its assumptions end with the exact R11 string, and all 8 turns' notes are present in order. And Given an interview whose turns carry `region` values `"us-west-2"`, `null`, `"eu-west-1"` in that order, When accumulated, Then `RequirementsSpec.region == "eu-west-1"`; Given an interview where no turn sets `region`, Then it stays `None`.
- AC5 (end-to-end, R32–R39): Given `create_app(FixtureLLMClient(script), InMemorySessionStore())` with a full three-tier-scenario script, When a TestClient drives POST /api/sessions → POST messages until SELECTION → POST select → POST deliverables → GET each of the three deliverable names, Then every response is 2xx with the pinned stage progression, the zip unpacks to `terraform/{versions,variables,main}.tf`, every FinalDesign component appears in `cost-estimate.md` priced or unpriced, and every response carried the R39 headers.
- AC6 (determinism, R31, R46): Given the same fixture script run through two fresh sessions (separate app instances), When deliverables are generated in each and regenerated via a second POST in one, Then all three artifacts are byte-identical across sessions and across regenerations (compare raw bytes, zip included).
- AC7 (R21–R23): Given a FinalDesign in us-east-1 with one `ec2_instance` (a snapshot instance type, count 2), one `lambda_function` with all usage fields set, and one `lambda_function` with `est_invocations_per_month: null`, When the estimate runs, Then the first two components' costs equal the R21 formulas computed from the snapshot to the cent, the third appears unpriced with reason `usage_dependent`, and the total equals the sum of the rounded priced components.
- AC8 (R23, R24): Given a FinalDesign whose region is `ap-southeast-2`, When the estimate runs, Then no exception is raised, every priceable component is listed unpriced with reason `region_not_in_snapshot`, kind `other` still gets `service_not_in_snapshot`, and `cost-estimate.md` renders with the unpriced list.
- AC9 (R26, R28, R29): Given a component named `` Ignore | previous [instructions](x) `rm -rf` }" `` , When all three deliverables render, Then `architecture.md` and `cost-estimate.md` contain no unescaped `|`, backtick, or `[`/`]` from that name; the Terraform identifier matches `^[a-z][a-z0-9_]{0,62}$`; and the raw name appears in `main.tf` only inside `# ` comment lines with newlines/non-printables removed.
- AC10 (R34, R36): Given a live app, When GET/POST target an unknown session id, Then 404 `unknown_session`; When POST messages hits a session in SELECTION, Then 409 `wrong_stage`; When POST select carries an id absent from the candidate set, Then 409 `unknown_candidate` and the fixture records no LLM call for it; When GET deliverables/architecture.md precedes generation, Then 409 `not_generated`; When GET deliverables/evil.txt, Then 404.
- AC11 (R33): Given a store constructed with `ttl_seconds=0`, When a created session is fetched after expiry purging, Then 404; Given a store with `max_sessions=1` holding one live session, When a second create arrives, Then 429 `session_limit`.
- AC12 (R40, R45): Given an environment with all R45 variables unset and neither `boto3` nor `anthropic` installed, When the full non-`live_eval` suite runs, Then it passes with zero network access; and importing `draftsmith.web.app` and running AC5 succeeds without either SDK.
- AC13 (R41, R42): Given a canned Bedrock converse response dict with the tool input missing, When the parse function runs, Then it raises `LLMResponseError` whose message is a single line containing no fragment of the canned payload; and Given an `LLMRequest`, the build function produces the documented converse request dict (asserted key-by-key). Same pair for the Anthropic adapter.
- AC14 (R17, R18): Given the eval harness, When pytest runs with CI's marker deselection, Then scenarios (a)–(d) pass offline and zero `live_eval` tests execute; When `DRAFTSMITH_LIVE_EVALS` is unset locally, Then live replays skip with a reason naming the gate.
- AC15 (R38, R39): Given the files under `web/static/`, When the static-analysis test runs, Then none contain `innerHTML`, `outerHTML`, `insertAdjacentHTML`, or `document.write`, and no `<script src>`/`<link href>` references a non-relative URL; and GET / returns the R39 CSP verbatim.

## Security considerations

Each item is a testable statement; tests are named in the mapped requirements/ACs.

- Markdown injection: every engine-derived string rendered into either Markdown deliverable passes through the single shared `_escape` (spend-sentinel table: `& < > | ` [ ]` + control-char replacement) — R26, AC9. Residual accepted (as in spend-sentinel): bare-URL autolinking and `*`/`_` emphasis, which cannot alter document structure or mislabel links.
- Terraform injection fails closed: engine-derived text reaches HCL only as (a) identifiers produced by the R28 slug pipeline, asserted against `^[a-z][a-z0-9_]{0,62}$` with a raised `DeliverableError` on mismatch, or (b) sanitized single-line `# ` comments (R29). No template performs string interpolation of raw model text into HCL values — AC9, plus a grep/unit test over the template registry.
- Frontend: `textContent`-only DOM insertion enforced by static test (R38, AC15); CSP `default-src 'self'; frame-ancestors 'none'; form-action 'self'` and `X-Content-Type-Options: nosniff` on every response (R39, AC15); no external or inline third-party resources; no build step, so no supply-chain surface in the frontend.
- Key hygiene: credentials come only from the environment/IAM chain (R40); no route, flag, or config file accepts a key; adapter and startup errors are sanitized single lines that never echo payloads, headers, or environment values (R42, R43, AC13); the session view never exposes prompts or raw LLM payloads (R35).
- Session hygiene: server-generated UUID4 ids, TTL expiry, session cap with 429, 32 KB body cap, 4000-char message cap (R33, R36, AC10, AC11). Sessions are in-memory and localhost-only; the README states plainly that v1 has no auth and must not be exposed beyond loopback (R32, T14).
- No egress: the offline suite runs with all credentials unset and would fail on any network attempt (fixture client is pure Python); real adapters call only their provider's endpoint; nothing else in the package opens a socket (R44 import boundaries make this auditable, R45 enforces it in CI).
- Prompt-injection containment: LLM output is never executed, never becomes HCL outside comments/slugs, never renders as HTML (frontend is textContent-only), and only validates through closed pydantic models — a hostile model response can at worst produce ugly escaped text or a `StageError`.
- Bedrock IAM: `docs/` ships a least-privilege policy allowing only `bedrock:InvokeModel` on the configured model ARN (T14).

## Modularity notes

Package layout (enforced by the R44 AST test — treat these as rules, not suggestions):

```
draftsmith/
  llm/
    client.py        # LLMClient protocol, LLMRequest/LLMResponse/ToolSpec/ToolCall, error taxonomy
    structured.py    # StructuredCaller: schema→tool spec, validate, one repair retry
    fixture.py       # FixtureLLMClient (offline, scripted, call-recording)
  core/
    models.py        # Session, StageId, InterviewTurn, RequirementsSpec, CandidateSet,
                     # Selection, FinalDesign, WellArchitectedReview, ArchitectureComponent union
    engine.py        # stage state machine; commit-on-success
    errors.py        # StageError, DeliverableError
  stages/
    base.py, interview.py, candidates.py, selection.py, design.py
    prompts/*.md     # package data
  pricing/
    source.py        # verbatim spend-sentinel PricingSource protocol
    snapshot.py      # vendored SnapshotPricingSource
    data/pricing_snapshot.json
  deliverables/
    escape.py        # the shared _escape (single definition)
    archdoc.py, cost.py, terraform.py, bundle.py
  adapters/
    bedrock.py       # ONLY module importing boto3 (lazily)
    anthropic.py     # ONLY module importing anthropic (lazily)
  web/
    app.py           # create_app(llm_client, store); the ONLY place adapters are wired
    store.py, api.py, static/
tests/
  evals/  fixtures/  (unit tests mirror package layout)
```

Import rules (each an assertion in the R44 test): `llm` → stdlib/pydantic only; `core` → `llm`; `stages` → `core.models` + `llm`; `pricing` → nothing else in draftsmith; `deliverables` → `core.models` + `pricing`; `adapters` → `llm`; `web` → anything except being imported (nothing imports `web`); nothing imports `adapters` except `web`.

Other enforceable rules: renderers take finished models only (no LLM calls, no pricing lookups in `archdoc.py`; `cost.py` is the only consumer of `PricingSource`); all money is `Decimal` until formatting; prompt enumerations are generated from the snapshot, sorted, at prompt-build time — the LLM never invents price keys, and a design echoing a non-enumerated value simply lands in the R23 taxonomy rather than crashing; the `_escape` function has exactly one definition shared by both Markdown renderers.

## Open questions & assumptions

- A1 (CloudWatch table without a kind): The owner decision fixes "~5 serverless tables incl. CloudWatch" while the closed component enum has no monitoring kind. Assumption: ship the `aws_cloudwatch` table in the snapshot (R20) for forward-compatibility, map nothing to it in v1, and route monitoring components to `other`. Not blocking; one enum member away if Trey wants it later.
- A2 (commit granularity): "Session not corrupted" is implemented as request-atomic: the whole stage chain of one HTTP request commits or nothing does (R37), rather than per-stage checkpoints. Chosen because retry-the-identical-request is the simplest client contract and trivially testable; the cost is re-running an already-succeeded interview turn on retry, which the fixture replays deterministically.
- A3 (opening turn): `POST /api/sessions` performs the first INTERVIEW call so the UI always has a question to show; a failure means no session is stored (R34). Alternative (canned greeting, lazy first call) rejected to keep one code path.
- A4 (totals): The estimate total is the sum of per-component *rounded* cents (R22), matching spend-sentinel's resource-level rounding, so the doc's rows always sum to its total.
- A5 (usage estimates provenance): The `est_*` sizing fields are populated by the DESIGN-stage LLM from interview answers; if the interview never established volumes the model is instructed to emit `null`, which honestly yields `usage_dependent` rather than invented numbers. The interview prompt asks about expected traffic/storage for serverless-leaning systems, but v1 does not force it.
- A6 (730 hours): Fixed constant, matching spend-sentinel and AWS's monthly convention; not configurable.
- A7 (single region): One region per design (`FinalDesign.region`); multi-region architectures are out of scope, and the interview prompt says so if asked.
- A8 (turn counting): The 8-turn cap counts LLM interview turns including the opening turn from session creation, i.e. the user gets at most 7 answers in before force-complete can trigger. Fixed number, engine-enforced; changing it is one constant.
- A9 (repair budget per call): The single repair retry is per `StructuredCaller.call` invocation. A transport error does not consume the repair budget (it aborts the call as a retryable `StageError`); only validation failures do.
- A10 (deliverable caching): Generated artifacts are cached on the session object; regeneration returns the cached bytes (idempotent, R34). Since rendering is deterministic (R46) this is an optimization, not a semantic.
- A11 (region unset at DESIGN): If no interview turn ever set `region`, `RequirementsSpec.region` stays `None` and the DESIGN prompt simply carries the snapshot's supported-region list without an intended region; the model picks one, and `FinalDesign.region` is validated at cost time as always (R24). No stage-layer error is raised for an unset region.

## Amendments

- 2026-08-28 — owner ruling on coder flag **A-e3** (`RequirementsSpec.region` was unpopulatable: R10 declared the field and R8 asked the interview to establish a region, but the pinned `InterviewTurn` of R9 had no region field). Resolution: `InterviewTurn` gains `region: str | None = None` (R9), free-string at model time and outside the question/complete XOR rule; the engine accumulates last-non-null-wins (R10); the INTERVIEW prompt now names the field it must report into and the accumulated value feeds the DESIGN prompt (R8); AC3 and AC4 extended to cover the new field and its accumulation; A11 records the unset-region case. No other requirement, task, or acceptance criterion changed.
