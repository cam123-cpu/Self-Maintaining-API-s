"""Read Python and JavaScript as tokens, so the gate judges what a program says and not how it is written.

Line continuations, comments, string prefixes, escapes and joined string literals all disappear here. A text
that cannot be read with certainty raises `Unclear`, and the gate then refuses the edit.
"""

import io
import keyword
import re
import tokenize
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

Kind = Literal["name", "string", "number", "op"]


class Unclear(Exception):
    """The text is not valid code, or could be read in two ways."""


@dataclass(frozen=True, slots=True)
class Comment:
    text: str
    at: int  # index of the first character in the file


@dataclass(frozen=True, slots=True)
class Token:
    kind: Kind
    text: str  # for a string: its value, without quotes and escapes
    line: int = 0
    # How and where it is written. Two spellings of the same token are equal, so these do not count.
    raw: str = field(default="", compare=False)
    at: int = field(default=0, compare=False)  # index of the first character in the file
    depth: int = field(default=0, compare=False)  # Python: how many blocks are around it

    @property
    def end(self) -> int:
        return self.at + len(self.raw)

    def shown(self) -> str:
        return f'"{self.text}"' if self.kind == "string" else self.text


_JS_WORDS = frozenset(
    "break case catch class const continue default delete do else export extends finally for from function if"
    " import in instanceof let new of return static super switch this throw try typeof var void while yield"
    " async await enum implements interface as is type declare readonly satisfies keyof".split()
)
_PY_WORDS = frozenset(keyword.kwlist) | {"match", "case"}
# A bracket after one of these starts an expression; after any other word it is a call or an index.
_BEFORE_VALUE = {
    True: _PY_WORDS - {"None", "True", "False"},
    False: _JS_WORDS - {"this", "super", "from", "of", "as", "is", "type", "default", "static", "enum"},
}
# Words that cannot be a variable, so a slash after them never divides.
_BEFORE_REGEX = frozenset("return typeof case do else in instanceof new void throw delete extends".split())
_ESCAPE = re.compile(
    r"\\(?:\r\n|x([0-9A-Fa-f]{2})|u\{([0-9A-Fa-f]{1,8})\}|u([0-9A-Fa-f]{4})|U([0-9A-Fa-f]{8})"
    r"|N\{([^}]*)\}|([0-7]{1,3})|([\s\S]))"
)
_CONTROL = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "a": "\a", "\n": "", "\r": ""}


def is_word(token: Token, python: bool) -> bool:
    return token.text in (_PY_WORDS if python else _JS_WORDS)


def takes_brackets(token: Token | None, python: bool) -> bool:
    """`f(`, `x[` and `)(`: the bracket after this token is a call or an index, not a group."""
    if token is None:
        return False
    if token.kind == "op":
        return token.text in (")", "]", "}")
    return token.kind == "string" or (token.kind == "name" and token.text not in _BEFORE_VALUE[python])


class Source:
    """One version of a file. Raises `Unclear` if it cannot be read."""

    def __init__(self, text: str, python: bool) -> None:
        self.text = text
        self.python = python
        body = text.removeprefix("\ufeff")
        self.comments: list[Comment] = []
        start = len(text) - len(body)
        script = None if python else _Script(body, start, self.comments)
        self.tokens = _read_python(body, start, self.comments) if script is None else script.read()
        self.two_readings = script.two_readings if script is not None else 0
        self.folded = fold(self.tokens, python)

    def spellings(self) -> tuple[str, str, str]:
        """The text, and the code in one canonical form: as written, and with its literals joined."""
        return self.text, render(self.tokens), render(self.folded)


def _unescape(text: str, python: bool) -> str:
    if "\\" not in text:
        return text

    def value(match: re.Match[str]) -> str:
        code = match[1] or match[2] or match[3] or match[4]
        if code:
            return chr(int(code, 16)) if int(code, 16) < 0x110000 else ""
        if match[5] is not None:
            try:
                return unicodedata.lookup(match[5])
            except KeyError:
                return ""
        if match[6]:
            return chr(int(match[6], 8))
        char = match[7] or ""
        if char in _CONTROL and (python or char != "a"):
            return _CONTROL[char]
        return match.group() if python and char and char not in "\\'\"" else char

    return _ESCAPE.sub(value, text)


