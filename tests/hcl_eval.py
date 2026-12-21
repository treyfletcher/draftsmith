"""Read the Terraform roots as data, and evaluate their expressions (R80 (c), (d)).

Terraform cannot run where the offline suite runs, and the roots must still be
checked offline. ``python-hcl2`` parses HCL; this module turns its parse tree
into blocks and attributes, and **evaluates** expressions instead of matching
their text — so a check about ``reserved_concurrent_executions`` asks what
the expression gives for ``demo_enabled = false``, not whether it is spelled
a particular way, and a variable's ``validation`` condition is run against
values.

The evaluator covers the constructs these roots use and **refuses everything
else**: an unknown node or function raises :class:`Unsupported`, so a change
to a root that this module cannot follow fails the tests instead of being
skipped over. A reference to something not in scope (a resource attribute,
an unknown value) evaluates to a :class:`Ref` that remembers its path, so
``source_arn = aws_cloudfront_distribution.demo.arn`` can be checked as a
reference; any operation on a ``Ref`` raises :class:`Unresolved`.

It is a test aid with known limits, stated rather than hidden:

* regular expressions are Terraform's RE2; they are translated for Python's
  ``re`` only as far as these roots need (``[:space:]``; ``$`` meaning end of
  text). A construct outside that raises :class:`Unsupported`.
* ``&&`` and ``||`` evaluate both sides, as Terraform's do.
* numbers are Python ``int``/``float``; strings are compared exactly.

What the evaluator says about a root is a claim about this reading of it.
What Terraform says is checked by the ``infra`` job (``validate``, and the
``terraform test`` files under ``infra/demo/tests/``).
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import hcl2
from lark import Token, Tree


class Unsupported(Exception):
    """A construct this evaluator does not model."""


class Unresolved(Exception):
    """An operation on a value that is only known to Terraform at plan time."""


class HclError(Exception):
    """What Terraform would report as an evaluation error."""


@dataclass(frozen=True)
class Ref:
    """A reference to something outside the evaluation scope."""

    path: str

    def __str__(self) -> str:
        return self.path


def _parse_tree(text: str) -> Tree:
    parse = getattr(hcl2, "parses_to_tree", None)
    if parse is None:
        raise Unsupported("this python-hcl2 has no parses_to_tree")
    tree = parse(text)
    if not isinstance(tree, Tree):
        raise Unsupported(f"python-hcl2 returned {type(tree).__name__}, not a parse tree")
    return tree


# --- Blocks --------------------------------------------------------------------


@dataclass
class Block:
    """One HCL block: its kind, labels, attributes (as expression trees) and child blocks."""

    kind: str
    labels: tuple[str, ...]
    attributes: dict[str, Tree] = field(default_factory=dict)
    blocks: list[Block] = field(default_factory=list)
    source: str = ""

    def children(self, kind: str) -> list[Block]:
        return [block for block in self.blocks if block.kind == kind]

    def child(self, kind: str) -> Block:
        found = self.children(kind)
        if len(found) != 1:
            raise AssertionError(f"{self.kind} {self.labels}: {len(found)} {kind!r} blocks")
        return found[0]

    def has(self, name: str) -> bool:
        return name in self.attributes


def _string_literal(tree: Tree) -> str:
    """The value of a block label: a string with no interpolation."""
    value = Evaluator({}).evaluate(tree)
    if not isinstance(value, str):
        raise Unsupported(f"block label is not a string: {value!r}")
    return value


def _body(tree: Tree, source: str) -> tuple[dict[str, Tree], list[Block]]:
    attributes: dict[str, Tree] = {}
    blocks: list[Block] = []
    for child in tree.children:
        if not isinstance(child, Tree):
            continue
        if child.data == "attribute":
            parts = [part for part in child.children if isinstance(part, Tree)]
            name = _attribute_name(parts[0])
            if name in attributes:
                raise AssertionError(f"attribute {name} defined twice")
            attributes[name] = parts[1]
        elif child.data == "block":
            blocks.append(_block(child, source))
        elif child.data == "new_line_or_comment":
            continue
        else:
            raise Unsupported(f"body element {child.data}")
    return attributes, blocks


def _block(tree: Tree, source: str) -> Block:
    parts = [part for part in tree.children if isinstance(part, Tree)]
    kind = _identifier(parts[0])
    labels: list[str] = []
    body: Tree | None = None
    for part in parts[1:]:
        if part.data == "body":
            body = part
        elif part.data == "identifier":
            labels.append(_identifier(part))
        else:
            labels.append(_string_literal(part))
    attributes, blocks = _body(body, source) if body is not None else ({}, [])
    return Block(kind, tuple(labels), attributes, blocks, source)


def _attribute_name(tree: Tree) -> str:
    """An attribute's name. The parser reads ``for_each``, ``for``, ``in``
    and ``if`` as keywords even on the left of ``=``; ``for_each`` is an
    argument every resource accepts, so it must be readable as one — a check
    that ``for_each`` is absent is otherwise a check that the file failed to
    parse."""
    if tree.data == "keyword":
        return str(tree.children[0])
    return _identifier(tree)


def _identifier(tree: Tree) -> str:
    if tree.data != "identifier":
        raise Unsupported(f"expected an identifier, found {tree.data}")
    return str(tree.children[0])


def read_file(path: Path) -> list[Block]:
    """The top-level blocks of one HCL file."""
    text = path.read_text(encoding="utf-8")
    tree = _parse_tree(text)
    body = next(child for child in tree.children if isinstance(child, Tree))
    attributes, blocks = _body(body, path.name)
    if attributes:
        raise AssertionError(f"{path}: top-level attributes {sorted(attributes)}")
    return blocks


@dataclass
class Root:
    """A Terraform root module: every ``.tf`` file in one directory, merged."""

    path: Path
    blocks: list[Block]

    def of_kind(self, kind: str) -> list[Block]:
        return [block for block in self.blocks if block.kind == kind]

    @property
    def resources(self) -> dict[str, Block]:
        return _keyed(self.of_kind("resource"))

    @property
    def data(self) -> dict[str, Block]:
        return _keyed(self.of_kind("data"))

    @property
    def variables(self) -> dict[str, Block]:
        return {block.labels[0]: block for block in self.of_kind("variable")}

    @property
    def outputs(self) -> dict[str, Block]:
        return {block.labels[0]: block for block in self.of_kind("output")}

    @property
    def locals(self) -> dict[str, Tree]:
        merged: dict[str, Tree] = {}
        for block in self.of_kind("locals"):
            for name, tree in block.attributes.items():
                if name in merged:
                    raise AssertionError(f"local {name} defined twice")
                merged[name] = tree
        return merged

    def resource(self, address: str) -> Block:
        return self.resources[address]

    def kinds(self) -> set[str]:
        return {block.kind for block in self.blocks}


def _keyed(blocks: list[Block]) -> dict[str, Block]:
    keyed: dict[str, Block] = {}
    for block in blocks:
        address = ".".join(block.labels)
        if address in keyed:
            raise AssertionError(f"{address} declared twice")
        keyed[address] = block
    return keyed


def read_root(path: Path) -> Root:
    files = sorted(path.glob("*.tf"))
    if not files:
        raise AssertionError(f"{path} has no .tf file")
    return Root(path, [block for file in files for block in read_file(file)])


def parse_expression(text: str) -> Tree:
    """The expression tree of ``text``, as it would appear on the right of ``=``."""
    tree = _parse_tree(f"x = {text}\n")
    body = next(child for child in tree.children if isinstance(child, Tree))
    attributes, _ = _body(body, "<expression>")
    return attributes["x"]


# --- Regular expressions ---------------------------------------------------------

_POSIX_CLASSES = {
    "[:space:]": r"\s",
    "[:digit:]": r"\d",
    "[:alpha:]": "A-Za-z",
    "[:alnum:]": "A-Za-z0-9",
}


def re2_to_python(pattern: str) -> str:
    """Terraform's RE2 pattern as Python ``re``, for the constructs these roots use."""
    out: list[str] = []
    i = 0
    in_class = False
    while i < len(pattern):
        if not in_class and pattern.startswith("(?", i) and not pattern.startswith("(?:", i):
            raise Unsupported(f"regex flag group in {pattern!r}")
        if in_class:
            for name, replacement in _POSIX_CLASSES.items():
                if pattern.startswith(name, i):
                    out.append(replacement)
                    i += len(name)
                    break
            else:
                char = pattern[i]
                if char == "\\":
                    out.append(pattern[i : i + 2])
                    i += 2
                    continue
                if char == "]":
                    in_class = False
                out.append(char)
                i += 1
            continue
        char = pattern[i]
        if char == "\\":
            out.append(pattern[i : i + 2])
            i += 2
        elif char == "[":
            in_class = True
            out.append(char)
            i += 1
            if i < len(pattern) and pattern[i] == "^":
                out.append("^")
                i += 1
            if i < len(pattern) and pattern[i] == "]":
                out.append("\\]")
                i += 1
        elif char == "$":
            out.append(r"\Z")
            i += 1
        else:
            out.append(char)
            i += 1
    return "".join(out)


