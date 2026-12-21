"""A small arithmetic grammar for formulas a declaration states, such as Re = U * D / nu.

JSON-LD carries a formula as text and cannot run it. This module is the one place
that text becomes something code can check and evaluate, so a group a reviewer
declares (a dimensionless number built from declared variables) is read the same
way by every consumer. Python's ``eval`` is never called, and nothing outside the
grammar below is accepted.

Grammar (EBNF)::

    expression = term , { ( "+" | "-" ) , term } ;
    term       = unary , { ( "*" | "/" ) , unary } ;
    unary      = ( "+" | "-" ) , unary | power ;
    power      = atom , [ ( "^" | "**" ) , unary ] ;          (* right-associative *)
    atom       = number | name | function , "(" , expression , ")" | "(" , expression , ")" ;
    number     = digits , [ "." , digits ] , [ ( "e" | "E" ) , [ "+" | "-" ] , digits ]
               | "." , digits , [ exponent ] ;
    name       = letter_or_underscore , { letter_or_underscore | digit } ;
    function   = "sqrt" | "log" | "log10" | "exp" | "abs" ;

``log`` is the natural logarithm. A name that is also a function name is read as
the function only when an opening parenthesis follows it.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

FUNCTIONS = {"sqrt": math.sqrt, "log": math.log, "log10": math.log10, "exp": math.exp, "abs": abs}
MAX_LENGTH = 500
NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")

_TOKEN = re.compile(r"""
    (?P<ws>\s+)
  | (?P<number>(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op>\*\*|[-+*/^()])
""", re.VERBOSE)


class ExpressionError(ValueError):
    """The text is not in the grammar, or cannot be evaluated with the values given."""


@dataclass(frozen=True)
class Num:
    value: float


@dataclass(frozen=True)
class Name:
    id: str


@dataclass(frozen=True)
class Unary:
    op: str
    operand: object


@dataclass(frozen=True)
class Binary:
    op: str
    left: object
    right: object


@dataclass(frozen=True)
class Call:
    func: str
    arg: object


def _tokens(text: str) -> list[tuple[str, str, int]]:
    out, pos = [], 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            raise ExpressionError(f"unexpected character {text[pos]!r} at position {pos}")
        kind = m.lastgroup
        if kind != "ws":
            out.append((kind, m.group(), pos))
        pos = m.end()
    return out


class _Parser:
    def __init__(self, text: str):
        self.text = text
        self.toks = _tokens(text)
        self.i = 0

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None, len(self.text))

    def take(self, value=None):
        kind, tok, pos = self.peek()
        if kind is None:
            raise ExpressionError("expression ends too early")
        if value is not None and tok != value:
            raise ExpressionError(f"expected {value!r} at position {pos}, found {tok!r}")
        self.i += 1
        return kind, tok, pos

    def expression(self):
        node = self.term()
        while self.peek()[1] in ("+", "-"):
            op = self.take()[1]
            node = Binary(op, node, self.term())
        return node

    def term(self):
        node = self.unary()
        while self.peek()[1] in ("*", "/"):
            op = self.take()[1]
            node = Binary(op, node, self.unary())
        return node

    def unary(self):
        if self.peek()[1] in ("+", "-"):
            op = self.take()[1]
            return Unary(op, self.unary())
        return self.power()

    def power(self):
        base = self.atom()
        if self.peek()[1] in ("^", "**"):
            self.take()
            return Binary("^", base, self.unary())
        return base

    def atom(self):
        kind, tok, pos = self.peek()
        if kind == "number":
            self.take()
            return Num(float(tok))
        if kind == "name":
            self.take()
            if self.peek()[1] == "(":
                if tok not in FUNCTIONS:
                    raise ExpressionError(
                        f"{tok!r} at position {pos} is not a function the grammar allows "
                        f"({', '.join(sorted(FUNCTIONS))})")
                self.take("(")
                arg = self.expression()
                self.take(")")
                return Call(tok, arg)
            return Name(tok)
        if tok == "(":
            self.take()
            node = self.expression()
            self.take(")")
            return node
        if kind is None:
            raise ExpressionError("expression ends too early")
        raise ExpressionError(f"unexpected {tok!r} at position {pos}")


def parse(text: str):
    """Parse ``text`` into a tree, or raise :class:`ExpressionError` saying where it failed."""
    if not isinstance(text, str) or not text.strip():
        raise ExpressionError("expression is empty")
    if len(text) > MAX_LENGTH:
        raise ExpressionError(f"expression longer than {MAX_LENGTH} characters")
    p = _Parser(text)
    node = p.expression()
    kind, tok, pos = p.peek()
    if kind is not None:
        raise ExpressionError(f"unexpected {tok!r} at position {pos}")
    return node


def names(node) -> list[str]:
    """The variable names a parsed formula reads, in first-use order, without repeats."""
    out: list[str] = []

    def walk(n):
        if isinstance(n, Name):
            if n.id not in out:
                out.append(n.id)
        elif isinstance(n, Unary):
            walk(n.operand)
        elif isinstance(n, Binary):
            walk(n.left)
            walk(n.right)
        elif isinstance(n, Call):
            walk(n.arg)

    walk(node)
    return out


def evaluate(node, values: dict) -> float:
    """Evaluate a parsed formula with ``values`` for its names. A missing name is an error, not zero."""
    if isinstance(node, str):
        node = parse(node)

    def ev(n):
        if isinstance(n, Num):
            return n.value
        if isinstance(n, Name):
            if n.id not in values:
                raise ExpressionError(f"no value given for {n.id!r}")
            v = values[n.id]
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise ExpressionError(f"value of {n.id!r} is not a number: {v!r}")
            return float(v)
        if isinstance(n, Unary):
            v = ev(n.operand)
            return -v if n.op == "-" else v
        if isinstance(n, Call):
            try:
                return float(FUNCTIONS[n.func](ev(n.arg)))
            except (ValueError, OverflowError) as exc:
                raise ExpressionError(f"{n.func} failed: {exc}") from exc
        if isinstance(n, Binary):
            a, b = ev(n.left), ev(n.right)
            try:
                if n.op == "+":
                    return a + b
                if n.op == "-":
                    return a - b
                if n.op == "*":
                    return a * b
                if n.op == "/":
                    return a / b
                return float(a ** b)
            except (ZeroDivisionError, OverflowError) as exc:
                raise ExpressionError(f"{n.op} failed: {exc}") from exc
        raise ExpressionError(f"not a formula node: {n!r}")

    return ev(node)


def canonical(node) -> str:
    """One spelling per formula, fully parenthesized, so two formulas can be compared as text."""
    if isinstance(node, str):
        node = parse(node)
    if isinstance(node, Num):
        return repr(node.value)
    if isinstance(node, Name):
        return node.id
    if isinstance(node, Unary):
        return f"({node.op}{canonical(node.operand)})"
    if isinstance(node, Call):
        return f"{node.func}({canonical(node.arg)})"
    return f"({canonical(node.left)} {node.op} {canonical(node.right)})"
