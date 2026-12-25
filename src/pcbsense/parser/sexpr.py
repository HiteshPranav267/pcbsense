"""A small reader for S-expressions, the nested-bracket text KiCad files use.

    (segment (width 0.25) (net "VCC"))

becomes

    ["segment", ["width", "0.25"], ["net", Quoted("VCC")]]

Every value stays a string. Quoted text gets its own type because KiCad uses the
quotes to tell a net *name* from a net *number*: (net "1") and (net 1) differ.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

Node = list  # a list whose items are str or Node; the first item is normally the keyword


class SExprError(ValueError):
    """The text is not a complete S-expression."""


class Quoted(str):
    """A string that had double quotes in the file."""

    __slots__ = ()


_TOKEN = re.compile(r'\s*(?:([()])|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.DOTALL)
_ESCAPE = re.compile(r"\\(.)", re.DOTALL)
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t"}


def _unescape(text: str) -> str:
    if "\\" not in text:
        return text
    return _ESCAPE.sub(lambda m: _ESCAPES.get(m.group(1), m.group(1)), text)


def parse(text: str) -> Node:
    """Parse one top-level S-expression.

    Uses an explicit stack, not recursion, so nesting depth is not limited by Python.
    """
    root: Node | None = None
    stack: list[Node] = []
    position = 0
    end = len(text.rstrip())
    match = _TOKEN.match
    while position < end:
        token = match(text, position)
        if token is None:
            raise SExprError(f"unexpected text at character {position}")
        position = token.end()
        bracket, quoted, bare = token.groups()
        if root is not None and not stack:
            raise SExprError(f"extra text after the end of the file at character {token.start()}")
        if bracket == "(":
            node: Node = []
            if stack:
                stack[-1].append(node)
            else:
                root = node
            stack.append(node)
        elif not stack:
            raise SExprError("the file does not start with '('")
        elif bracket == ")":
            stack.pop()
        elif bare is not None:
            stack[-1].append(bare)
        else:
            stack[-1].append(Quoted(_unescape(quoted)))
    if root is None:
        raise SExprError("the file is empty")
    if stack:
        raise SExprError(f"the file ends early: {len(stack)} bracket(s) never close")
    return root


def children(node: Node, name: str) -> Iterator[Node]:
    """Yield the direct child lists that start with `name`."""
    for item in node:
        if type(item) is list and item and item[0] == name:
            yield item


def child(node: Node, name: str) -> Node | None:
    return next(children(node, name), None)


def value(node: Node, name: str, default: str | None = None) -> str | None:
    """Return the first value of a child: value(["via", ["size", "0.6"]], "size") -> "0.6"."""
    found = child(node, name)
    if found is None or len(found) < 2 or type(found[1]) is list:
        return default
    return found[1]


def number(node: Node, name: str, default: float | None = None) -> float | None:
    text = value(node, name)
    if text is None:
        return default
    try:
        return float(text)
    except ValueError:
        return default