# --- Evaluation ------------------------------------------------------------------


class Lazy(Mapping[str, Any]):
    """``local.*``: each local evaluated on first use, in the full scope."""

    def __init__(self, trees: Mapping[str, Tree], evaluator: Callable[[], Evaluator]) -> None:
        self._trees = dict(trees)
        self._evaluator = evaluator
        self._cache: dict[str, Any] = {}
        self._active: set[str] = set()

    def __getitem__(self, name: str) -> Any:
        if name in self._cache:
            return self._cache[name]
        if name not in self._trees:
            raise HclError(f"no local {name}")
        if name in self._active:
            raise HclError(f"local {name} refers to itself")
        self._active.add(name)
        try:
            value = self._evaluator().evaluate(self._trees[name])
        finally:
            self._active.discard(name)
        self._cache[name] = value
        return value

    def __contains__(self, name: object) -> bool:
        return name in self._trees

    def __iter__(self) -> Iterator[str]:
        return iter(self._trees)

    def __len__(self) -> int:
        return len(self._trees)


def _tostring(value: Any) -> str:
    if isinstance(value, Ref):
        raise Unresolved(f"{value} is not known before apply")
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, str):
        return value
    raise HclError(f"cannot convert {type(value).__name__} to string")


def _known(*values: Any) -> None:
    for value in values:
        if isinstance(value, Ref):
            raise Unresolved(f"{value} is not known before apply")


