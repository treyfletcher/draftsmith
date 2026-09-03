# Test report — feature/ds-i3, increment 3 (deliverables: architecture doc, cost renderer, Terraform skeleton, deterministic bundle; R25–R31)

Tester: tester-agent
Date: 2026-09-03
Scope: R25, R26, R27, R28, R29, R30, R31, R46's "no wall-clock timestamps"
clause, AC6 (byte-identical artifacts) and AC9's third clause ("all three
deliverables render") wired into the four golden scenarios. The coder's
assumptions A-h1..A-h9 in `docs/prs/feature-ds-i3.md` were each tested as
built; A-h2 and A-h3 are called out below. R32+ (web app, adapters, CLI) do not
exist yet and were not tested. All earlier suites pass unchanged.

## Result summary

- **1,599 passed, 0 failed, 2 skipped, 4 xfailed** (full suite, this worktree).
  483 of those tests are new in this increment:
  `tests/test_r25_archdoc.py` (41), `tests/test_r26_escaping.py` (287),
  `tests/test_r27_r30_terraform.py` (128), `tests/test_r31_bundle.py` (27)
  and 28 new AC9 tests inside `tests/evals/test_scenarios.py`
  (7 checks × 4 scenarios). Shared builders live in
  `tests/deliverables_helpers.py`.
- **4 xfails, all strict, all bug markers**: BUG-6 (3 params) and BUG-7 (1).
  The increment-1 BUG-1/2/3 markers were resolved in earlier increments and no
  longer appear; BUG-4/BUG-5 were fixed by the coder before this branch.
- Skips (2, both pre-existing and environmental): the R18 live-eval gate, and
  the offline wheel build when hatchling is absent.
- `ruff check .` clean. `python3 -m mypy` clean (26 source files).
- Suite remains fully offline and credential-free. The renderer modules import
  no clock, no RNG and no LLM client (asserted over the AST, not over prose).
- **Two new bugs, both in `deliverables/terraform.py`.** BUG-6 is the
  significant one: any design with a single EC2 instance, EBS volume or NAT
  gateway renders HCL that `terraform validate` rejects. BUG-7 is a
  defence-in-depth weakness in the R28 fail-closed guard.

## Local Terraform status (assignment question)

**`terraform` itself could not be installed here.** `releases.hashicorp.com`
returns 403 through the agent proxy and there is no distro package. Two
substitutes were used instead, and **CI remains authoritative** for R30:

- **OpenTofu v1.8.5** (reachable on GitHub releases) provided a real
  `tofu fmt -check`. It **passes** on all four eval-fixture skeletons and on
  four adversarial skeletons (hostile component names, an `other`-only design,
  a hostile region, unicode names). `tofu validate` could **not** run:
  `registry.opentofu.org` is blocked, so no AWS provider can be installed.
  `TestFmtInvariantsR30::test_r30_terraform_fmt_check_passes` runs the real
  formatter when `terraform` or `tofu` is on `PATH` and skips otherwise, so it
  is a bonus locally and a no-op in an environment without a binary.
- **python-hcl2** is installed locally as a **dev-only** package and is
  deliberately **not** added to `pyproject.toml`, per the assignment. Every
  test that parses HCL sits behind `pytest.importorskip("hcl2")`, so the suite
  degrades to skips rather than errors where it is absent. It is what lets the
  R29 containment tests assert on the *parse* rather than on string matching.

BUG-6 was nevertheless demonstrated with a real Terraform-language engine: a
provider-free config reproducing the rendered shape makes OpenTofu emit
`Error: Reference to "count" in non-counted context` — see below.

## Coverage table

