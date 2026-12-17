"""R27-R30: the Terraform skeleton — registry, slugging, comment sanitization,
the three files, and the fmt/validate invariants.

HCL parsing uses ``python-hcl2``, a declared ``dev`` dependency, so it is
imported outright: a missing parser is a loud collection error, never a silent
skip that drops this whole module from the run (S24). ``terraform``/``tofu`` on
PATH enables the real ``fmt -check``; CI is authoritative for validate.

BUG-6 and BUG-7 were fixed in review; their tests now pin the fixed behaviour.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import ClassVar

import hcl2
import pytest

from draftsmith.core.errors import DeliverableError
from draftsmith.core.models import ComponentKind
from draftsmith.deliverables.terraform import (
    AWS_PROVIDER_VERSION,
    IDENTIFIER_PATTERN,
    MAIN_TF,
    MAX_COMMENT_CHARS,
    MAX_IDENTIFIER_LENGTH,
    REGION_TOKEN,
    TEMPLATES,
    TERRAFORM_REQUIRED_VERSION,
    VARIABLES_TF,
    VERSIONS_TF,
    assert_identifier,
    comment,
    identifiers,
    render_main_tf,
    render_skeleton,
    render_variables_tf,
    render_versions_tf,
    slug,
)

from .deliverables_helpers import AC9_NAME, all_kind_components, component, design

TERRAFORM_BIN = shutil.which("terraform") or shutil.which("tofu")


def resource_blocks(main_tf: str) -> list[tuple[str, str]]:
    """(type, name) of every resource block, via the HCL parser."""
    parsed = hcl2.loads(main_tf)
    blocks: list[tuple[str, str]] = []
    for entry in parsed.get("resource", []):
        for rtype, bodies in entry.items():
            for rname in bodies:
                blocks.append((rtype.strip('"'), rname.strip('"')))
    return blocks


class TestRegistryR27:
    def test_r27_registry_covers_the_closed_enum_exactly(self) -> None:
        assert set(TEMPLATES) == set(ComponentKind)
        assert len(TEMPLATES) == 10

    def test_r27_every_template_is_callable(self) -> None:
        assert all(callable(fn) for fn in TEMPLATES.values())

    def test_r27_all_ten_kinds_render(self) -> None:
        main_tf = render_main_tf(design(all_kind_components()))
        blocks = resource_blocks(main_tf)
        assert [rtype for rtype, _ in blocks] == [
            "aws_instance",
            "aws_ebs_volume",
            "aws_db_instance",
            "aws_nat_gateway",
            "aws_lb",
            "aws_lambda_function",
            "aws_dynamodb_table",
            "aws_s3_bucket",
            "aws_sqs_queue",
        ]

    def test_r27_other_emits_a_marked_stub_and_no_resource(self) -> None:
        main_tf = render_main_tf(design([component("other", name="monitoring")]))
        assert resource_blocks(main_tf) == []
        assert "# STUB: no Terraform template for component monitoring (kind: other)." in main_tf
        assert "# Add the appropriate resource block by hand." in main_tf
        assert all(line.startswith("#") or not line for line in main_tf.splitlines())

    def test_r27_other_alongside_real_kinds_does_not_add_a_resource(self) -> None:
        main_tf = render_main_tf(
            design([component("ec2_instance"), component("other"), component("s3_bucket")])
        )
        assert [rtype for rtype, _ in resource_blocks(main_tf)] == [
            "aws_instance",
            "aws_s3_bucket",
        ]

    def test_r27_output_is_a_pure_function_of_the_design(self) -> None:
        model = design(all_kind_components())
        assert render_main_tf(model) == render_main_tf(model)
        assert render_skeleton(model) == render_skeleton(model)

    def test_r27_no_llm_or_randomness_in_the_module(self) -> None:
        """R27: templates are pure Python, so the module imports no source of
        non-determinism and no LLM client (checked over imports, not prose)."""
        import ast

        source = Path("draftsmith/deliverables/terraform.py").read_text(encoding="utf-8")
        imported: set[str] = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        roots = {name.split(".")[0] for name in imported}
        assert not roots & {"random", "uuid", "time", "datetime", "secrets", "os"}
        assert not any(name.startswith("draftsmith.llm") for name in imported)
        # No call reaches an LLM client either.
        assert "complete(" not in source


class TestSlugR28:
    @pytest.mark.parametrize(
        ("name", "index", "expected"),
        [
            ("web", 0, "web"),
            ("Web Server", 0, "web_server"),
            ("WEB", 0, "web"),                       # lowercase
            ("web-server", 0, "web_server"),         # non-alnum -> _
            ("web..server", 0, "web_server"),        # collapse
            ("a--b__c", 0, "a_b_c"),                 # collapse runs
            ("_lead_", 0, "lead"),                   # strip
            ("___", 3, "c_3"),                       # empty -> c_<index>
            ("", 7, "c_7"),                          # empty -> c_<index>
            ("   ", 2, "c_2"),
            ("!!!", 5, "c_5"),
            ("123numeric", 0, "c_123numeric"),       # non-alpha leading
            ("9", 0, "c_9"),
            ("_9lives", 0, "c_9lives"),
            ("Café Ünicode", 0, "caf_nicode"),       # non-ASCII -> _
            ("日本", 4, "c_4"),
            ("x" * 80, 0, "x" * 63),                 # truncate to 63
            ("a" * 62 + " b", 0, ("a" * 62 + "_")[:63]),
        ],
    )
    def test_r28_slug_matrix(self, name: str, index: int, expected: str) -> None:
        assert slug(name, index) == expected

    @pytest.mark.parametrize(
        "name",
        ["web", "Web Server", "___", "123", "Café", "x" * 200, AC9_NAME, "\n\t", "🚀", "-"],
    )
    def test_r28_every_slug_matches_the_pattern(self, name: str) -> None:
        assert IDENTIFIER_PATTERN.match(slug(name, 0))

    def test_r28_pattern_and_length_constants(self) -> None:
        assert IDENTIFIER_PATTERN.pattern == r"^[a-z][a-z0-9_]{0,62}$"
        assert MAX_IDENTIFIER_LENGTH == 63

    def test_r28_slug_never_exceeds_63_chars(self) -> None:
        for name in ("x" * 500, "9" * 500, "!" * 500):
            assert len(slug(name, 0)) <= MAX_IDENTIFIER_LENGTH


class TestDedupR28:
    def test_r28_collisions_take_numeric_suffixes_in_component_order(self) -> None:
        components = design(
            [component("nat_gateway", name="Collide Name") for _ in range(4)]
        ).components
        assert identifiers(components) == [
            "collide_name",
            "collide_name_2",
            "collide_name_3",
            "collide_name_4",
        ]

    def test_r28_distinct_names_are_untouched(self) -> None:
        components = design(
            [
                component("nat_gateway", name="alpha"),
                component("nat_gateway", name="beta"),
            ]
        ).components
        assert identifiers(components) == ["alpha", "beta"]

    def test_r28_empty_names_use_their_index_and_do_not_collide(self) -> None:
        components = design(
            [component("nat_gateway", name="!!!"), component("nat_gateway", name="???")]
        ).components
        assert identifiers(components) == ["c_0", "c_1"]

    def test_a_h3_dedup_trims_the_base_to_stay_within_63(self) -> None:
        """A-h3: R28 lists truncation before dedup, which would make a 63-char
        collision produce a 65-char identifier; the base is trimmed instead."""
        long_name = "a" * 63
        components = design(
            [component("nat_gateway", name=long_name) for _ in range(3)]
        ).components
        result = identifiers(components)
        assert all(len(identifier) <= MAX_IDENTIFIER_LENGTH for identifier in result)
        assert all(IDENTIFIER_PATTERN.match(identifier) for identifier in result)
        assert result[1].endswith("_2") and result[2].endswith("_3")
        assert len(set(result)) == 3

    def test_r28_dedup_across_ten_collisions_stays_valid(self) -> None:
        components = design(
            [component("nat_gateway", name="same") for _ in range(10)]
        ).components
        result = identifiers(components)
        assert len(set(result)) == 10
        assert all(IDENTIFIER_PATTERN.match(identifier) for identifier in result)

    def test_r28_a_name_colliding_with_a_generated_index_still_dedups(self) -> None:
        components = design(
            [component("nat_gateway", name="c_1"), component("nat_gateway", name="???")]
        ).components
        result = identifiers(components)
        assert len(set(result)) == 2
        assert all(IDENTIFIER_PATTERN.match(identifier) for identifier in result)

    def test_r28_hostile_names_all_produce_valid_identifiers(self) -> None:
        names = [AC9_NAME, "\n\t\x00", "🚀🚀", "-" * 70, "9" * 70, "", "   "]
        components = design(
            [component("nat_gateway", name=name or "x") for name in names]
        ).components
        result = identifiers(components)
        assert all(IDENTIFIER_PATTERN.match(identifier) for identifier in result)
        assert len(set(result)) == len(result)


class TestAssertIdentifierR28:
    @pytest.mark.parametrize("identifier", ["a", "web_server", "a" * 63, "a1_2"])
    def test_r28_valid_identifiers_accepted(self, identifier: str) -> None:
        assert_identifier(identifier)

    @pytest.mark.parametrize(
        "identifier",
        ["", "A", "1a", "_a", "a-b", "a b", "a" * 64, "a.b", "café", "a\nb"],
    )
    def test_r28_invalid_identifiers_fail_closed(self, identifier: str) -> None:
        with pytest.raises(DeliverableError):
            assert_identifier(identifier)

    @pytest.mark.parametrize("bad", ["a\n", "abc\n", "a\n\n", "abc\r\n"])
    def test_r28_trailing_newline_identifier_fails_closed(self, bad: str) -> None:
        """BUG-7 (fixed): `$` also matches before a trailing newline, so the
        guard used fullmatch. Anchoring is the whole point of a fail-closed
        assertion."""
        with pytest.raises(DeliverableError):
            assert_identifier(bad)

    def test_r28_error_never_echoes_the_offending_text(self) -> None:
        with pytest.raises(DeliverableError) as excinfo:
            assert_identifier("LEAKY IDENTIFIER")
        message = str(excinfo.value)
        assert "LEAKY" not in message
        assert "\n" not in message

    def test_r28_a_forced_bad_identifier_raises_instead_of_emitting(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Simulate a future template change that smuggles raw text through."""
        import draftsmith.deliverables.terraform as terraform_module

        monkeypatch.setattr(terraform_module, "slug", lambda name, index: "Bad Identifier")
        with pytest.raises(DeliverableError):
            render_main_tf(design([component("ec2_instance")]))


