"""A reader for the subset of YAML the repository's workflow files use.

The offline suite has no YAML library (``tests/`` must pass with only the
``dev`` extra, and none is declared), and a workflow read as text is a
workflow read wrongly: a comment looks like a key, an indented line looks
like a step. This module parses the block style GitHub workflow files are
written in — mappings, sequences of mappings or scalars, ``|`` block scalars,
plain, single- and double-quoted scalars, ``{}``/``[]`` and flow lists of
plain scalars, full-line and trailing comments — and **refuses everything
else** (anchors, aliases, tags, ``>`` folding, multi-document streams, flow
mappings with content, a key repeated in one mapping) with :class:`YamlError`,
so a construct it does not model fails the tests instead of being misread.

Scalars stay strings, as GitHub reads expressions; ``true``/``false`` are the
two exceptions, read as booleans, because ``persist-credentials: false`` and
``default: false`` are judged as such.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


class YamlError(ValueError):
    """Text outside the subset this reader models, or not YAML at all."""


@dataclass
class _Line:
    number: int
    indent: int
    text: str  # without indentation and without a trailing comment


_REFUSED_START = ("&", "*", "!", ">", "%", "@", "`")
_KEY = re.compile(
    r"""^(?P<key>"[^"]*"|'[^']*'|[^\s"'#:{}\[\],&*!|>%@`-][^:#]*?|-[^\s:#][^:#]*?)\s*:(?:\s+|$)"""
)


def _strip_comment(text: str) -> str:
    """``text`` without a trailing ``# comment``. A quote opens a quoted
    scalar only where a value starts (after ``- `` or ``key: ``); inside a
    plain scalar an apostrophe is just a character."""
    start = 0
    while text.startswith("- ", start):
        start += 2
    match = _KEY.match(text[start:] + (" " if text.endswith(":") else ""))
    if match is not None:
        start += min(match.end(), len(text) - start)
    head, value = text[:start], text[start:]
    if value[:1] in {'"', "'"}:
        quote = value[0]
        index = 1
        while True:
            index = value.find(quote, index)
            if index < 0:
                raise YamlError(f"unterminated quote in {text!r}")
            if quote == "'" and value[index + 1 : index + 2] == "'":
                index += 2
                continue
            break
        tail = value[index + 1 :]
        cut = re.search(r"(^|\s)#", tail)
        return (head + value[: index + 1] + (tail[: cut.start()] if cut else tail)).rstrip()
    cut = re.search(r"(^|\s)#", value)
    return (head + (value[: cut.start()] if cut else value)).rstrip()


def scalar(text: str) -> Any:
    """One scalar in the subset."""
    text = text.strip()
    if text == "":
        return None
    if text.startswith(_REFUSED_START):
        raise YamlError(f"construct outside the subset: {text!r}")
    if text in {"true", "false"}:
        return text == "true"
    if text == "{}":
        return {}
    if text == "[]":
        return []
    if text.startswith("{"):
        raise YamlError(f"a flow mapping with content: {text!r}")
    if text.startswith("["):
        if not text.endswith("]"):
            raise YamlError(f"an unterminated flow list: {text!r}")
        items = [item.strip() for item in text[1:-1].split(",")]
        if any(not item or item[0] in "[{" for item in items):
            raise YamlError(f"a flow list this reader does not model: {text!r}")
        return [scalar(item) for item in items]
    if text[0] == '"':
        if len(text) < 2 or text[-1] != '"':
            raise YamlError(f"bad double-quoted scalar: {text!r}")
        inner = text[1:-1]
        if "\\" in inner:
            raise YamlError(f"an escape in a double-quoted scalar: {text!r}")
        return inner
    if text[0] == "'":
        if len(text) < 2 or text[-1] != "'":
            raise YamlError(f"bad single-quoted scalar: {text!r}")
        return text[1:-1].replace("''", "'")
    if ": " in text or text.endswith(":"):
        raise YamlError(f"a mapping where a scalar was expected: {text!r}")
    return text