def _number(value: Any) -> float | int:
    _known(value)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise HclError(f"a number is required, not {value!r}")
    return value


def _bool(value: Any) -> bool:
    _known(value)
    if not isinstance(value, bool):
        raise HclError(f"a bool is required, not {value!r}")
    return value


def _hcl_unescape(text: str) -> str:
    replacements = {"\\\\": "\\", '\\"': '"', "\\n": "\n", "\\r": "\r", "\\t": "\t"}
    out = []
    i = 0
    while i < len(text):
        pair = text[i : i + 2]
        if pair in replacements:
            out.append(replacements[pair])
            i += 2
        elif pair == "\\u":
            out.append(chr(int(text[i + 2 : i + 6], 16)))
            i += 6
        elif text.startswith("$${", i):
            out.append("${")
            i += 3
        elif text.startswith("%%{", i):
            out.append("%{")
            i += 3
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def render_template_text(text: str, variables: Mapping[str, Any]) -> str:
    """Terraform's ``templatefile`` for templates whose only syntax is ``${name}``.

    An escaped ``$${`` (Terraform's literal ``${``) is refused rather than
    rendered: the substitution below would read the ``${name}`` inside it as
    a placeholder and give ``$value`` where Terraform gives ``${name}``."""
    if "%{" in text:
        raise Unsupported("template directives")
    if "$${" in text:
        raise Unsupported("an escaped template sequence")

    def substitute(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in variables:
            raise HclError(f"template variable {name} is not set")
        return _tostring(variables[name])

    pattern = r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}"
    if "${" in re.sub(pattern, "", text):
        raise Unsupported("template interpolation that is not a bare name")
    return re.sub(pattern, substitute, text)