class TestCommentR29:
    @pytest.mark.parametrize("newline", ["\n", "\r", "\v", "\f", "\x85", "\u2028", "\u2029"])
    def test_r29_newlines_become_spaces(self, newline: str) -> None:
        result = comment(f"a{newline}b")
        assert result == "# a b"
        assert len(result.splitlines()) == 1

    @pytest.mark.parametrize("char", ["\x00", "\x07", "\x1b", "​", "‮", "﻿"])
    def test_r29_other_non_printables_are_stripped(self, char: str) -> None:
        assert comment(f"a{char}b") == "# ab"

    def test_r29_truncated_to_200_characters(self) -> None:
        # R29 pins the literal 200. Asserting against MAX_COMMENT_CHARS alone
        # is self-referential — it follows the constant, so a change to the
        # spec-pinned length would pass. Pin the number, then the constant.
        result = comment("y" * 500)
        assert result == "# " + "y" * 200
        assert len(result) == 202
        assert MAX_COMMENT_CHARS == 200

    @pytest.mark.parametrize("length", [199, 200, 201, 500])
    def test_r29_truncation_boundary(self, length: int) -> None:
        body = comment("y" * length)[2:]
        assert len(body) == min(length, 200)

    def test_r29_always_a_single_hash_prefixed_line(self) -> None:
        for text in ["", "   ", "plain", "a\nb\nc", "\x00\x07", "#" * 10]:
            result = comment(text)
            assert result.startswith("#")
            assert len(result.splitlines()) <= 1

    def test_r29_empty_text_yields_a_bare_hash(self) -> None:
        assert comment("") == "#"
        assert comment("\n\n") == "#"

    @pytest.mark.parametrize(
        "breakout",
        [
            'x\nresource "aws_iam_role" "pwn" {\n  name = "x"\n}',
            "*/ } resource \"aws_s3_bucket\" \"b\" {}",
            'quote" and }',
            "${var.secret}",
            "#\nnot_a_comment = true",
        ],
    )
    def test_r29_breakout_attempts_stay_inside_one_comment(self, breakout: str) -> None:
        result = comment(breakout)
        assert len(result.splitlines()) == 1
        assert result.startswith("# ")

    def test_r29_printable_unicode_survives(self) -> None:
        assert comment("naïve café 服务器") == "# naïve café 服务器"