def load(source: str) -> Any:
    """The document in ``source``; raises :class:`YamlError` outside the subset."""
    if re.search(r"^(---|\.\.\.)\s*$", source, flags=re.MULTILINE):
        raise YamlError("a document marker")
    raw_lines = source.split("\n")
    if "\t" in source:
        raise YamlError("a tab character")

    def content(index: int) -> _Line | None:
        raw = raw_lines[index]
        stripped = raw.lstrip(" ")
        if not stripped or stripped.startswith("#"):
            return None
        return _Line(index + 1, len(raw) - len(stripped), _strip_comment(stripped))

    def next_content(start: int) -> int:
        index = start
        while index < len(raw_lines) and content(index) is None:
            index += 1
        return index

    def block_scalar(start: int, parent_indent: int) -> tuple[str, int]:
        index = start
        body: list[str] = []
        indent: int | None = None
        while index < len(raw_lines):
            raw = raw_lines[index]
            if raw.strip() == "":
                body.append("")
                index += 1
                continue
            current = len(raw) - len(raw.lstrip(" "))
            if current <= parent_indent:
                break
            if indent is None:
                indent = current
            if current < indent:
                raise YamlError(f"line {index + 1}: block scalar indentation decreased")
            body.append(raw[indent:])
            index += 1
        while body and body[-1] == "":
            body.pop()
        return ("\n".join(body) + "\n") if body else "", index

    def value_after(rest: str, line: _Line, index: int) -> tuple[Any, int]:
        """The value of a key whose text after ``:`` is ``rest``."""
        if rest in {"|", "|-"}:
            text, index = block_scalar(index + 1, line.indent)
            return (text.rstrip("\n") if rest == "|-" else text), index
        if rest.startswith(("|", ">")):
            raise YamlError(f"line {line.number}: block scalar style {rest!r}")
        if rest:
            return scalar(rest), index + 1
        following = next_content(index + 1)
        if following >= len(raw_lines):
            return None, following
        child = content(following)
        assert child is not None
        if child.indent > line.indent or (
            child.indent == line.indent and child.text.startswith("- ")
        ):
            return node(following, child.indent)
        return None, index + 1

    def mapping(index: int, indent: int) -> tuple[dict[str, Any], int]:
        result: dict[str, Any] = {}
        while True:
            index = next_content(index)
            if index >= len(raw_lines):
                return result, index
            line = content(index)
            assert line is not None
            if line.indent < indent:
                return result, index
            if line.indent > indent:
                raise YamlError(f"line {line.number}: unexpected indentation")
            if line.text.startswith("- "):
                return result, index
            match = _KEY.match(line.text + (" " if line.text.endswith(":") else ""))
            if match is None:
                raise YamlError(f"line {line.number}: not a key: {line.text!r}")
            key = match.group("key")
            if key[0] in "\"'":
                key = key[1:-1]
            if key in result:
                raise YamlError(f"line {line.number}: key {key!r} repeated")
            rest = line.text[match.end() :].strip() if match.end() <= len(line.text) else ""
            value, index = value_after(rest, line, index)
            result[key] = value

    def sequence(index: int, indent: int) -> tuple[list[Any], int]:
        result: list[Any] = []
        while True:
            index = next_content(index)
            if index >= len(raw_lines):
                return result, index
            line = content(index)
            assert line is not None
            if line.indent < indent or not (line.text.startswith("- ") or line.text == "-"):
                if line.indent > indent:
                    raise YamlError(f"line {line.number}: unexpected indentation")
                return result, index
            if line.indent > indent:
                raise YamlError(f"line {line.number}: unexpected indentation")
            item = line.text[2:] if line.text.startswith("- ") else ""
            item_indent = line.indent + 2
            if _KEY.match(item + (" " if item.endswith(":") else "")) and not item.startswith(
                ("'", '"')
            ):
                # "- key: value" opens a mapping whose keys sit at item_indent
                raw_lines[index] = " " * item_indent + raw_lines[index][item_indent:]
                value, index = mapping(index, item_indent)
            else:
                if item.startswith(("|", ">")):
                    raise YamlError(f"line {line.number}: a block scalar as a list item")
                value, index = scalar(item), index + 1
            result.append(value)

    def node(index: int, indent: int) -> tuple[Any, int]:
        line = content(index)
        assert line is not None
        if line.text.startswith("- ") or line.text == "-":
            return sequence(index, indent)
        return mapping(index, indent)

    position = next_content(0)
    if position >= len(raw_lines):
        raise YamlError("an empty document")
    first = content(position)
    assert first is not None
    if first.indent != 0:
        raise YamlError("the document does not start at column 0")
    document, position = node(position, 0)
    position = next_content(position)
    if position < len(raw_lines):
        raise YamlError(f"line {position + 1}: text after the document")
    return document