def _name(text: str, line: int, at: int, depth: int = 0) -> Token:
    # Both languages compare names in a normal form or refuse them: `ｅval` is `eval` in Python.
    return Token("name", unicodedata.normalize("NFKC", text), line, text, at, depth)


# --- Python ---

_STRING = re.compile(r"([A-Za-z]*)('''|\"\"\"|'|\")([\s\S]*)\2")
_SKIPPED = (tokenize.NL, tokenize.COMMENT, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING)


def _read_python(text: str, start: int, comments: list[Comment]) -> list[Token]:
    """An f-string becomes `("text" + (value) + "text")`, and neighbouring literals are joined by `+`."""
    found: list[Token] = []
    # Open brackets. "f" and "r" are a formatted string (`r` keeps escapes); "f{" is a value inside it.
    stack: list[str] = []
    after_string = False
    lines = [start]
    for line_text in text.split("\n"):
        lines.append(lines[-1] + len(line_text) + 1)
    at = depth = 0

    def add(kind: Kind, value: str, line: int, raw: str = "") -> None:
        found.append(Token(kind, value, line, raw, at, depth))

    try:
        for item in tokenize.generate_tokens(io.StringIO(text).readline):
            line, inside = item.start[0], bool(stack) and stack[-1] in ("f", "r")
            at = lines[line - 1] + item.start[1]
            depth += (item.type == tokenize.INDENT) - (item.type == tokenize.DEDENT)
            if item.type == tokenize.COMMENT:
                comments.append(Comment(item.string, at))
            begins = item.type in (tokenize.STRING, tokenize.FSTRING_START)
            if (begins and after_string) or (inside and found[-1] != Token("op", "(", found[-1].line)):
                if item.type != tokenize.FSTRING_END:
                    add("op", "+", line)
            after_string = item.type in (tokenize.STRING, tokenize.FSTRING_END) or (
                after_string and item.type in _SKIPPED
            )
            if item.type in _SKIPPED:
                continue
            if item.type == tokenize.ENDMARKER:
                break
            if item.type == tokenize.NEWLINE:
                add("op", ";", line, item.string)
            elif item.type == tokenize.NAME:
                found.append(_name(item.string, line, at, depth))
            elif item.type == tokenize.NUMBER:
                add("number", item.string, line, item.string)
            elif item.type == tokenize.STRING:
                match = _STRING.fullmatch(item.string)
                if match is None:
                    raise Unclear("a string that cannot be read")
                value = match[3] if "r" in match[1].lower() else _unescape(match[3], True)
                add("string", value, line, item.string)
            elif item.type == tokenize.FSTRING_START:
                add("op", "(", line, item.string)
                stack.append("r" if "r" in item.string.lower() else "f")
            elif item.type == tokenize.FSTRING_MIDDLE:
                raw = "r" in stack
                add("string", item.string if raw else _unescape(item.string, True), line, item.string)
            elif item.type == tokenize.FSTRING_END:
                stack.pop()
                add("op", ")", line, item.string)
            elif item.type == tokenize.OP:
                if inside and item.string == "{":
                    stack.append("f{")
                    add("op", "(", line, item.string)
                elif item.string in ("(", "[", "{"):
                    stack.append(item.string)
                    add("op", item.string, line, item.string)
                elif item.string in (")", "]", "}"):
                    add("op", ")" if stack.pop() == "f{" else item.string, line, item.string)
                else:
                    add("op", item.string, line, item.string)
            else:
                raise Unclear("an unknown kind of token")
    except (tokenize.TokenError, SyntaxError, IndexError) as error:
        raise Unclear("the code cannot be read") from error
    return found


# --- JavaScript and TypeScript ---