class TestContainmentR29:
    HOSTILE_COMPONENTS: ClassVar[list[dict[str, object]]] = [
        {
            "kind": "ec2_instance",
            "name": 'evil"\nresource "aws_iam_role" "pwn" {\n  name = "x"\n}\n#',
            "summary": '*/ } resource "aws_s3_bucket" "sneaky" {}',
            "instance_type": "t3.micro",
            "count": 2,
        },
        {
            "kind": "other",
            "name": "stub",
            "summary": "s",
            "description": 'd\nresource "aws_kms_key" "k" {}',
        },
    ]

    def main_tf(self) -> str:
        return render_main_tf(design(self.HOSTILE_COMPONENTS))

    def test_r29_only_the_declared_resources_parse(self) -> None:
        assert [rtype for rtype, _ in resource_blocks(self.main_tf())] == ["aws_instance"]

    #: Raw fragments of the payloads, punctuation included. Bare identifier-ish
    #: words are excluded on purpose: slug() legitimately folds them into a
    #: resource label, and a label matching R28's pattern is inert.
    BREAKOUT_FRAGMENTS: ClassVar[tuple[str, ...]] = (
        'evil"',
        '"pwn"',
        '"sneaky"',
        '"k"',
        "*/",
        "{}",
        'name = "x"',
    )

    def test_r29_injected_breakout_syntax_appears_nowhere_outside_comments(self) -> None:
        for line in self.main_tf().splitlines():
            if line.lstrip().startswith("#"):
                continue
            for fragment in self.BREAKOUT_FRAGMENTS:
                assert fragment not in line, f"{fragment!r} escaped into {line!r}"

    def test_r29_every_rendered_label_is_a_safe_identifier(self) -> None:
        """Engine text reaches HCL structure only via slug(), so every label is
        inert even when the component name is a breakout attempt."""
        blocks = resource_blocks(self.main_tf())
        assert blocks
        for _rtype, label in blocks:
            assert IDENTIFIER_PATTERN.match(label), label

    def test_r29_engine_text_never_reaches_an_attribute_value(self) -> None:
        """Attribute values come only from the templates: they are literals or
        var/element references, never anything derived from the design text."""
        parsed = hcl2.loads(self.main_tf())
        values: list[str] = []
        for entry in parsed.get("resource", []):
            for bodies in entry.values():
                for body in bodies.values():
                    values.extend(
                        str(value) for key, value in body.items() if key != "__is_block__"
                    )
        assert values
        for value in values:
            for fragment in ("evil", "sneaky", "aws_kms_key", "aws_iam_role", "*/", "pwn"):
                assert fragment not in value, f"{fragment!r} reached the value {value!r}"

    def test_r29_component_name_and_summary_appear_as_comments(self) -> None:
        main_tf = render_main_tf(
            design([component("ec2_instance", name="Web Tier", summary="the web tier")])
        )
        assert "# ec2_instance: Web Tier" in main_tf
        assert "# the web tier" in main_tf

    def test_r29_empty_summary_emits_no_blank_comment(self) -> None:
        main_tf = render_main_tf(design([component("ec2_instance", summary="")]))
        assert "\n#\n" not in main_tf

    def test_r29_every_hcl_string_literal_is_from_a_closed_source(self) -> None:
        """Only slugged identifiers, closed-enum values and constants appear in
        quoted HCL values."""
        main_tf = render_main_tf(design(all_kind_components()))
        code_lines = [line for line in main_tf.splitlines() if not line.lstrip().startswith("#")]
        literals = re.findall(r'"([^"]*)"', "\n".join(code_lines))
        allowed = {
            *(kind.value for kind in ComponentKind),
            "aws_instance", "aws_ebs_volume", "aws_db_instance", "aws_nat_gateway",
            "aws_lb", "aws_lambda_function", "aws_dynamodb_table", "aws_s3_bucket",
            "aws_sqs_queue",
            "t3.micro", "gp3", "gp2", "postgres", "db.t3.medium", "application",
            "PAY_PER_REQUEST", "id", "S", "fifo",
        }
        identifier_like = re.compile(r"^[a-z][a-z0-9_.-]{0,70}$")
        for literal in literals:
            assert literal in allowed or identifier_like.match(literal), literal