| Requirement | Tests | Result |
| --- | --- | --- |
| R25 fixed section order: exactly the six H2s in order, single H1 from `FinalDesign.title`, document ends with the footer, missing design raises `MissingDesignError` rather than half-rendering | `test_r25_archdoc.py::TestSectionOrder` (5) | PASS |
| R25 Overview and Requirements: overview text rendered; notes as bullets in order incl. duplicates; empty notes render a phrase, not an empty list | `TestOverviewAndRequirements` (3) | PASS |
| R25 Assumptions: bullets in order; **"None recorded" exactly** when empty (and no stray bullets); the R11 forced-complete string appears **verbatim** and survives escaping unchanged | `TestAssumptions` (4) | PASS |
| R25 Considered options: every candidate with summary and tradeoffs; **only** the selected one marked; rationale quoted with `>`, under the selected option only; multi-line rationale collapsed into one blockquote line; no candidates / no selection each render honestly | `TestConsideredOptions` (7) | PASS |
| R25 Components table: header and separator pinned; one row per component in component order for all ten kinds; `sizing_summary` non-empty for every kind (10 params); unestablished usage reported as "not established" | `TestComponentsTable` (13) | PASS |
| R25 Well-Architected review: five pillar H3s in the R15 order; headings match the model field order; each pillar shows notes and risks; a pillar with no risks says so | `TestWellArchitectedSection` (4) | PASS |
| R25 footer names the draftsmith version, snapshot version/date and region, in the pinned form; uses the metadata it is handed | `TestFooter` (2) | PASS |
| R46 no wall-clock timestamps: a date/time regex sweep over the rendered doc finds **only** the snapshot's own date; the four deliverable modules import no clock; repeated renders byte-identical | `TestNoWallClock` (3) | PASS |
| R26 the escaper itself: the seven-character table `& < > \| \` [ ]`, non-printables → spaces, idempotence boundaries, empty/long input, no double-escaping of already-escaped entities | `test_r26_escaping.py::TestEscapeFunction` (24) | PASS |
| R26 **adversarial sweep over every engine-derived slot of `architecture.md`** — 16 payload families (pipes, links, images, raw HTML, backticks, fenced blocks, heading spoofing, pre-escaped entities, control chars, NUL, BEL, ESC, RTL override, zero-width, unicode separators, a 10,000-char string, AC9's crafted name) × 11 slots | `TestArchitectureDocSlots` (176) | PASS |
| R26 the same sweep over every engine-derived slot of `cost-estimate.md` | `TestCostDocSlots` (65) | PASS |
| R26 structural invariants under attack: every table row has exactly the declared column count; no raw `<`, `` ` ``, `[` or `]` survives anywhere; the raw payload never appears more often than in a benign baseline render; the escaped form is present; only expected headings exist | asserted inside both sweeps via `assert_no_raw_markup` | PASS |
| R26 **exactly one escape implementation** exists in the package (a grep for a second `def escape`/escape table) | `test_r26_exactly_one_escape_implementation` | PASS |
| R26 cost doc structure: components table (name, kind, monthly USD, right-aligned), the total line, the unpriced list **with reasons** when non-empty and **omitted entirely** when empty, the snapshot/region footer, "no components could be priced" fallback | `TestCostDocStructure` (9) | PASS |
| R26 "Not included": exactly the six spec-named items, in order, unconditional (present with an empty design, an all-`other` design and a fully priced design), each as its own bullet, verbatim from `NOT_INCLUDED` | `TestNotIncludedSection` (11) | PASS |
| AC9 crafted component name renders inert in both documents | `TestAc9Markdown` (2) | PASS |
| R27 registry covers the closed `ComponentKind` enum **exactly** (10 entries, all callable); all ten kinds render; output is a pure function of the design; no RNG/clock/LLM import in the module (AST) | `test_r27_r30_terraform.py::TestRegistryR27` (7) | PASS |
| R27 kind `other`: a marked stub comment block and **no** `resource` block — asserted by *parsing* the HCL and counting resources, alone and alongside real kinds | `TestRegistryR27` (2 of the above) | PASS |
| R28 slug matrix, table-driven: lowercase, non-alnum → `_`, collapse runs, strip leading/trailing, empty → `c_<index>`, non-alpha-leading → `c_<result>`, 63-char truncation, non-ASCII, plus a property test that **every** slug matches the pattern | `TestSlugR28` (30) | PASS |
| R28 dedup: `_2`/`_3`/`_4` in component order; distinct names untouched; empty names use their index and do not collide; **A-h3** (a 63-char collision trims the base so base+suffix still fits) | `TestDedupR28` (7) | PASS |
| R28 fail-closed guard: valid identifiers accepted; 10 invalid shapes raise `DeliverableError`; the message never echoes the offending text and is single-line; a monkeypatched template that smuggles a bad identifier raises instead of emitting | `TestAssertIdentifierR28` (17, incl. 1 xfail) | PASS + **XFAIL — BUG-7** |
| R29 comment sanitization: newlines (incl. `\r`, `\v`, `\f`, `\x85`, U+2028/9) → spaces, non-printables stripped, 200-char truncation, always a single `# `-prefixed line; printable unicode survives; 10 breakout payloads stay inside one comment | `TestCommentR29` (22) | PASS |
| R29 **containment property**: with breakout payloads in name/summary/description, the HCL **parses** to only the declared resources; every rendered label matches R28's pattern; no attribute **value** contains any engine-derived fragment; no breakout syntax appears outside comments; empty summary emits no blank comment | `TestContainmentR29` (7) | PASS |
| R30 `versions.tf`: pinned `required_version` and pinned `aws` provider constraint; parses; deterministic | `TestVersionsTfR30` (4) | PASS |
| R30 `variables.tf`: `region` defaults to the design's region for valid region tokens; the placeholder variables each kind's template needs are declared; no duplicates; **every `var.X` referenced by `main.tf` is declared and no variable is unused**; **A-h2** hostile-region behaviour over 7 payloads | `TestVariablesTfR30` (17) | PASS (A-h2 flagged as S18) |
| R30 `main.tf`: resources in component order; all three files parse; a design with all ten kinds round-trips | `TestMainTfR30` (4) | PASS |
| R30 fmt invariants without a binary: no tabs, no trailing whitespace, two-space indentation, exactly one trailing newline, `=` aligned within each same-depth run | `TestFmtInvariantsR30` (5) | PASS |
| R30 the **real formatter** (`terraform fmt -check`, OpenTofu locally) on four fixture skeletons + four adversarial ones | `test_r30_terraform_fmt_check_passes` | PASS locally (skips with no binary) |
| R30 `count`/`count.index` consistency for `ec2_instance`, `ebs_volume`, `nat_gateway` | `TestCountMetaArgument` (7, 3 xfail) | **XFAIL — BUG-6** |
| R31 bundle shape: all three artifacts; the three pinned download names; mapping values; frozen model; missing design raises; both documents carry the same snapshot stamp | `test_r31_bundle.py::TestBundleShapeR31` (6) | PASS |
| R31 zip metadata **inspected via `ZipInfo`**: fixed entry order (independent of the design), DOS-epoch timestamp `(1980,1,1,0,0,0)` on every entry, **no extra fields**, no archive or entry comments, fixed `external_attr` and `create_system=3`, fixed compression, valid archive extracting to the expected `terraform/` tree, entry contents equal the skeleton, no path traversal | `TestZipMetadataR31` (11) | PASS |
| R31/AC6 repeated calls byte-identical across 4 design shapes (single, all ten kinds, hostile name, `other`-only); 10 consecutive digests identical; two equal sessions produce equal bytes; reordering components changes bytes and reordering back restores them exactly | `TestRepeatedCallDeterminismAC6` (7) | PASS |
| R31/AC6 **cross-process**: three fresh interpreters under `PYTHONHASHSEED` 0/1/12345 agree on all three sha256 digests and match this process; a guard test asserts hash randomization really was varied (so the pass is not vacuous) | `TestCrossProcessDeterminismAC6` (3) | PASS |
| **AC9 on the four golden scenarios**: all three deliverables render and the zip is valid with the pinned entry order; **every** component appears in the cost doc as priced or unpriced with its escaped name and kind in a row; unpriced entries carry a reason (and the section is absent when there are none); **every** component has a Terraform resource **or** an `other` stub; no stray resource blocks; component names appear in the architecture table; per-scenario determinism | `tests/evals/test_scenarios.py::TestDeliverablesRenderAC9` (7 × 4 = 28) | PASS |

Both AC9 branches are genuinely exercised by the fixtures: `serverless_api`
contains an `other` component (stub path) and an unpriced entry,
`vague_user_forced_complete` is entirely unpriced (`usage_dependent`), and the
two three-tier scenarios are fully priced with the unpriced section absent.

## Bugs found

### BUG-6 — a single-instance EC2/EBS/NAT renders `count.index` without a `count` argument, so `terraform validate` fails

**Where:** `draftsmith/deliverables/terraform.py`, `_ec2_instance`,
`_ebs_volume`, `_nat_gateway`.
**Severity:** high for R30 in practice — the skeleton is the deliverable, and
this makes it invalid Terraform for a very ordinary design.

The templates emit the `count` meta-argument only when `count > 1`, but they
emit `element(var.…, count.index)` references unconditionally:

```python
def _ec2_instance(component, identifier):
    pairs = [("ami", "var.ami_id"),
             ("instance_type", quoted(component.instance_type)),
             ("subnet_id", "element(var.subnet_ids, count.index)")]
    if component.count > 1:
        pairs.insert(0, ("count", str(component.count)))
    return _resource("aws_instance", identifier, pairs)
```

With `count == 1` (the model default) the rendered block is:

```hcl
resource "aws_nat_gateway" "n" {
  allocation_id = element(var.nat_eip_allocation_ids, count.index)
  subnet_id     = element(var.public_subnet_ids, count.index)
}
```

Terraform rejects this at validate time:

```
Error: Reference to "count" in non-counted context
The "count" object can only be used in "module", "resource", and "data"
blocks, and only when the "count" argument is set.
```

Reproduced locally with OpenTofu 1.8.5 on a provider-free config of the same
shape (no registry access needed for this class of error). Fixing it is a
one-line choice for the coder — emit `count` unconditionally, or drop the
`element(..., count.index)` wrapper when `count == 1`. It is **not** a fmt
issue: `fmt -check` passes on the broken output.

Marked by `TestCountMetaArgument::test_r30_count_of_one_does_not_reference_count_index`
(strict xfail, 3 params).

**Why CI would not catch it.** R30 scopes the non-blocking validate job to "the
fixture-rendered skeletons", and none of the four committed eval scenarios
contains a count-1 EC2, EBS or NAT — every one of them uses `count: 2`. I
verified this and pinned it in
`test_r30_eval_fixtures_do_not_exercise_the_count_one_path`, so the day someone
adds a single-instance fixture, that test tells them why it started failing.
This fixture gap is raised for the pm-planner as **S19**.

### BUG-7 — `assert_identifier` accepts an identifier ending in a newline

**Where:** `draftsmith/deliverables/terraform.py`, `assert_identifier`.
**Severity:** low today (unreachable through `slug()`), but it defeats exactly
the thing the guard exists for.

```python
if not IDENTIFIER_PATTERN.match(identifier):   # ^[a-z][a-z0-9_]{0,62}$
```

Python's `$` also matches immediately **before** a trailing newline, so
`assert_identifier("a\n")` passes silently even though R28's pattern does not
admit that string. The function's own docstring says it exists "so no future
template change can smuggle engine-derived text into HCL" — a trailing newline
is precisely the smuggling shape it is meant to stop. `re.fullmatch` (or a `\Z`
anchor) fixes it. `slug()` maps every non-`[a-z0-9]` character to `_`, so no
current path reaches it; this is a defence-in-depth regression risk, not a live
vulnerability.

Marked by
`TestAssertIdentifierR28::test_r28_trailing_newline_identifier_fails_closed`
(strict xfail). Note that `IDENTIFIER_PATTERN` is also used as a *predicate* in
several places; if the reviewer changes the guard, the same anchoring question
applies to those call sites.

## Spec ambiguities / notes for the pm-planner (continuing S1–S17)

**S18 — A-h2: R30's region default versus R29's containment rule, when the
region is hostile.** R30 says `variables.tf` carries "`region` with the
design's region as default". R29 says engine-derived text may appear only in
comments. `FinalDesign.region` is engine-derived and only loosely constrained,
so the two clauses collide for a region like `us-east-1"\n}\nresource ...`. The
coder resolved it (A-h2) by emitting the default **only** when the region
matches `^[a-z0-9-]{1,32}$`, and otherwise emitting two comment lines telling
the operator to pass `-var region=`. I tested what is built and it is
watertight — over seven hostile regions (quote-brace breakout, uppercase,
spaces, empty, over-long, emoji, `${var.evil}`) no default is emitted, the
payload never appears in the file, the file still parses, and no extra
`resource` block materialises. **But the security-safe branch is also the
silently-degraded branch**: `terraform plan` then fails on a missing variable
instead of succeeding with a wrong region, which is the right failure mode but
is *not* what R30's text promises. Two things worth a ruling: (a) is
"skeleton needs one more flag" acceptable output for a design whose region the
LLM returned in an odd form, or should the engine reject such a region much
earlier (at `FinalDesign` validation, R14) so the deliverable layer never sees
one? (b) The R24 cost path already treats an unknown region as *honest but
unpriced* rather than an error — aligning the two layers on one policy would be
better than two independent local answers.

**S19 — R30 scopes `terraform validate` to "the fixture-rendered skeletons",
which makes the fixture set load-bearing, and it currently has a hole.** All
four eval scenarios use `count: 2`, so the count-1 code path (BUG-6) is
invisible to the only validate the project runs. Recommend the spec (or T10's
acceptance) require the fixture set to cover, at minimum, one component of each
kind and both the `count == 1` and `count > 1` branches — otherwise "validate
passes" means "validate passes on the four designs we happened to write".

**S20 — R28 pins the identifier regex as a string but not the match
discipline.** `^…$` and `fullmatch` differ on trailing newlines in Python
(BUG-7). Since R28 is explicitly a "pinned, fail closed" requirement, it should
say the identifier must match the pattern **in full**, so the guard's
correctness does not rest on a reader knowing Python's `$` semantics.

**S21 — R26's "Not included" items are given in prose with abbreviations, not
as canonical strings.** The spec says "(S3 requests & data transfer, NAT data
processing, LCUs, CloudWatch usage, all free tiers, provisioned-capacity
DynamoDB)"; the implementation renders "S3 requests and data transfer", "NAT
gateway data processing", "Load balancer capacity units (LCUs)", "CloudWatch
usage", "All free tiers", "Provisioned-capacity DynamoDB". Both are reasonable
readings. My tests assert the six items semantically (one bullet each, in
order, unconditional) rather than byte-for-byte, so a wording change will not
break them — but if this text is customer-facing, pin the exact strings in the
spec and I will assert them verbatim.

