"""The offline HCL evaluator's own controls (``tests/hcl_eval.py``).

Every infrastructure test in this suite that evaluates an expression relies
on this module, so it is held to known answers first: precedence, multi-line
arguments, objects, ``for`` with ``if``, splats, interpolation and escapes,
regular expressions in Terraform's sense, references it cannot resolve, and
constructs it does not model — which must raise, never pass quietly.

(It earned this file: its first version read a multi-line ``concat(...)`` as
having no arguments, so ``iam.tf`` appeared to drop no statement at all. The
case is pinned below.)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from .hcl_eval import (
    HclError,
    Ref,
    Unresolved,
    Unsupported,
    evaluate,
    parse_expression,
    re2_to_python,
    read_root,
    root_evaluator,
    validation_passes,
)


def value(text: str, **scope: Any) -> Any:
    return evaluate(parse_expression(text), **scope)


class TestKnownAnswers:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("true || false && false", True),
            ("(true || false) && false", False),
            ("1 + 2 * 3 == 7", True),
            ("!false && 1 < 2", True),
            ("-3 + 1", -2),
            ("10 / 4", 2.5),
            ("7 % 3", 1),
            ('"a" == "a"', True),
            ('1 == "1"', False),
            ("1 == 1.0", True),
            ("true ? 1 : 2", 1),
            ("false ? 1 : 2", 2),
            ("[1, 2, 3]", [1, 2, 3]),
            ('{ a = 1, "b-c" = 2 }', {"a": 1, "b-c": 2}),
            ("[for x in [1, 2, 3] : x * 2 if x != 2]", [2, 6]),
            ('[for k, v in { a = 1, b = 2 } : "${k}=${v}"]', ["a=1", "b=2"]),
            ('concat(\n  true ? ["A"] : [],\n  false ? [] : ["B"],\n)', ["A", "B"]),
            ("merge({ a = 1 }, {\n  b = 2\n})", {"a": 1, "b": 2}),
            ('try(regex("^a$", "b"), "fallback")', "fallback"),
            ('try("first", regex("^a$", "b"))', "first"),
            ("try(length(null), 0)", 0),
            ('toset(["b", "a", "b"]) == toset(["a", "b"])', True),
            ('toset(["a"]) == ["a"]', False),
            ('tolist(toset(["b", "a"]))', ["a", "b"]),
            ("keys({ b = 1, a = 2 })", ["a", "b"]),
            ('one(toset(["x"]))', "x"),
            ("length(toset([1, 1, 2]))", 2),
            ('join("$", ["user:project", "demo"])', "user:project$demo"),
            ('"x${1 + 1}y"', "x2y"),
            ('"quote \\" and \\\\ backslash"', 'quote " and \\ backslash'),
            ('"literal $${x}"', "literal ${x}"),
            ('trimsuffix(trimprefix("https://h.example/", "https://"), "/")', "h.example"),
            ("contains([1, 3, 5], 3)", True),
            ('lookup({ a = 1 }, "b", 7)', 7),
            ("floor(2.7)", 2),
            ('length(["a", "b"])', 2),
            ('alltrue([for s in ["repo:a", "repo:b"] : startswith(s, "repo:")])', True),
            ("jsondecode(jsonencode({ b = [1, true], a = null }))", {"a": None, "b": [1, True]}),
            ("one([])", None),
            ("tostring(5)", "5"),
        ],
    )
    def test_an_expression_evaluates_as_terraform_would(self, text: str, expected: Any) -> None:
        assert value(text) == expected

    def test_names_come_from_the_scope(self) -> None:
        assert value("var.a.b", var={"a": {"b": 3}}) == 3
        assert value("local.x[1]", local={"x": ["p", "q"]}) == "q"
        assert value("x[*].arn", x=[{"arn": "1"}, {"arn": "2"}]) == ["1", "2"]

    def test_an_unknown_name_is_a_reference_with_its_path(self) -> None:
        assert value("aws_cloudfront_distribution.demo.arn") == Ref(
            "aws_cloudfront_distribution.demo.arn"
        )
        assert value("data.x.y[0].id") == Ref("data.x.y[0].id")

    @pytest.mark.parametrize(
        "text",
        ['aws_x.y.arn == "a"', "upper(aws_x.y.arn)", "aws_x.y.n + 1", '"a${aws_x.y.arn}"'],
    )
    def test_an_operation_on_a_reference_is_unresolved_not_a_guess(self, text: str) -> None:
        with pytest.raises((Unresolved, Unsupported)):
            value(text)

    @pytest.mark.parametrize(
        "text",
        [
            "coalescelist([], [1])",
            "coalesce(null, 1)",
            'upper("a")',
            "{ for k, v in { a = 1 } : k => v }",
            "<<EOT\nhi\nEOT",
        ],
    )
    def test_an_unmodelled_construct_raises_unsupported(self, text: str) -> None:
        with pytest.raises(Unsupported):
            value(text)

    def test_an_evaluation_error_is_an_hcl_error_and_can_catches_only_that(self) -> None:
        with pytest.raises(HclError):
            value('regex("^a$", "b")')
        assert value('can(regex("^a$", "b"))') is False
        assert value('can(regex("^a$", "a"))') is True
        with pytest.raises(Unsupported):
            value('can(upper("a"))')

    def test_try_with_no_good_argument_is_an_error_and_passes_unknowns_on(self) -> None:
        with pytest.raises(HclError):
            value('try(regex("^a$", "b"), length(null))')
        with pytest.raises(Unresolved):
            value("try(length(aws_x.y.list), 0)")

    def test_logical_operators_evaluate_both_sides(self) -> None:
        with pytest.raises(HclError):
            value('true || regex("^a$", "b") == "b"')

    def test_a_missing_attribute_of_a_known_object_is_an_error(self) -> None:
        with pytest.raises(HclError):
            value("var.nope", var={"a": 1})


class TestRegularExpressions:
    @pytest.mark.parametrize(
        ("pattern", "text", "matches"),
        [
            ("^[a-z]{3}$", "abc", True),
            ("^[a-z]{3}$", "abc\n", False),
            ("^[^@[:space:]]+@x$", "a@x", True),
            ("^[^@[:space:]]+@x$", "a b@x", False),
            ("^[A-Z0-9]{1,64}$", "E1ABC", True),
            ("^[A-Z0-9]{1,64}$", "e1abc", False),
            ("[.]", "a.b", True),
        ],
    )
    def test_re2_patterns_mean_what_they_mean_in_terraform(
        self, pattern: str, text: str, matches: bool
    ) -> None:
        assert value(f'can(regex("{pattern}", "{text}"))'.replace("\n", "\\n")) is matches

    def test_end_of_text_is_not_before_a_trailing_newline(self) -> None:
        assert re2_to_python("^a$") == r"^a\Z"

    def test_an_unmodelled_regex_construct_raises(self) -> None:
        with pytest.raises(Unsupported):
            re2_to_python("(?i)abc")


SAMPLE_ROOT = """
variable "n" {
  type    = number
  default = 5
  validation {
    condition     = var.n == floor(var.n) && var.n >= 1 && var.n <= 10
    error_message = "1..10"
  }
}