_JS_TOKEN = re.compile(
    r"(?P<space>[\s\ufeff]+|//[^\r\n\u2028\u2029]*|/\*[\s\S]*?\*/)"
    r"|(?P<number>\.?[0-9](?:[eE][+-]|[\w.])*)"
    r"|(?P<name>#?[^\W\d](?:[\w$\u200c\u200d])*|\$[\w$]*)"
    r"|(?P<string>'(?:[^'\\\r\n]|\\\r\n|\\[\s\S])*'|\"(?:[^\"\\\r\n]|\\\r\n|\\[\s\S])*\")"
    r"|(?P<op>\?\.(?![0-9])|=>|\.\.\.|===|!==|==|!=|<=|>=|&&=|\|\|=|\?\?=|&&|\|\||\?\?|[-+*%&|^]=|\+\+|--|[^\s\w])"
)
_JS_REGEX = re.compile(r"/(?:[^/\\\[\r\n]|\\[^\r\n]|\[(?:[^\]\\\r\n]|\\[^\r\n])*\])+/[A-Za-z]*")
_JS_TEXT = re.compile(r"(?:[^`\\$]|\\[\s\S]|\$(?!\{))*")
_MAX_LOOK = 20_000_000  # characters
_OPENS = {")": "(", "]": "[", "}": "{"}


class _Script:
    """A slash can divide or start a regular expression. Where this reader may be wrong, and the other reading
    would show code that this one hides, it counts `two_readings`."""

    def __init__(self, text: str, start: int, comments: list[Comment]) -> None:
        self.text = text
        self.start = start
        self.comments = comments
        self.optional = False  # the next bracket was written as `?.(` or `?.[`
        self.at = 0
        self.line = 1
        self.found: list[Token] = []
        self.stack: list[str] = []  # open brackets; "`" is a value inside a template
        self.places: list[int] = []  # where they are in `found`
        self.is_condition = False  # the last `)` ended `if (...)`, so an expression or statement follows
        self.two_readings = 0
        self.looked = 0

    def read(self) -> list[Token]:
        if self.text.startswith("#!"):
            # Not a comment for the reader, but it says which program runs the file.
            self.at = len(self.text.split("\n", 1)[0])
            self.comments.append(Comment(self.text[: self.at], self.start))
        while self.at < len(self.text):
            if self.text[self.at] == "`":
                self._add("op", "(", "`")
                self._take(1)
                self._template()
                continue
            match = self._regex()
            if match is not None:
                self._add("string", match.group(), match.group())
                self._take(len(match.group()))
                continue
            match = _JS_TOKEN.match(self.text, self.at)
            if match is None:
                raise Unclear("the code cannot be read")
            if match.group() in ("'", '"', "/"):
                self._looked_ahead()
            self._one(match)
        if self.stack:
            raise Unclear("a bracket is not closed")
        return self.found

    def _looked_ahead(self) -> None:
        """A quote without an end, as in JSX text, makes the reader look through the rest of the line."""
        end = self.text.find("\n", self.at)
        self.looked += (end if end >= 0 else len(self.text)) - self.at
        if self.looked > _MAX_LOOK:
            raise Unclear("too many quotes or slashes that belong to nothing")

    def _add(self, kind: Kind, text: str, raw: str = "") -> None:
        self.found.append(Token(kind, text, self.line, raw, self.start + self.at))

    def _take(self, size: int) -> None:
        self.line += self.text.count("\n", self.at, self.at + size)
        self.at += size

    def _one(self, match: re.Match[str]) -> None:
        text = match.group()
        if match["name"]:
            self.found.append(_name(text, self.line, self.start + self.at))
        elif match["space"]:
            if text[0] == "/":
                self.comments.append(Comment(text, self.start + self.at))
        elif match["string"]:
            self._add("string", _unescape(text[1:-1], False), text)
        elif match["number"]:
            self._add("number", text, text)
        elif match["op"]:
            if text in ("(", "[", "{"):
                self.stack.append(text)
                self.places.append(len(self.found))
            if text in _OPENS:
                opened = self.stack.pop() if self.stack else ""
                place = self.places.pop() if self.places else 0
                self.is_condition = text == ")" and self._is_condition(place)
                if opened == "`" and text == "}":
                    self._add("op", ")", "}")
                    self._take(1)
                    self._add("op", "+")
                    self._template()
                    return
                if opened != _OPENS[text]:
                    raise Unclear("the brackets do not match")
            # `a?.(b)` and `a?.[b]` are a call and an index like any other.
            if text == "?." and self.text[match.end() : match.end() + 1] in ("(", "["):
                self._take(2)
                self.optional = True
                return
            raw, self.optional = "?." * self.optional + text, False
            self._add("op", "." if text == "?." else text, raw)
        self._take(len(text))

    def _template(self) -> None:
        match = _JS_TEXT.match(self.text, self.at)
        assert match is not None
        self._add("string", _unescape(match.group(), False), match.group())
        self._take(len(match.group()))
        if self.text.startswith("${", self.at):
            self._add("op", "+")
            self._add("op", "(", "${")
            self._take(2)
            self.stack.append("`")
            self.places.append(len(self.found))
        elif self.text.startswith("`", self.at):
            self._add("op", ")", "`")
            self._take(1)
        else:
            raise Unclear("a template string is not closed")

    def _is_condition(self, opened: int) -> bool:
        words = [token.text for token in self.found[max(0, opened - 2) : opened]]
        if words[-1:] == ["await"]:
            words.pop()
        return words[-1:] in (["if"], ["while"], ["for"], ["with"]) and words[:1] != ["."]

    def _regex(self) -> re.Match[str] | None:
        if self.text[self.at] != "/" or self.text.startswith(("//", "/*", "/>"), self.at):
            return None
        match = _JS_REGEX.match(self.text, self.at)
        if match is None or not self.found:
            return match
        last = self.found[-1]
        before = self.found[-2] if len(self.found) > 1 else None
        starts = sure = True
        if last.kind == "op":
            if last.text == ")":
                starts = self.is_condition
            elif last.text == "}":  # the end of a block or of an object
                starts = sure = False
            elif last.text == "!":  # `!/x/.test(y)`, or `total! / 2` in TypeScript
                starts = not takes_brackets(before, False)
            else:
                starts = last.text not in ("]", "<", "++", "--")
        elif (
            last.kind == "name" and last.text in _BEFORE_VALUE[False] and not (before and before.text == ".")
        ):
            sure = last.text in _BEFORE_REGEX
        else:
            starts = False
        other = match.group() + self.text[match.end() : match.end() + 1]
        if not sure and (starts or re.search(r"['\"`]|//|/\*", other)):
            self.two_readings += 1
        return match if starts else None