class TestVersionsTfR30:
    def test_r30_pins_required_version_and_provider(self) -> None:
        text = render_versions_tf()
        assert f'required_version = "{TERRAFORM_REQUIRED_VERSION}"' in text
        assert 'source  = "hashicorp/aws"' in text or 'source = "hashicorp/aws"' in text
        assert AWS_PROVIDER_VERSION in text

    def test_r30_declares_the_aws_provider_with_the_region_variable(self) -> None:
        text = render_versions_tf()
        assert 'provider "aws"' in text
        assert "region = var.region" in text

    def test_r30_versions_tf_parses(self) -> None:
        parsed = hcl2.loads(render_versions_tf())
        assert "terraform" in parsed and "provider" in parsed

    def test_r30_versions_tf_is_constant(self) -> None:
        assert render_versions_tf() == render_versions_tf()


class TestVariablesTfR30:
    def test_r30_region_variable_defaults_to_the_designs_region(self) -> None:
        text = render_variables_tf(design(region="eu-west-1"))
        assert 'variable "region"' in text
        assert 'default     = "eu-west-1"' in text or 'default = "eu-west-1"' in text

    @pytest.mark.parametrize("region", ["us-east-1", "us-west-2", "eu-west-1", "ap-southeast-2"])
    def test_r30_valid_region_tokens_get_a_default(self, region: str) -> None:
        assert REGION_TOKEN.match(region)
        assert f'"{region}"' in render_variables_tf(design(region=region))

    @pytest.mark.parametrize(
        "region",
        [
            'us-east-1"\n}\nresource "aws_iam_role" "pwn" {\n',
            "US-EAST-1",
            "us east 1",
            "",
            "x" * 40,
            "🚀",
            "${var.evil}",
        ],
    )
    def test_a_h2_hostile_region_omits_the_default_and_cannot_inject(self, region: str) -> None:
        """A-h2 (security-relevant, flagged as S18): a region that is not a
        plain token yields no default plus an operator note, rather than
        engine-derived text inside an HCL value."""
        text = render_variables_tf(design(region=region))
        assert not re.search(r"^\s*default\s*=", text, re.MULTILINE)
        assert "pass -var region=" in text
        # Reviewer ruling on S18: the rejected region is *named* in a sanitized
        # comment (R24's honest-but-marked policy), so the assertion is the
        # stronger containment property rather than mere absence — no fragment
        # of the payload may appear outside a `#` comment line.
        assert "Region the design requested:" in text
        first_line = (region.splitlines() or [""])[0]
        if first_line.strip():
            offenders = [
                line
                for line in text.splitlines()
                if first_line in line and not line.lstrip().startswith("#")
            ]
            assert offenders == [], offenders
        parsed = hcl2.loads(text)
        assert "resource" not in parsed
        names = {name.strip('"') for entry in parsed["variable"] for name in entry}
        assert "region" in names

    def test_r30_placeholder_variables_declared_for_the_kinds_present(self) -> None:
        text = render_variables_tf(design(all_kind_components()))
        for name in (
            "region", "ami_id", "subnet_ids", "availability_zones", "db_subnet_group_name",
            "db_username", "nat_eip_allocation_ids", "public_subnet_ids",
            "lambda_package_path", "lambda_handler", "lambda_runtime",
            "lambda_execution_role_arn",
        ):
            assert f'variable "{name}"' in text

    def test_r30_no_duplicate_variable_blocks(self) -> None:
        text = render_variables_tf(design(all_kind_components()))
        declared = re.findall(r'variable "([^"]+)"', text)
        assert len(declared) == len(set(declared))

    def test_r30_unneeded_variables_are_not_declared(self) -> None:
        text = render_variables_tf(design([component("s3_bucket")]))
        assert 'variable "ami_id"' not in text
        assert 'variable "region"' in text

    def test_r30_every_referenced_variable_is_declared(self) -> None:
        for components in ([component(kind)] for kind in ComponentKind):
            model = design(list(components))
            files = render_skeleton(model)
            referenced = set(
                re.findall(r"\bvar\.([a-z_][a-z0-9_]*)", files[MAIN_TF] + files[VERSIONS_TF])
            )
            declared = set(re.findall(r'variable "([^"]+)"', files[VARIABLES_TF]))
            assert referenced <= declared, referenced - declared

    def test_r30_every_declared_variable_is_referenced(self) -> None:
        files = render_skeleton(design(all_kind_components()))
        referenced = set(
            re.findall(r"\bvar\.([a-z_][a-z0-9_]*)", files[MAIN_TF] + files[VERSIONS_TF])
        )
        declared = set(re.findall(r'variable "([^"]+)"', files[VARIABLES_TF]))
        assert declared == referenced