variable "a" {
  type    = string
  default = ""
  validation {
    condition     = (var.a == "") == (var.b == "")
    error_message = "together"
  }
}

variable "b" {
  type    = string
  default = ""
}

locals {
  doubled = var.n * 2
  tagged  = local.doubled + 1
}

resource "aws_thing" "x" {
  count = var.a == "" ? 0 : 1
  name  = "${var.b}-x"
}
"""


class TestRoots:
    @pytest.fixture()
    def root(self, tmp_path: Path) -> Any:
        (tmp_path / "main.tf").write_text(SAMPLE_ROOT, encoding="utf-8")
        return read_root(tmp_path)

    def test_a_root_reads_its_blocks_and_evaluates_locals_lazily(self, root: Any) -> None:
        assert sorted(root.variables) == ["a", "b", "n"]
        assert sorted(root.resources) == ["aws_thing.x"]
        evaluator = root_evaluator(root, {"n": 4})
        assert evaluator.scope["local"]["tagged"] == 9
        resource = root.resource("aws_thing.x")
        assert evaluator.evaluate(resource.attributes["count"]) == 0
        assert (
            root_evaluator(root, {"a": "1", "b": "q"}).evaluate(resource.attributes["name"])
            == "q-x"
        )

    @pytest.mark.parametrize(
        ("n", "ok"), [(1, True), (10, True), (0, False), (11, False), (2.5, False)]
    )
    def test_a_validation_is_run_against_values(self, root: Any, n: Any, ok: bool) -> None:
        assert validation_passes(root, "n", n) is ok

    def test_a_validation_reading_another_variable(self, root: Any) -> None:
        assert validation_passes(root, "a", "x", b="y")
        assert not validation_passes(root, "a", "x")
        assert not validation_passes(root, "a", "", b="y")

    def test_an_undeclared_variable_is_refused(self, root: Any) -> None:
        with pytest.raises(AssertionError):
            root_evaluator(root, {"undeclared": 1})

    def test_a_variable_without_validation_is_refused(self, root: Any) -> None:
        with pytest.raises(AssertionError):
            validation_passes(root, "b", "x")


# --- Where it must refuse or fail -----------------------------------------------------------
#
# The checks that rely on this module are only as good as its refusals: a
# construct it read wrongly, or skipped, would make a root look compliant.
# Each case below is one way of failing — an evaluation error Terraform would
# report, a value only Terraform knows, or a construct outside the model —
# and each must raise its own exception rather than produce a value.

HCL_ERRORS = [
    ("[1, 2][2]", {}),
    ("[1, 2][-1]", {}),
    ('{ a = 1 }["b"]', {}),
    ('"text".attribute', {}),
    ("5[0]", {}),
    ("[for x in 5 : x]", {}),
    ("x[*].arn", {"x": [{"id": "1"}]}),
    ('1 + "1"', {}),
    ("!1", {}),
    ("-true", {}),
    ('"a" < "b"', {}),
    ("true && 1", {}),
    ('"yes" ? 1 : 2', {}),
    ("length(5)", {}),
    ('contains("abc", "a")', {}),
    ('lookup("abc", "a")', {}),
    ('lookup({ a = 1 }, "b")', {}),
    ("one([1, 2])", {}),
    ("one(5)", {}),
    ("tolist(5)", {}),
    ("toset(5)", {}),
    ("keys([1])", {}),
    ("merge({ a = 1 }, [1])", {}),
    ("concat([1], 2)", {}),
    ("regex(1, 2)", {}),
    ('startswith(1, "a")', {}),
    ("tostring([1])", {}),
    ('jsondecode("{not json")', {}),
    ("floor(true)", {}),
    ("local.missing", {"local": {}}),
    ('"${[1, 2]}x"', {}),
]

UNRESOLVED = [
    "aws_x.y.enabled ? 1 : 2",
    "!aws_x.y.enabled",
    "[for x in aws_x.y.list : x]",
    "aws_x.y.list[*].arn",
    "local.known[aws_x.y.index]",
    "length(aws_x.y.list)",
    "contains([1], aws_x.y.n)",
    "one(aws_x.y.list)",
    "tolist(aws_x.y.list)",
    'toset(["a", aws_x.y.name])',
    "merge({ a = 1 }, aws_x.y.tags)",
    "concat([1], aws_x.y.list)",
    "jsonencode({ a = aws_x.y.arn })",
    "jsondecode(aws_x.y.policy)",
    'trimprefix(aws_x.y.url, "https://")',
    "tostring(aws_x.y.n)",
    "templatefile(aws_x.y.path, {})",
    "aws_x.y.list[*]",
]

UNSUPPORTED = [
    "x.*.id",
    'regex("^(?P<name>a)$", "a")',
    "toset([[1]])",
    'regex("(?i)a", "A")',
    'provider::aws::arn_parse("x")',
]


class TestRefusals:
    @pytest.mark.parametrize(("text", "scope"), HCL_ERRORS, ids=[t for t, _ in HCL_ERRORS])
    def test_an_expression_terraform_would_reject_is_an_hcl_error(
        self, text: str, scope: dict[str, Any]
    ) -> None:
        with pytest.raises(HclError):
            value(text, **scope)

    @pytest.mark.parametrize("text", UNRESOLVED)
    def test_a_value_only_terraform_knows_is_never_guessed(self, text: str) -> None:
        with pytest.raises(Unresolved):
            value(text, local={"known": [1, 2]})

    @pytest.mark.parametrize("text", UNSUPPORTED)
    def test_a_construct_outside_the_model_is_refused(self, text: str) -> None:
        with pytest.raises(Unsupported):
            value(text)

    def test_can_and_try_do_not_swallow_what_is_not_an_evaluation_error(self) -> None:
        """Terraform's ``can`` hides errors; here it must not hide the two
        things that mean "this evaluator does not know"."""
        assert value("can([1][5])") is False
        with pytest.raises(Unresolved):
            value("can(length(aws_x.y.list))")
        with pytest.raises(Unsupported):
            value('try(upper("a"), "fallback")')

    def test_a_validation_whose_condition_errors_counts_as_failed(self, tmp_path: Path) -> None:
        text = (
            'variable "v" {\n  type = string\n  validation {\n'
            '    condition     = regex("^a$", var.v) == "a"\n    error_message = "a"\n  }\n}\n'
        )
        (tmp_path / "main.tf").write_text(text, encoding="utf-8")
        root = read_root(tmp_path)
        assert validation_passes(root, "v", "a") is True
        assert validation_passes(root, "v", "b") is False

    def test_a_validation_reading_an_unknown_value_is_not_reported_as_passing(
        self, tmp_path: Path
    ) -> None:
        text = (
            'variable "v" {\n  type = string\n  validation {\n'
            '    condition     = var.v == aws_x.y.name\n    error_message = "a"\n  }\n}\n'
        )
        (tmp_path / "main.tf").write_text(text, encoding="utf-8")
        with pytest.raises(Unresolved):
            validation_passes(read_root(tmp_path), "v", "a")

    def test_a_local_that_refers_to_itself_is_an_error_not_a_loop(self, tmp_path: Path) -> None:
        (tmp_path / "main.tf").write_text(
            "locals {\n  a = local.b\n  b = local.a\n  c = 1\n}\n", encoding="utf-8"
        )
        evaluator = root_evaluator(read_root(tmp_path), {})
        assert evaluator.scope["local"]["c"] == 1
        assert sorted(evaluator.scope["local"]) == ["a", "b", "c"]
        assert len(evaluator.scope["local"]) == 3 and "a" in evaluator.scope["local"]
        with pytest.raises(HclError):
            evaluator.scope["local"]["a"]

    @pytest.mark.parametrize(
        "text",
        [
            'resource "aws_x" "y" {\n  a = 1\n  a = 2\n}\n',
            'resource "aws_x" "y" {\n}\n\nresource "aws_x" "y" {\n}\n',
            'data "aws_x" "y" {\n}\n\ndata "aws_x" "y" {\n}\n',
            "locals {\n  a = 1\n}\n\nlocals {\n  a = 2\n}\n",
            "a = 1\n",
        ],
        ids=["attribute-twice", "resource-twice", "data-twice", "local-twice", "top-level-attr"],
    )
    def test_a_root_that_says_something_twice_is_refused(self, tmp_path: Path, text: str) -> None:
        """Terraform rejects each of these; reading the first, or the last,
        would let the other say anything."""
        (tmp_path / "main.tf").write_text(text, encoding="utf-8")
        with pytest.raises(AssertionError):
            root = read_root(tmp_path)
            _ = (root.resources, root.data, root.locals)

    def test_a_directory_with_no_tf_file_is_not_an_empty_root(self, tmp_path: Path) -> None:
        (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
        with pytest.raises(AssertionError):
            read_root(tmp_path)

    def test_child_requires_exactly_one_block(self, tmp_path: Path) -> None:
        (tmp_path / "main.tf").write_text(
            'resource "aws_x" "y" {\n  ttl {\n  }\n  ttl {\n  }\n}\n', encoding="utf-8"
        )
        block = read_root(tmp_path).resource("aws_x.y")
        assert len(block.children("ttl")) == 2 and block.has("name") is False
        with pytest.raises(AssertionError):
            block.child("ttl")
        with pytest.raises(AssertionError):
            block.child("absent")

    def test_a_parser_without_the_tree_api_is_refused_not_worked_around(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """python-hcl2 is declared as ``>= 4, < 9``; this module needs the
        parse tree. A release without it must fail every test that reads a
        root, loudly, rather than fall back to something that reads less."""
        from . import hcl_eval

        class NoTree:
            pass

        monkeypatch.setattr(hcl_eval, "hcl2", NoTree())
        with pytest.raises(Unsupported):
            parse_expression("1")

        class NotATree:
            @staticmethod
            def parses_to_tree(text: str) -> dict[str, Any]:
                return {}

        monkeypatch.setattr(hcl_eval, "hcl2", NotATree())
        with pytest.raises(Unsupported):
            parse_expression("1")


class TestTemplatefile:
    """``templatefile`` as R81 pins it: bare ``${name}`` placeholders only."""

    def render(self, tmp_path: Path, template: str, variables: str) -> Any:
        (tmp_path / "t.tftpl").write_text(template, encoding="utf-8")
        return value(
            f'templatefile("${{path.module}}/t.tftpl", {variables})', path={"module": str(tmp_path)}
        )

    def test_placeholders_are_substituted(self, tmp_path: Path) -> None:
        rendered = self.render(tmp_path, '{"a": "${x}-${n}", "b": "${x}"}', '{ x = "v", n = 5 }')
        assert rendered == '{"a": "v-5", "b": "v"}'

    @pytest.mark.parametrize(
        ("template", "variables", "error"),
        [
            ("%{ if x }a%{ endif }", '{ x = "v" }', Unsupported),
            ('{"literal": "$${x}"}', '{ x = "v" }', Unsupported),
            ("${upper(x)}", '{ x = "v" }', Unsupported),
            ("${x.y}", '{ x = "v" }', Unsupported),
            ("${missing}", '{ x = "v" }', HclError),
            ("${x}", '{ x = ["a"] }', HclError),
            ("${x}", "{ x = aws_x.y.arn }", Unresolved),
            ("${x}", '"not an object"', HclError),
        ],
        ids=[
            "directive",
            "escape",
            "call",
            "attribute",
            "unset",
            "list",
            "unknown",
            "not-an-object",
        ],
    )
    def test_a_template_this_rendering_cannot_follow_is_refused(
        self, tmp_path: Path, template: str, variables: str, error: type[Exception]
    ) -> None:
        with pytest.raises(error):
            self.render(tmp_path, template, variables)


class TestRegularExpressionTranslation:
    @pytest.mark.parametrize(
        ("pattern", "text", "matches"),
        [
            (r"^[\\d]+$", "123", True),
            (r"^\\d+$", "12a", False),
            ("^[]a]+$", "]a]", True),
            ("^[^]]+$", "a]", False),
            ("^[[:alpha:]][[:alnum:]]*$", "a1", True),
            ("^[[:alpha:]][[:alnum:]]*$", "1a", False),
            ("^[[:digit:]]{12}$", "123456789012", True),
            ("a$", "a\\n", False),
        ],
    )
    def test_classes_escapes_and_anchors(self, pattern: str, text: str, matches: bool) -> None:
        assert value(f'can(regex("{pattern}", "{text}"))') is matches

    def test_capture_groups_come_back_as_terraform_returns_them(self) -> None:
        assert value('regex("^(a)(b)$", "ab")') == ["a", "b"]
        assert value('regex("b", "abc")') == "b"


class TestStringConversions:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ('"${true}-${false}"', "true-false"),
            ('"${1.5}x"', "1.5x"),
            ('"${4 / 2}x"', "2x"),
            ('"caf\\u00e9"', "café"),
            ('"literal %%{x}"', "literal %{x}"),
            ('"tab\\tnew\\nline"', "tab\tnew\nline"),
        ],
    )
    def test_values_join_into_strings_as_terraform_writes_them(
        self, text: str, expected: str
    ) -> None:
        assert value(text) == expected

    def test_a_missing_local_of_a_root_is_an_error(self, tmp_path: Path) -> None:
        (tmp_path / "main.tf").write_text("locals {\n  a = local.nowhere\n}\n", encoding="utf-8")
        with pytest.raises(HclError):
            root_evaluator(read_root(tmp_path), {}).scope["local"]["a"]


class TestAttributeNamesTheParserCallsKeywords:
    def test_for_each_is_read_as_an_attribute(self, tmp_path: Path) -> None:
        """The first version raised on any ``for_each``, so "no for_each" could
        not be asserted: the file that had one could not be read at all."""
        (tmp_path / "main.tf").write_text(
            'resource "aws_x" "y" {\n  for_each = toset(["a", "b"])\n  name     = each.key\n}\n\n'
            'resource "aws_x" "z" {\n  dynamic "rule" {\n    for_each = [1]\n    content {\n'
            "      id = rule.value\n    }\n  }\n}\n",
            encoding="utf-8",
        )
        root = read_root(tmp_path)
        block = root.resource("aws_x.y")
        assert "for_each" in block.attributes and "count" not in block.attributes
        assert evaluate(block.attributes["for_each"]) == frozenset({"a", "b"})
        (dynamic,) = root.resource("aws_x.z").children("dynamic")
        assert dynamic.labels == ("rule",) and "for_each" in dynamic.attributes


class TestTheInstalledParser:
    def test_python_hcl2_is_a_release_this_module_can_read(self) -> None:
        """``pyproject.toml`` declares ``python-hcl2 >= 4, < 9``; this module
        cannot read with all of that range. It needs the parse-tree API,
        which arrived in 8.x, and the grammar from 8.1.2 on (8.1.0 and 8.1.1
        parse ``true`` and ``false`` as identifiers, so every boolean here
        becomes a reference). Tried in scratch environments: 4.0.0, 4.3.5,
        5.1.1, 6.1.1, 7.3.1, 8.1.0 and 8.1.1 fail — loudly, never silently —
        and 8.1.2, 8.1.3, 8.1.4, 8.2.0 and 8.3.0 pass. This test only makes
        the reason readable; the lower bound belongs in the ``dev`` extra."""
        from importlib.metadata import version

        installed = tuple(int(part) for part in version("python-hcl2").split(".")[:3])
        assert (8, 1, 2) <= installed < (9,), (
            f"python-hcl2 {'.'.join(map(str, installed))} is installed; "
            "tests/hcl_eval.py needs >= 8.1.2, < 9"
        )
        assert value("true") is True and value("false") is False and value("null") is None