class Evaluator:
    """Evaluates expression trees in a scope (``var``, ``local``, ``path``, ``self``, …)."""

    def __init__(self, scope: Mapping[str, Any], *, module_path: Path | None = None) -> None:
        self.scope = dict(scope)
        self.module_path = module_path

    def child(self, **names: Any) -> Evaluator:
        evaluator = Evaluator({**self.scope, **names}, module_path=self.module_path)
        return evaluator

    def evaluate(self, tree: Tree | Token) -> Any:
        if isinstance(tree, Token):
            raise Unsupported(f"bare token {tree!r}")
        handler = getattr(self, f"_eval_{tree.data}", None)
        if handler is None:
            raise Unsupported(f"expression node {tree.data}")
        return handler(tree)

    @staticmethod
    def _trees(tree: Tree) -> list[Tree]:
        """The child trees that carry meaning: tokens, newlines and comments dropped."""
        return [
            child
            for child in tree.children
            if isinstance(child, Tree) and child.data != "new_line_or_comment"
        ]

    # -- terms
    def _eval_expr_term(self, tree: Tree) -> Any:
        parts = self._trees(tree)
        if len(parts) != 1:
            raise Unsupported(f"expr_term with {len(parts)} parts")
        return self.evaluate(parts[0])

    def _eval_identifier(self, tree: Tree) -> Any:
        name = str(tree.children[0])
        if name in self.scope:
            return self.scope[name]
        return Ref(name)

    def _eval_literal_value(self, tree: Tree) -> Any:
        text = str(tree.children[0])
        return {"true": True, "false": False, "null": None}[text]

    def _eval_int_lit(self, tree: Tree) -> int:
        return int(str(tree.children[0]))

    def _eval_float_lit(self, tree: Tree) -> float:
        return float(str(tree.children[0]))

    def _eval_string(self, tree: Tree) -> Any:
        pieces: list[Any] = []
        for part in self._trees(tree):
            if part.data != "string_part":
                raise Unsupported(f"string element {part.data}")
            inner = part.children[0]
            if isinstance(inner, Token):
                pieces.append(_hcl_unescape(str(inner)))
            elif inner.data == "interpolation":
                (expression,) = self._trees(inner)
                pieces.append(self.evaluate(expression))
            else:
                raise Unsupported(f"string part {inner.data}")
        if len(pieces) == 1 and not isinstance(pieces[0], str):
            return pieces[0]  # "${x}" is x itself
        return "".join(_tostring(piece) for piece in pieces)

    def _eval_tuple(self, tree: Tree) -> list[Any]:
        return [
            self.evaluate(part) for part in self._trees(tree) if part.data != "new_line_or_comment"
        ]

    def _eval_object(self, tree: Tree) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for element in self._trees(tree):
            if element.data == "new_line_or_comment":
                continue
            if element.data != "object_elem":
                raise Unsupported(f"object element {element.data}")
            key_tree, value_tree = self._trees(element)
            (key_expression,) = self._trees(key_tree)
            inner = self._trees(key_expression)
            if len(inner) == 1 and inner[0].data == "identifier":
                key = str(inner[0].children[0])
            else:
                key = _tostring(self.evaluate(key_expression))
            result[key] = self.evaluate(value_tree)
        return result

    def _eval_get_attr_expr_term(self, tree: Tree) -> Any:
        base_tree, attr_tree = self._trees(tree)
        base = self.evaluate(base_tree)
        name = _identifier(self._trees(attr_tree)[0])
        if isinstance(base, Ref):
            return Ref(f"{base.path}.{name}")
        if isinstance(base, Mapping):
            if name not in base:
                raise HclError(f"no attribute {name}")
            return base[name]
        raise HclError(f"cannot read .{name} of {type(base).__name__}")

    def _eval_index_expr_term(self, tree: Tree) -> Any:
        base_tree, index_tree = self._trees(tree)
        base = self.evaluate(base_tree)
        if index_tree.data != "braces_index":
            raise Unsupported(f"index form {index_tree.data}")
        (key_tree,) = self._trees(index_tree)
        key = self.evaluate(key_tree)
        if isinstance(base, Ref):
            return Ref(f"{base.path}[{_tostring(key)}]")
        _known(key)
        if isinstance(base, list):
            if not isinstance(key, int) or not 0 <= key < len(base):
                raise HclError(f"index {key!r} out of range")
            return base[key]
        if isinstance(base, Mapping):
            if key not in base:
                raise HclError(f"no key {key!r}")
            return base[key]
        raise HclError(f"cannot index {type(base).__name__}")

    def _eval_full_splat_expr_term(self, tree: Tree) -> Any:
        base_tree, splat = self._trees(tree)
        base = self.evaluate(base_tree)
        _known(base)
        if base is None:
            return []
        items = base if isinstance(base, list) else [base]
        names = []
        for step in self._trees(splat):
            if step.data != "get_attr":
                raise Unsupported(f"splat step {step.data}")
            names.append(_identifier(self._trees(step)[0]))
        result = []
        for item in items:
            for name in names:
                if not isinstance(item, Mapping) or name not in item:
                    raise HclError(f"no attribute {name}")
                item = item[name]
            result.append(item)
        return result

    # -- operators
    def _eval_unary_op(self, tree: Tree) -> Any:
        operator = next(str(child) for child in tree.children if isinstance(child, Token))
        (operand,) = self._trees(tree)
        value = self.evaluate(operand)
        if operator == "!":
            return not _bool(value)
        if operator == "-":
            return -_number(value)
        raise Unsupported(f"unary {operator}")

    def _eval_binary_op(self, tree: Tree) -> Any:
        parts = [part for part in self._trees(tree) if part.data != "new_line_or_comment"]
        left_tree, term = parts
        operator_tree, right_tree = self._trees(term)
        operator = str(operator_tree.children[0])
        left = self.evaluate(left_tree)
        right = self.evaluate(right_tree)
        if operator in ("==", "!="):
            _known(left, right)
            equal = _equal(left, right)
            return equal if operator == "==" else not equal
        if operator in ("&&", "||"):
            a, b = _bool(left), _bool(right)
            return (a and b) if operator == "&&" else (a or b)
        a, b = _number(left), _number(right)
        if operator == "<":
            return a < b
        if operator == "<=":
            return a <= b
        if operator == ">":
            return a > b
        if operator == ">=":
            return a >= b
        if operator == "+":
            return a + b
        if operator == "-":
            return a - b
        if operator == "*":
            return a * b
        if operator == "/":
            return a / b
        if operator == "%":
            return a % b
        raise Unsupported(f"binary {operator}")

    def _eval_conditional(self, tree: Tree) -> Any:
        condition, when_true, when_false = self._trees(tree)
        return self.evaluate(when_true if _bool(self.evaluate(condition)) else when_false)

    def _eval_for_tuple_expr(self, tree: Tree) -> list[Any]:
        parts = self._trees(tree)
        intro, value_tree = parts[0], parts[1]
        condition_tree = parts[2] if len(parts) > 2 else None
        names = [str(part.children[0]) for part in self._trees(intro) if part.data == "identifier"]
        (collection_tree,) = [part for part in self._trees(intro) if part.data != "identifier"]
        collection = self.evaluate(collection_tree)
        _known(collection)
        if isinstance(collection, Mapping):
            pairs = list(collection.items())
        elif isinstance(collection, list):
            pairs = list(enumerate(collection))
        else:
            raise HclError(f"cannot iterate over {type(collection).__name__}")
        result = []
        for key, item in pairs:
            bound = {names[-1]: item} if len(names) == 1 else {names[0]: key, names[1]: item}
            inner = self.child(**bound)
            if condition_tree is not None:
                (condition,) = self._trees(condition_tree)
                if not _bool(inner.evaluate(condition)):
                    continue
            result.append(inner.evaluate(value_tree))
        return result

    # -- functions
    def _eval_function_call(self, tree: Tree) -> Any:
        parts = self._trees(tree)
        name = _identifier(parts[0])
        arguments_nodes = [part for part in parts[1:] if part.data == "arguments"]
        if len(parts) - 1 != len(arguments_nodes) or len(arguments_nodes) > 1:
            raise Unsupported(f"call to {name} with {[part.data for part in parts[1:]]}")
        argument_trees = self._trees(arguments_nodes[0]) if arguments_nodes else []
        if name == "can":
            (argument,) = argument_trees
            try:
                self.evaluate(argument)
            except HclError:
                return False
            return True
        if name == "try":
            for argument in argument_trees:
                try:
                    return self.evaluate(argument)
                except HclError:
                    continue
            raise HclError("try: no argument could be evaluated")
        arguments = [self.evaluate(argument) for argument in argument_trees]
        function = FUNCTIONS.get(name)
        if function is None:
            if name == "templatefile":
                return self._templatefile(*arguments)
            raise Unsupported(f"function {name}")
        return function(*arguments)

    def _templatefile(self, path: Any, variables: Any) -> str:
        _known(path)
        if not isinstance(variables, Mapping):
            raise HclError("templatefile needs an object of variables")
        return render_template_text(Path(path).read_text(encoding="utf-8"), variables)


