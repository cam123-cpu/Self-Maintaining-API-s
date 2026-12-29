"""The structure of a program: a flat list of statements, and a tree for the code inside one of them.

`narrow` compares two of these. Reading is deliberately coarse. If two statements are read as one, or a block
as an object, the rule sees more code as one piece, and it then refuses more and not less.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from sma.safety.tokens import Source, Token, is_word, pairs, takes_brackets

Key = tuple[object, ...]  # equal for two pieces of code that are written the same, apart from white space

_PY_HEADERS = frozenset(
    "if elif else for while with try except finally def class async match case".split()
)  # statements that end in a colon and hold others
_JS_CONDITIONS = frozenset("if while for with switch catch".split())
_JS_PREFIXES = frozenset("else do try finally".split())
_JS_DECLARATIONS = frozenset("function class export async interface enum namespace abstract declare".split())
# Words that are followed by more of the same statement, on the next line too.
_JS_CONTINUES = frozenset(
    "new typeof await const let var export import from as extends implements default delete void in of"
    " instanceof case async type interface enum function class declare readonly satisfies keyof is".split()
)
_JS_JOINS = frozenset("in instanceof of as satisfies extends implements is from".split())
_LITERAL_WORDS = frozenset({"None", "True", "False", "this", "super"})
# A line break right after one of these ends the statement, or changes what it means.
_JS_RESTRICTED = frozenset({"return", "throw", "break", "continue", "yield", "async"})
# After these a line break can turn one class member or declaration into two.
_JS_MODIFIERS = frozenset(
    "static get set readonly declare abstract private public protected accessor type namespace module".split()
)


@dataclass
class Statement:
    """One statement without the blocks inside it, or the head of a compound one such as `if x:`."""

    tokens: list[Token]
    depth: int
    broken: int = 0  # line breaks inside that mean something in JavaScript
    # From the first to the last character, with the blocks inside.
    start: int = field(init=False)
    end: int = field(init=False)
    key: Key = field(init=False)

    def __post_init__(self) -> None:
        self.start, self.end = self.tokens[0].at, self.tokens[-1].end
        self.key = (self.depth, self.broken, *map(_key, self.tokens))

    @property
    def word(self) -> str:
        """What it starts with, such as `if`. Empty for a string or number."""
        return self.tokens[0].text if self.tokens[0].kind in ("name", "op") else ""

    @property
    def line(self) -> int:
        return self.tokens[0].line


def _key(token: Token) -> tuple[str, str, str]:
    return token.kind, token.text, token.raw


def statements(source: Source) -> list[Statement]:
    """Every statement in order. With the depth of each, the list says all about the structure."""
    return _python(source.tokens) if source.python else _Script(source.tokens).read()


# --- Python ---


def _python(tokens: list[Token]) -> list[Statement]:
    found: list[Statement] = []
    partner = pairs(tokens)
    index, inline = 0, 0
    while index < len(tokens):
        end = until(tokens, partner, index, ";")
        depth = tokens[index].depth + inline
        colon = _header_end(tokens, partner, index, end)
        if colon:
            found.append(Statement(tokens[index:colon], depth))
            index = colon
            # `if x: y` has its block on the same line; otherwise the depth of the next line says it.
            if index < end:
                inline += 1
                continue
        elif index < end:
            found.append(Statement(tokens[index:end], depth))
        if end >= len(tokens) or tokens[end].raw != ";":
            inline = 0
        index = end + 1
    return found


def until(tokens: Sequence[Token], partner: Mapping[int, int], start: int, text: str) -> int:
    """The next place of an operator outside brackets, or the end."""
    index = start
    while index < len(tokens):
        if tokens[index].kind == "op" and tokens[index].text == text:
            return index
        index = partner.get(index, index) + 1
    return index


def _header_end(tokens: list[Token], partner: dict[int, int], start: int, end: int) -> int:
    """The place after the colon of a compound statement, or 0."""
    first = tokens[start]
    if first.kind != "name" or first.text not in _PY_HEADERS:
        return 0
    lambdas, index = 0, start
    while index < end:
        text = tokens[index].text if tokens[index].kind != "string" else ""
        lambdas += text == "lambda"
        if text == ":":
            if not lambdas:
                break
            lambdas -= 1
        index = partner.get(index, index) + 1
    if index >= end:
        return 0
    # `match` and `case` are also ordinary names.
    if first.text in ("match", "case") and (index == start + 1 or tokens[start + 1].text in ("=", ".", ",")):
        return 0
    return index + 1


# --- JavaScript and TypeScript ---


class _Script:
    def __init__(self, tokens: list[Token]) -> None:
        self.tokens = tokens
        self.partner = pairs(tokens)
        self.found: list[Statement] = []

    def read(self) -> list[Statement]:
        self._block(0, len(self.tokens), 0)
        return self.found

    def _text(self, index: int) -> str:
        inside = 0 <= index < len(self.tokens) and self.tokens[index].kind in ("op", "name")
        return self.tokens[index].text if inside else ""

    def _emit(self, tokens: list[Token], depth: int) -> None:
        broken = sum(
            first.kind == "name"
            and second.line > first.line
            and (first.text in _JS_RESTRICTED | _JS_MODIFIERS or second.raw == "[")
            for first, second in zip(tokens, tokens[1:], strict=False)
        )
        self.found.append(Statement(tokens, depth, broken))

    def _block(self, index: int, stop: int, depth: int) -> None:
        while index < stop:
            index = self._statement(index, stop, depth)

    def _braces(self, index: int, depth: int) -> int:
        """A block, with a mark so that code cannot move from one block to the next unseen."""
        self._emit([self.tokens[index]], depth)
        self._block(index + 1, self.partner[index], depth + 1)
        return self.partner[index] + 1

    def _statement(self, index: int, stop: int, depth: int) -> int:
        text = self._text(index)
        if text == "{":
            return self._braces(index, depth)
        if text == ";":
            self._emit([self.tokens[index]], depth)
            return index + 1
        bracket = index + 1 + (text == "for" and self._text(index + 1) == "await")
        body = 0
        if text in _JS_CONDITIONS and self._text(bracket) == "(":
            body = self.partner[bracket] + 1
        elif text in _JS_PREFIXES or (text == "catch" and self._text(index + 1) == "{"):
            body = index + 1
        if body and self._text(index - 1) != ".":
            self._emit(self.tokens[index:body], depth)
            return self._statement(body, stop, depth + 1) if body < stop else body
        if text in ("case", "default"):
            colon = until(self.tokens, self.partner, index, ":")
            if colon < stop:
                self._emit(self.tokens[index : colon + 1], depth)
                return colon + 1
        return self._simple(index, stop, depth)

    def _simple(self, start: int, stop: int, depth: int) -> int:
        own: list[Token] = []
        blocks: list[int] = []
        waiting: list[int] = []  # ends of the open brackets
        declares = self._text(start) in _JS_DECLARATIONS
        index, after_block = start, False
        while index < stop:
            text = self._text(index)
            if not waiting:
                if text == ";" or (index > start and self._ends(index, after_block, declares)):
                    break
            after_block = False
            if waiting and waiting[-1] == index:
                waiting.pop()
            elif text == "{" and self._is_block(index):
                own += [self.tokens[index], self.tokens[self.partner[index]]]
                blocks.append(index)
                index, after_block = self.partner[index] + 1, True
                continue
            elif index in self.partner:
                waiting.append(self.partner[index])
            own.append(self.tokens[index])
            index += 1
        self._emit(own, depth)
        for block in blocks:
            self._braces(block, depth + 1)
        return index + (self._text(index) == ";" and index < stop)

    def _is_block(self, index: int) -> bool:
        """`{` after a value or a type starts code. After an operator or a keyword it is an object."""
        if index == 0:
            return True
        before = self.tokens[index - 1]
        if before.kind == "op":
            return before.text in (")", "=>", "]", "}", ">")
        return before.kind == "name" and (
            not is_word(before, False) or before.text in ("void", "this", "class")
        )

    def _ends(self, index: int, after_block: bool, declares: bool) -> bool:
        """Does the statement end before this token, without a semicolon?"""
        before, token = self.tokens[index - 1], self.tokens[index]
        new_line = token.line > before.line
        if after_block and (declares or new_line):
            return token.kind != "op" or declares or token.text not in (".", ",", ")", "]", "(", "[", "=")
        restricted = before.kind == "name" and before.text in _JS_RESTRICTED
        if new_line and restricted and self._text(index - 2) != ".":
            return True
        if not new_line:
            return after_block and token.kind == "name" and token.text not in _JS_JOINS
        if before.kind == "op" and before.text not in (")", "]", "}", "++", "--"):
            return False
        if before.kind == "name" and before.text in _JS_CONTINUES:
            return False
        if token.kind == "op":
            return token.text in ("++", "--", "!", "~", "@", "}")
        return token.kind != "name" or token.text not in _JS_JOINS


# --- Inside a statement ---


@dataclass(frozen=True)
class Group:
    """`( )`, `[ ]` or `{ }` with the parts between its commas."""

    open: str
    raw: str
    entries: tuple[Entry, ...]
    is_tuple: bool = False  # Python: `(x,)` is not `(x)`
    start: int = field(default=0, compare=False)  # characters in the file
    end: int = field(default=0, compare=False)

    @property
    def key(self) -> Key:
        return (self.open, self.raw, self.is_tuple, *(entry.key for entry in self.entries))


@dataclass(frozen=True)
class Entry:
    """One argument, list item or object member. The label is a written-out key or the name of an option."""

    label: str | None
    items: Items

    @property
    def key(self) -> Key:
        return (self.label, key_of(self.items))


Part = Token | Group


@dataclass(frozen=True)
class Chain:
    """A value and what is done with it: `a.b["c"](d)` is `a`, `.b`, `["c"]`, `(d)`."""

    parts: tuple[Part, ...]
    start: int
    end: int

    @property
    def key(self) -> Key:
        return tuple(part.key if isinstance(part, Group) else _key(part) for part in self.parts)


Item = Token | Chain  # a token here is an operator or a keyword
Items = tuple[Item, ...]


def key_of(items: Items) -> Key:
    return tuple(item.key if isinstance(item, Chain) else _key(item) for item in items)


class Tree:
    """Reads the tokens of one statement. A name in `inline` is replaced by the value it stands for."""

    def __init__(self, python: bool, inline: Mapping[str, Items] | None = None) -> None:
        self.python = python
        self.inline = inline or {}
        self.used: set[str] = set()

    def items(self, tokens: Sequence[Token]) -> Items:
        partner = pairs(tokens)
        found: list[Item] = []
        index = 0
        while index < len(tokens):
            token = tokens[index]
            opens = token.kind == "op" and index in partner
            word = is_word(token, self.python) and token.text not in _LITERAL_WORDS
            if not opens and (token.kind == "op" or (token.kind == "name" and word)):
                found.append(token)
                index += 1
                continue
            start = index
            parts: list[Part] = []
            if opens:
                parts.append(self._group(tokens, index, partner[index], False))
                index = partner[index] + 1
            else:
                parts += self._inlined(token)
                index += 1
            index = self._links(tokens, partner, index, parts)
            found.append(Chain(tuple(parts), tokens[start].at, tokens[index - 1].end))
        return tuple(found)

    def _inlined(self, token: Token) -> tuple[Part, ...]:
        if token.kind != "name" or token.text not in self.inline:
            return (token,)
        self.used.add(token.text)
        value = self.inline[token.text]
        if len(value) == 1 and isinstance(value[0], Chain):
            return value[0].parts
        return (Group("(", "(", (Entry(None, value),)),)

    def _links(
        self, tokens: Sequence[Token], partner: Mapping[int, int], index: int, parts: list[Part]
    ) -> int:
        while index < len(tokens) and tokens[index].kind == "op":
            text = tokens[index].text
            # After a member it is a call or an index, also when the member is named like a keyword.
            links = len(parts) > 1 or takes_brackets(tokens[index - 1], self.python)
            if text == "." and index + 1 < len(tokens) and tokens[index + 1].kind == "name":
                name = tokens[index + 1]
                parts.append(Token("name", name.text, name.line, tokens[index].raw + name.raw, name.at))
                index += 2
            elif text in ("(", "[") and index in partner and links:
                parts.append(self._group(tokens, index, partner[index], text == "("))
                index = partner[index] + 1
            else:
                break
        return index

    def _group(self, tokens: Sequence[Token], start: int, stop: int, is_call: bool) -> Group:
        partner = pairs(tokens[start + 1 : stop])
        inside = tokens[start + 1 : stop]
        entries, index = [], 0
        while index < len(inside):
            end = until(inside, partner, index, ",")
            entries.append(self._entry(inside[index:end], tokens[start].text, is_call))
            index = end + 1
        opener = tokens[start]
        is_tuple = self.python and opener.text == "(" and not is_call and index == len(inside) > 0
        return Group(opener.text, opener.raw, tuple(entries), is_tuple, opener.at, tokens[stop].end)

    def _entry(self, tokens: Sequence[Token], opener: str, is_call: bool) -> Entry:
        first = tokens[0] if tokens else None
        second = tokens[1].text if len(tokens) > 1 and tokens[1].kind == "op" else ""
        if first is not None and opener == "{":
            quoted = first.kind == "string" and first.raw[:1] in ("'", '"')
            named = quoted or (not self.python and first.kind in ("name", "number"))
            if named and second == ":":
                return Entry(first.text, self.items(tokens[2:]))
            if not self.python and first.kind == "name" and len(tokens) == 1:
                return Entry(first.text, self.items(tokens))  # `{ amount }` is `{ amount: amount }`
        if first is not None and is_call and self.python and first.kind == "name" and second == "=":
            return Entry(first.text, self.items(tokens[2:]))
        return Entry(None, self.items(tokens))