**S22 — R31 pins "fixed compression settings" and "no extra fields" but not
`external_attr` or `create_system`.** Both vary by platform in `zipfile` and
both land in the archive bytes, so AC6's cross-platform byte identity depends
on them. The coder fixed them (`0o644 << 16`, `create_system = 3`) and I pinned
that in tests; the spec should name them so a future refactor cannot quietly
drop them and still claim R31.

**S23 — R25 does not say what `architecture.md` should do when the session has
no candidate set or no selection.** The stage machine normally guarantees both
by `COMPLETE`, but `render_architecture_md` is a public function over a
`Session`, and the coder chose to render "None recorded" for both. That is a
sensible defensive default; it is worth confirming it is intended, rather than
`MissingDesignError`-style fail-closed treatment, since the doc then presents a
design that no recorded option was selected for.

## Notes on things I deliberately did not assert

- **Golden files.** I pinned structure, ordering and the specific strings the
  spec names, not whole-document equality. A golden `architecture.md` would
  fail on every prose tweak while catching nothing the structural assertions
  miss, and it would make the escaping sweep unreadable.
- **`terraform validate`.** Not runnable here (no provider registry access).
  The CI job remains the authority; BUG-6 is the reason to watch it.
- **Zip digests.** Determinism is asserted by comparing bytes across calls and
  processes, and by inspecting `ZipInfo`, never by a hardcoded sha256 — a
  golden digest would pin the compressor's version as well as our behaviour.

## How to run

```
python3 -m pytest -q                       # full suite, offline
python3 -m pytest tests/test_r25_archdoc.py tests/test_r26_escaping.py \
                  tests/test_r27_r30_terraform.py tests/test_r31_bundle.py -q
python3 -m pytest tests/evals/test_scenarios.py -k AC9 -q
python3 -m pytest -q -rxs                  # see the BUG-6/BUG-7 xfail reasons
```

The HCL-parsing tests need `python-hcl2` (`pip install python-hcl2`, dev-only,
intentionally absent from `pyproject.toml`); they skip cleanly without it. The
real-formatter test activates when `terraform` or `tofu` is on `PATH`.
