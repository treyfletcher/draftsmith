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