def _equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, int | float) and isinstance(right, int | float):
        return float(left) == float(right)
    if type(left) is not type(right) and not (left is None or right is None):
        return False
    return bool(left == right)


def _regex(pattern: Any, text: Any) -> Any:
    _known(pattern, text)
    if not isinstance(pattern, str) or not isinstance(text, str):
        raise HclError("regex needs two strings")
    match = re.search(re2_to_python(pattern), text)
    if match is None:
        raise HclError("pattern did not match")
    if match.groupdict():
        return match.groupdict()
    if match.groups():
        return list(match.groups())
    return match.group(0)


def _strings(*values: Any) -> None:
    _known(*values)
    for value in values:
        if not isinstance(value, str):
            raise HclError(f"a string is required, not {value!r}")


def _contains(collection: Any, value: Any) -> bool:
    _known(collection, value)
    if not isinstance(collection, list):
        raise HclError("contains needs a list")
    return any(_equal(item, value) for item in collection)


def _lookup(mapping: Any, key: Any, *default: Any) -> Any:
    _known(mapping, key)
    if not isinstance(mapping, Mapping):
        raise HclError("lookup needs a map")
    if key in mapping:
        return mapping[key]
    if default:
        return default[0]
    raise HclError(f"no key {key!r}")


def _one(collection: Any) -> Any:
    _known(collection)
    if not isinstance(collection, list | frozenset) or len(collection) > 1:
        raise HclError("one needs a list or set of at most one element")
    return next(iter(collection)) if collection else None