def markup(text: str) -> int:
    """Closing JSX tags. Quotes in the text between tags are not strings."""
    return len(re.findall(r"</|/>", text))


# --- Views ---


def pairs(tokens: Sequence[Token]) -> dict[int, int]:
    """The index of the closing bracket for each opening one."""
    found: dict[int, int] = {}
    waiting: list[int] = []
    for index, token in enumerate(tokens):
        if token.kind == "op" and token.text in ("(", "[", "{"):
            waiting.append(index)
        elif token.kind == "op" and token.text in _OPENS and waiting:
            found[waiting.pop()] = index
    return found


def fold(tokens: Sequence[Token], python: bool) -> list[Token]:
    """Join string literals: `"a" + ("b" + c)` holds the text "ab"."""
    # A group in which only `+` is used can lose its brackets.
    partner = pairs(tokens)
    dropped: set[int] = set()
    owners: list[int] = []
    for index, token in enumerate(tokens):
        if token.kind != "op":
            continue
        if owners and partner[owners[-1]] == index:
            owners.pop()
        elif owners and token.text not in ("+", ".", "(", "[", "{"):
            dropped -= {owners[-1], partner[owners[-1]]}
        if index in partner:
            owners.append(index)
            if token.text == "(" and not takes_brackets(tokens[index - 1] if index else None, python):
                dropped |= {index, partner[index]}
    out: list[Token] = []
    for index, token in enumerate(tokens):
        if index in dropped:
            continue
        if token.kind == "string" and len(out) > 1 and out[-1].text == "+" and out[-2].kind == "string":
            out.pop()
            token = replace(token, text=out.pop().text + token.text)
        out.append(token)
    return out


def render(tokens: Iterable[Token]) -> str:
    """One canonical spelling, with a space only where two words would touch."""
    parts: list[str] = []
    wordy = False
    for token in tokens:
        starts = token.kind in ("name", "number")
        parts.append(" " + token.shown() if wordy and starts else token.shown())
        wordy = starts
    return "".join(parts)
