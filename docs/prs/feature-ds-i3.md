# PR: draftsmith increment 3 — deliverables (R25–R31)

Branch: `feature/ds-i3` → `main` (built on `feature/ds-i2` with the reviewer's
BUG-4/5 fixes and the owner's DynamoDB rate update)
Spec: `docs/specs/draftsmith-v1.md` (APPROVED, with the 2026-08-28 amendment)

## Summary

Finishes the deliverables layer: the shared Markdown escaper, the architecture
document, the cost-estimate document (R26's renderer half, left over from T8),
the Terraform skeleton registry with its slugging and comment sanitization, the
deterministic zip bundle, and the now-live non-blocking `terraform
fmt -check` + `validate` CI job. No web layer, no adapters, no LLM calls
anywhere in this layer.

## Requirements coverage

| Req | Where | Notes |
| --- | --- | --- |
| R25 | `deliverables/archdoc.py::render_architecture_md` | Fixed section order: H1 title, Overview, Requirements, Assumptions (`"None recorded"` when empty), Considered options (title, summary, tradeoffs; selected option marked `(selected)` with the `Selection.rationale` blockquoted), Components table (name, kind, sizing), Well-Architected review as five H3s in the R15 order with notes + risks, footer naming draftsmith version, snapshot version/date and region. Renders from session models only; no clock (`__version__` comes from the package), so bytes depend on state alone (R46). |
| R26 | `deliverables/escape.py::escape` (the single definition, imported by both renderers); `cost.py::render_cost_md` | Table equivalent to spend-sentinel's: `& < > \| ` [ ]` → entities, non-printables → spaces. `cost-estimate.md` carries the components table (name, kind, monthly USD), the bolded total, the unpriced table with a human reason per R23 member when non-empty, the fixed **Not included** section (exactly the six items R26 names), and the snapshot version/date/region footer. |
| R27 | `terraform.py::TEMPLATES` | `dict[ComponentKind, TemplateFn]` covering all ten kinds; each template is a deterministic pure-Python function of the component model. `other` emits a marked `# STUB:` comment block and no `resource` block. |
| R28 | `terraform.py::slug`, `identifiers`, `assert_identifier` | The pinned pipeline verbatim, `_2`/`_3` dedup in component order, and the `^[a-z][a-z0-9_]{0,62}$` assertion raising `DeliverableError` (message never echoes the offending text). |
| R29 | `terraform.py::comment`, `render_main_tf` | Engine-derived free text appears only as single-line `# ` comments: newlines → spaces, other non-printables stripped, truncated to 200 chars. Attribute values are closed-enum/typed model fields, `var.*` references, or constants. |
| R30 | `terraform.py::render_versions_tf`, `render_variables_tf`, `render_main_tf`, `render_skeleton`; `.github/workflows/ci.yml` | `versions.tf` pins `required_version >= 1.5.0` and `hashicorp/aws ~> 5.0`; `variables.tf` has `region` defaulting to the design's region plus only the placeholders the present kinds reference (ami id, subnet ids, AZs, DB subnet group/username, NAT EIP allocations, public subnets, Lambda package/handler/runtime/role); `main.tf` renders resources in component order. Output is pre-formatted as `terraform fmt` writes it (2-space indent, `=` aligned per run of assignments). The CI job is live and non-blocking (`continue-on-error`). |
| R31 | `deliverables/bundle.py::build_bundle`, `build_terraform_zip` | Fixed entry order (versions, variables, main), DOS timestamp `1980-01-01 00:00:00`, fixed external attrs/`create_system`/deflate level, zero extra fields. Verified byte-identical across two calls, three processes and three `PYTHONHASHSEED` values. |

## Assumptions (flagged)

- **A-h1 (`DeliverableError`'s home)**: defined in `core/errors.py`, exactly
  where the Modularity layout puts it. Unlike the `StageError` case there is
  no cycle — `deliverables` may import `core` (the enforced R44 table allows
  `core`), and `core` never imports `deliverables`. R44's *prose* says
  "deliverables → core.models + pricing", narrower than the enforced table;
  I took the reading that satisfies the layout diagram, the enforced test and
  the no-cycle rule at once. Worth one word in the spec.
- **A-h2 (hostile region in `variables.tf`)** — security-relevant: R30 wants
  the design's region as the `region` default, but `FinalDesign.region` is a
  *free string* at model time (R15), so putting it in an HCL value would be
  engine-derived text in an attribute value, which R29 forbids. Resolution:
  the default is emitted only when the region matches `^[a-z0-9-]{1,32}$`;
  otherwise no default is emitted and two `#` comment lines tell the operator
  to pass `-var region=…`. Normal designs are unaffected; a crafted region
  cannot inject HCL and the bundle still renders (no crash).
- **A-h3 (dedup vs. the 63-char cap)**: R28 lists "truncate to 63" *then*
  "deduplicate by appending `_2`", which for a 63-char collision would produce
  a 65-char identifier and trip the very assertion the spec calls "unreachable
  by construction". Dedup therefore trims the base so base+suffix ≤ 63,
  keeping the invariant true by construction; the assertion is still enforced.
- **A-h4 (no bucket name for `aws_s3_bucket`)**: S3 bucket names are globally
  unique and the only place a component name would have to reach an HCL value,
  so neither `bucket` nor `bucket_prefix` is emitted and Terraform generates
  one. The RDS `identifier` uses the slug with `_`→`-` (RDS forbids
  underscores); Lambda/DynamoDB/SQS names are the slug, which their charsets
  allow; `aws_lb` emits no `name` at all.
- **A-h5 (`escape` naming)**: R26 calls it `_escape`, but it is shared across
  modules, so it is public `escape` in `deliverables/escape.py` — still
  exactly one definition, which is what the Modularity note requires.
- **A-h6 (`render_architecture_md` signature)**: takes
  `(session, snapshot_version, snapshot_date)` — plain strings rather than a
  pricing object — so the architecture renderer has no pricing dependency at
  all. `build_bundle` supplies them from the estimate.
- **A-h7 (`MissingDesignError`)**: rendering a session with no `FinalDesign`
  raises this new local error rather than returning a half-document. The web
  layer should map it to the R36 409 `wrong_stage` path (increment 4).
- **A-h8 (newlines inside the rationale)**: `escape` turns them into spaces
  (spend-sentinel behavior), so the blockquote is a single `> ` line. The
  per-line quoting loop remains as defense in depth.
- **A-h9 (terraform not runnable locally)**: `releases.hashicorp.com` is
  blocked by the sandbox proxy (403 on CONNECT), so `fmt -check`/`validate`
  could not run here. Instead every rendered file was parsed with
  `python-hcl2` (a dev-only local install, **not** added to `pyproject.toml`)
  and checked against the fmt invariants. The CI job is the authoritative
  check.

## What the tester needs

- `deliverables.escape.escape(text)` and `ESCAPES` (the table).
- `deliverables.archdoc.render_architecture_md(session, snapshot_version,
  snapshot_date)`, plus `PILLAR_HEADINGS`, `NO_ASSUMPTIONS`,
  `sizing_summary(component)`, `MissingDesignError`.
- `deliverables.cost.render_cost_md(estimate_result)`, plus `NOT_INCLUDED`
  (the six pinned items) and `REASON_TEXT`.
- `deliverables.terraform`: `slug(name, index)`, `identifiers(components)`,
  `assert_identifier(id)`, `comment(text)`, `TEMPLATES`, `render_versions_tf()`,
  `render_variables_tf(design)`, `render_main_tf(design)`,
  `render_skeleton(design)`, and the constants `IDENTIFIER_PATTERN`,
  `MAX_IDENTIFIER_LENGTH`, `MAX_COMMENT_CHARS`, `REGION_TOKEN`,
  `VERSIONS_TF`/`VARIABLES_TF`/`MAIN_TF`.
- `deliverables.bundle`: `build_bundle(session, source) -> Bundle`
  (`.architecture_md`, `.cost_estimate_md`, `.terraform_zip`, `.as_mapping()`),
  `build_terraform_zip(files)`, `DELIVERABLE_NAMES`, `ZIP_ENTRY_ORDER`,
  `FIXED_ZIP_TIMESTAMP`.
- `tests.evals.render_skeletons.render_all(output_dir)` for skeleton-on-disk
  checks.
- AC6 and AC9 are fully assertable now; R17's "all three deliverables render
  without error" clause can be added to the eval assertions via
  `build_bundle(run.session, source)`.

## How to run

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check .            # clean
.venv/bin/python -m mypy          # clean (strict, 26 files)
.venv/bin/python -m pytest        # 1092 passed, 2 skipped
```

Verified by hand: all three artifacts rendered for all four eval scenarios;
every skeleton file parses as HCL2 with 2-space indents, no tabs and no
trailing whitespace; a hostile component set (markdown/HTML/link injection,
embedded `resource "aws_iam_role"` blocks, newlines, NUL/BEL, unicode, 100
chars, names slugging to empty, and a colliding pair) rendered through both
renderers and the Terraform path — no raw HTML or links survive, every emitted
table row has exactly four pipes, injected `resource` text appears only inside
`#` comments and HCL2 parses exactly the ten real resources; identifiers all
match `^[a-z][a-z0-9_]{0,62}$` including `c_3`/`c_4` for empty slugs,
`c_123_numeric_start`, a 63-char truncation and `collide_name` /
`collide_name_2`; a 63-char collision still dedups inside the cap;
`assert_identifier` fails closed; a hostile region emits no default and cannot
inject; and the bundle is byte-identical across two calls, three processes and
`PYTHONHASHSEED` 0/1/12345, with every zip entry carrying the 1980 timestamp
and no extra fields.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01B5czSz3uY2q2uiiJiCC3iT