class TestRegionTokenAnchoring:
    """BUG-7's family: REGION_TOKEN gates whether an engine-derived region may
    reach an HCL value, so it must be anchored the same way."""

    @pytest.mark.parametrize("region", ["us-east-1\n", "us-east-1\n}", "us-east-1\r\n"])
    def test_r29_newline_bearing_region_is_not_a_valid_token(self, region: str) -> None:
        assert not REGION_TOKEN.fullmatch(region)
        rendered = render_variables_tf(design([component("s3_bucket")], region=region))
        # no default is emitted, so the payload never reaches an HCL value;
        # it appears only inside the sanitized note comment (S18 ruling)
        assert not re.search(r"^\s*default\s*=", rendered, re.MULTILINE)
        assert "pass -var region=" in rendered
        offenders = [
            line
            for line in rendered.splitlines()
            if "us-east-1" in line and not line.lstrip().startswith("#")
        ]
        assert offenders == []


class TestMainTfR30:
    def test_r30_resources_in_component_order(self) -> None:
        components = [
            component("s3_bucket", name="third"),
            component("ec2_instance", name="first"),
            component("nat_gateway", name="second"),
        ]
        blocks = resource_blocks(render_main_tf(design(components)))
        assert [name for _rtype, name in blocks] == ["third", "first", "second"]

    def test_r30_identifiers_match_the_slug_pipeline(self) -> None:
        components = design(all_kind_components()).components
        expected = [
            identifier
            for identifier, comp in zip(identifiers(components), components, strict=True)
            if comp.kind is not ComponentKind.OTHER
        ]
        blocks = resource_blocks(render_main_tf(design(all_kind_components())))
        assert [name for _rtype, name in blocks] == expected

    def test_r30_main_tf_parses_for_every_kind_individually(self) -> None:
        for kind in ComponentKind:
            main_tf = render_main_tf(design([component(kind.value)]))
            hcl2.loads(main_tf)

    def test_r30_skeleton_has_exactly_the_three_files_in_order(self) -> None:
        files = render_skeleton(design())
        assert list(files) == [VERSIONS_TF, VARIABLES_TF, MAIN_TF]
        assert list(files) == [
            "terraform/versions.tf",
            "terraform/variables.tf",
            "terraform/main.tf",
        ]