def _length(value: Any) -> int:
    _known(value)
    if not isinstance(value, str | list | frozenset | Mapping):
        raise HclError(f"length of {type(value).__name__}")
    return len(value)


def _tolist(value: Any) -> list[Any]:
    _known(value)
    if isinstance(value, list):
        return list(value)
    if isinstance(value, frozenset):
        return sorted(value, key=_tostring)
    raise HclError(f"tolist of {type(value).__name__}")


def _toset(value: Any) -> frozenset[Any]:
    """A set, as ``frozenset``: a set never equals a list, as in Terraform."""
    _known(value)
    if not isinstance(value, list | frozenset):
        raise HclError(f"toset of {type(value).__name__}")
    for item in value:
        _known(item)
        if not isinstance(item, str | int | float | bool):
            raise Unsupported("a set of non-primitive values")
    return frozenset(value)


def _keys(mapping: Any) -> list[str]:
    _known(mapping)
    if not isinstance(mapping, Mapping):
        raise HclError("keys needs a map")
    return sorted(mapping)


def _merge(*mappings: Any) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for mapping in mappings:
        _known(mapping)
        if not isinstance(mapping, Mapping):
            raise HclError("merge needs maps")
        merged.update(mapping)
    return merged


def _concat(*lists: Any) -> list[Any]:
    result: list[Any] = []
    for value in lists:
        _known(value)
        if not isinstance(value, list):
            raise HclError("concat needs lists")
        result.extend(value)
    return result


def _jsonencode(value: Any) -> str:
    def plain(item: Any) -> Any:
        _known(item)
        if isinstance(item, Mapping):
            return {key: plain(inner) for key, inner in item.items()}
        if isinstance(item, list):
            return [plain(inner) for inner in item]
        return item

    return json.dumps(plain(value), sort_keys=True, separators=(",", ":"))


def _jsondecode(text: Any) -> Any:
    _strings(text)
    try:
        return json.loads(text)
    except ValueError as error:
        raise HclError(f"invalid JSON: {error}") from None


def _floor(value: Any) -> int:
    return math.floor(_number(value))


FUNCTIONS: dict[str, Callable[..., Any]] = {
    "regex": _regex,
    "endswith": lambda s, suffix: (_strings(s, suffix), s.endswith(suffix))[1],
    "startswith": lambda s, prefix: (_strings(s, prefix), s.startswith(prefix))[1],
    "strcontains": lambda s, part: (_strings(s, part), part in s)[1],
    "length": _length,
    "tolist": _tolist,
    "toset": _toset,
    "keys": _keys,
    "alltrue": lambda values: all(_bool(value) for value in values),
    "anytrue": lambda values: any(_bool(value) for value in values),
    "floor": _floor,
    "contains": _contains,
    "lookup": _lookup,
    "one": _one,
    "merge": _merge,
    "concat": _concat,
    "join": lambda separator, values: (
        _strings(separator),
        separator.join(_tostring(v) for v in values),
    )[1],
    "tostring": _tostring,
    "trimprefix": lambda s, prefix: (_strings(s, prefix), s.removeprefix(prefix))[1],
    "trimsuffix": lambda s, suffix: (_strings(s, suffix), s.removesuffix(suffix))[1],
    "jsonencode": _jsonencode,
    "jsondecode": _jsondecode,
}


def evaluate(tree: Tree, **scope: Any) -> Any:
    """Evaluate one expression tree with the names given (``var=…``, ``local=…``, …)."""
    return Evaluator(scope).evaluate(tree)


def root_evaluator(root: Root, variables: Mapping[str, Any], **extra: Any) -> Evaluator:
    """An evaluator for a root: ``var`` from ``variables`` over the declared
    defaults, ``local`` lazily from the root's locals, ``path.module``."""
    values: dict[str, Any] = {}
    for name, block in root.variables.items():
        if "default" in block.attributes:
            values[name] = evaluate(block.attributes["default"])
    unknown = set(variables) - set(root.variables)
    if unknown:
        raise AssertionError(f"not variables of {root.path.name}: {sorted(unknown)}")
    values.update(variables)
    holder: dict[str, Evaluator] = {}
    local = Lazy(root.locals, lambda: holder["evaluator"])
    evaluator = Evaluator(
        {"var": values, "local": local, "path": {"module": str(root.path)}, **extra},
        module_path=root.path,
    )
    holder["evaluator"] = evaluator
    return evaluator


def validation_passes(root: Root, name: str, value: Any, **others: Any) -> bool:
    """Whether every ``validation`` block of variable ``name`` accepts ``value``.

    ``others`` supplies the other variables a condition refers to. A
    condition that errors counts as a failure, as it does in Terraform.
    """
    block = root.variables[name]
    validations = block.children("validation")
    if not validations:
        raise AssertionError(f"variable {name} has no validation")
    evaluator = root_evaluator(root, {name: value, **others})
    for validation in validations:
        try:
            if evaluator.evaluate(validation.attributes["condition"]) is not True:
                return False
        except HclError:
            return False
    return True