class TestFmtInvariantsR30:
    @pytest.fixture(scope="class")
    def files(self) -> dict[str, str]:
        merged: dict[str, str] = {}
        for label, components in (
            ("all", all_kind_components()),
            ("single", [component("ec2_instance", count=1)]),
            ("other", [component("other")]),
        ):
            for name, text in render_skeleton(design(components)).items():
                merged[f"{label}:{name}"] = text
        return merged

    def test_r30_no_tabs(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            assert "\t" not in text, name

    def test_r30_no_trailing_whitespace(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            for line in text.splitlines():
                assert line == line.rstrip(), f"{name}: {line!r}"

    def test_r30_indentation_is_two_spaces(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            for line in text.splitlines():
                indent = len(line) - len(line.lstrip(" "))
                assert indent % 2 == 0, f"{name}: {line!r}"

    def test_r30_files_end_with_exactly_one_newline(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            assert text.endswith("\n") and not text.endswith("\n\n"), name

    def test_r30_assignment_equals_aligned_within_a_run(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            run: list[str] = []

            def check(run: list[str], name: str = name) -> None:
                if len(run) > 1:
                    columns = {line.index("=") for line in run}
                    assert len(columns) == 1, f"{name}: unaligned run {run}"

            for line in [*text.splitlines(), ""]:
                # fmt aligns `=` within a run of assignments at the SAME depth;
                # a nested block starts a new run.
                if re.match(r"^\s+[a-z_]+\s+=\s", line):
                    same_depth = not run or (
                        len(line) - len(line.lstrip(" ")) == len(run[0]) - len(run[0].lstrip(" "))
                    )
                    if not same_depth:
                        check(run)
                        run = []
                    run.append(line)
                    continue
                check(run)
                run = []

    @pytest.mark.skipif(TERRAFORM_BIN is None, reason="no terraform/tofu binary on PATH")
    def test_r30_terraform_fmt_check_passes(self, tmp_path: Path) -> None:
        """The real formatter, when a binary is available. CI is authoritative."""
        for label, components in (
            ("all", all_kind_components()),
            ("single", [component("ec2_instance", count=1)]),
            ("other", [component("other")]),
            ("hostile", [component("ec2_instance", name=AC9_NAME, summary="a\nb")]),
        ):
            directory = tmp_path / label / "terraform"
            directory.mkdir(parents=True)
            for name, text in render_skeleton(design(components)).items():
                (directory / Path(name).name).write_text(text, encoding="utf-8")
            result = subprocess.run(
                [str(TERRAFORM_BIN), "fmt", "-check", "-diff", str(directory)],
                capture_output=True,
                text=True,
                timeout=120,
            )
            assert result.returncode == 0, result.stdout + result.stderr


class TestCountMetaArgument:
    """R30 requires `terraform validate` to pass on the rendered skeletons."""

    COUNTED_KINDS = ("ec2_instance", "ebs_volume", "nat_gateway")

    @staticmethod
    def blocks_using_count_index_without_count(main_tf: str) -> list[str]:
        offenders: list[str] = []
        for match in re.finditer(
            r'^resource "[^"]+" "[^"]+" \{$(?:\n(?!\}).*)*\n\}$', main_tf, re.M
        ):
            body = match.group(0)
            if "count.index" in body and not re.search(r"^\s+count\s+=", body, re.M):
                offenders.append(body)
        return offenders

    @pytest.mark.parametrize("kind", COUNTED_KINDS)
    def test_r30_count_greater_than_one_declares_count(self, kind: str) -> None:
        main_tf = render_main_tf(design([component(kind, count=3)]))
        assert "count         = 3" in main_tf or re.search(r"count\s+= 3", main_tf)
        assert self.blocks_using_count_index_without_count(main_tf) == []

    @pytest.mark.parametrize("kind", COUNTED_KINDS)
    def test_r30_count_of_one_does_not_reference_count_index(self, kind: str) -> None:
        """BUG-6 (fixed): count is emitted for every count, so count.index is
        always valid — terraform validate rejects it otherwise."""
        main_tf = render_main_tf(design([component(kind, count=1)]))
        assert self.blocks_using_count_index_without_count(main_tf) == []
        assert re.search(r"count\s+= 1", main_tf)

    @pytest.mark.parametrize("kind", COUNTED_KINDS)
    @pytest.mark.parametrize("count", [1, 2, 7])
    def test_r30_count_and_count_index_always_travel_together(
        self, kind: str, count: int
    ) -> None:
        """The invariant, swept: any block using count.index declares count."""
        main_tf = render_main_tf(design([component(kind, count=count)]))
        assert self.blocks_using_count_index_without_count(main_tf) == []
        assert re.search(rf"count\s+= {count}", main_tf)

    def test_r30_ci_fixture_set_exercises_the_count_one_path(self) -> None:
        """The CI validate job is only as good as the skeletons it renders
        (S19). BUG-6 was invisible to it because every eval scenario used
        count=2; render_skeletons now also emits a coverage design, so a
        regression of this class fails the job."""
        from tests.evals.render_skeletons import coverage_design

        singles = [
            c
            for c in coverage_design().components
            if c.kind.value in self.COUNTED_KINDS and getattr(c, "count", 1) == 1
        ]
        assert {c.kind.value for c in singles} == set(self.COUNTED_KINDS)

    def test_r30_ci_fixture_set_covers_every_component_kind(self) -> None:
        """Every kind reaches terraform validate, not just the ones the four
        narrative scenarios happen to use."""
        from draftsmith.core.models import ComponentKind
        from tests.evals.render_skeletons import coverage_design

        assert {c.kind for c in coverage_design().components} == set(ComponentKind)
