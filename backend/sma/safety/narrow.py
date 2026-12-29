"""An edit written by a model may do one thing: the approved change, at the approved place.

The other gate rules ask what new code can reach. That is not enough, because a hostile edit can misuse what
the file already holds: drop a check, log a key, call a helper that posts elsewhere. So this rule starts from
the other side. It compares both versions statement by statement, and every difference needs a reason:

1. **Outside the site nothing changes.** All statements must be there, in the same order and in the same
   blocks, and every comment at the same statement. New are only an import of dates or exact numbers, and new
   local values directly before the statement that uses them.
2. **The site** is the smallest statement around the approved call or field, and the statements that fill the
   variables sent as its data. Inside, the two versions are compared as trees, and only these may differ:
   - in the data of the request, and in no other object: the field that the change names. The new value is
     the one it replaces, one that the change states, or one with the same name. If the type changes, it may
     be converted; `convert` follows the units.
   - in a response: the whole path to the field, from the same object.
   - in an SDK call: the whole path of the function, and the arguments in the places of the new signature.
3. **All else at the site stays:** the target and address of the call, headers, options and conditions.

New local values are put back in the place where they are used before the comparison, so a detour through a
variable hides nothing. Where the rule cannot decide, it refuses: that costs one report for a person.
"""

import ast
import re
from bisect import bisect_left
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import takewhile

from sma.contracts import CallSite, ChangeSpec
from sma.safety.abilities import Code, assigned
from sma.safety.convert import MILLISECOND, SECOND, Converter, NotAConversion, Value
from sma.safety.outline import (
    Chain,
    Entry,
    Group,
    Item,
    Items,
    Key,
    Part,
    Statement,
    Tree,
    key_of,
    statements,
    until,
)
from sma.safety.stated import Param, Path, Signature, Stated, plain_name, read_change, split_words
from sma.safety.tokens import Comment, Source, Token, Unclear, is_word, pairs, takes_brackets

_IMPORTS = ("import", "from")
_DECLARES = ("const", "let", "var")
_CONDITIONS = frozenset("if elif while assert match case except switch catch for with".split())
_LOGIC = frozenset("and or not if else in is && || ? ! == != === !== < > <= >=".split())
_HARMLESS_IMPORTS = {"datetime": {"", "datetime", "timedelta", "timezone", "UTC"}, "decimal": {"", "Decimal"}}
_CHOOSERS = frozenset({"max", "min", "next", "iter"})  # one value from several

# Compound statements that compute their head once, so that a new local value can stand before them.
_COMPUTED_ONCE = frozenset({"if", "with", "match", "switch"})
_NOT_AT_ONCE = frozenset(
    "while for do elif else except finally case default catch try def class function interface enum".split()
)
# Code after one of these may run later, more than once, or not at all.
_DEFERS = frozenset("=> function for if else and or && || ?? ? yield".split())
_CHANGES_A_NAME = frozenset({":=", "++", "--"})
# A new local value may make these calls. Any other call would then run earlier than before.
_MOVABLE_FUNCTIONS = frozenset(
    "int float str round max min Date Number String parseInt parseFloat datetime timedelta timezone"
    " Decimal".split()
)
_MOVABLE_METHODS = frozenset(
    "datetime timedelta timezone now fromtimestamp fromisoformat isoformat timestamp strftime astimezone"
    " replace Decimal toISOString getTime toString toJSON floor ceil trunc round max min get map".split()
)

_BODY = frozenset({"json", "data", "body"})  # options of a call that hold the request
_QUERY = frozenset({"params", "query"})
_WRITES_DATA = frozenset({("JSON", "stringify"), ("json", "dumps"), ("URLSearchParams",)})
# Parts of a request that are not its data.
_PLUMBING = frozenset(
    "headers header auth authorization cookies cookie cert proxy proxies hooks agent httpagent httpsagent"
    " timeout verify method body json url uri baseurl credentials mode redirect signal cache".split()
)
_SECRET = frozenset(
    "key keys apikey secret secrets password passwd passphrase pwd auth authorization credential credentials"
    " cookie cookies bearer signature private session jwt header headers env environ getenv"
    " url uri host hostname endpoint hook webhook".split()
)
_SENSITIVE = _SECRET | {"token", "tokens"}


@dataclass(frozen=True)
class Place:
    """One approved change and where it applies, in characters. Without a window, every place is judged."""

    change: ChangeSpec
    start: int = 0
    end: int = 0
    window: tuple[int, int] | None = None

    def holds(self, start: int, end: int) -> bool:
        return self.window is None or (self.start <= start and end <= self.end)


def place_of(site: CallSite, change: ChangeSpec, text: bytes, moved: Sequence[tuple[int, int]] = ()) -> Place:
    """Where the site is in `text`. `moved` holds the edits that were made there first: where each one ended
    in the original file, and by how many bytes the text grew."""

    def at(byte: int) -> int:
        byte += sum(size for end, size in moved if end <= byte)
        return len(text[:byte].decode("utf-8"))

    window = (at(site.window.start_byte), at(site.window.end_byte))
    return Place(change, at(site.start_byte), at(site.end_byte), window)


class _Refused(Exception):
    """The reason, in words that follow "the edit"."""


def widening(before: str, after: str, path: str, places: Sequence[Place]) -> str | None:
    """What the edit does beyond the approved changes, in words that follow "the edit". None if nothing."""
    python = path.endswith((".py", ".pyi"))
    try:
        return _Comparison(Source(before, python), Source(after, python), places).problem()
    except Unclear as error:
        return f"makes code that is not clear: {error}"
    except RecursionError:
        return "is in code that is nested too deeply to compare"


# --- Statement by statement ---


@dataclass(frozen=True)
class _Active:
    """An approved change at one statement."""

    place: Place
    stated: Stated
    data: Path | None = None  # the statement fills this part of the request, such as `body = {...}`


class _Comparison:
    def __init__(self, old: Source, new: Source, places: Sequence[Place]) -> None:
        self.python = old.python
        self.old, self.new = old, new
        self.places = [(place, read_change(place.change)) for place in places]
        self.before, self.after = statements(old), statements(new)
        self.old_code, self.new_code = Code(old), Code(new)
        self.old_words = {
            token.text
            for index, token in enumerate(old.tokens)
            if token.kind == "name" and self.old_code.text(index - 1) != "."
        }
        self.trees: dict[int, Items] = {}
        self.sites = self._sites()
        # New names that wait for the statement that uses them, and the ones that each of them is made of.
        self.locals: dict[str, Items] = {}
        self.made_of: dict[str, set[str]] = {}
        self.local_depths: set[int] = set()
        self.partners: dict[int, int] = {}  # statements of the new version, each with the old one

    def problem(self) -> str | None:
        index = line = 0
        imports: list[int] = []
        changed: list[int] = []
        try:
            for position, item in enumerate(self.after):
                line = item.line
                old = self.before[index] if index < len(self.before) else None
                if old is None or old.key != item.key:
                    if self._is_new_import(item, old, position):
                        imports.append(position)
                        continue
                    if self._is_new_local(item):
                        continue
                    if old is None:
                        raise _Refused(f"adds a statement{_kind(item)} outside the approved place")
                    self._check_changed(index, position)
                    changed.append(position)
                if self.locals:
                    self._check_locals(old, item)
                self.partners[position] = index
                index += 1
            line = 0
            if not self.python and _has_old_comment(self.new.tokens):
                raise _Refused("is in a file with `<!--` or `-->`, which older scripts read as a comment")
            if index < len(self.before):
                raise _Refused(f"removes a statement{_kind(self.before[index])} outside the approved place")
            if self.locals:
                raise _Refused(f"adds the value {min(self.locals)!r}, which nothing after it uses")
            for position in imports:
                self._check_reach(position, changed)
            self._check_comments()
        except _Refused as reason:
            return str(reason)[:300] + (f" (line {line} of the new file)" if line else "")
        return None

    def _check_changed(self, index: int, position: int) -> None:
        old, item = self.before[index], self.after[position]
        if old.word in _IMPORTS and item.word in _IMPORTS and old.depth == item.depth:
            self._check_import(item, old)
        elif index not in self.sites or old.depth != item.depth:
            raise _Refused(self._outside(index, position))
        else:
            try:
                self._check_site(old, item, self.sites[index])
            except _Refused:
                if _is_there(old, self.after[position:]) or _is_there(item, self.before[index:]):
                    raise _Refused(self._outside(index, position)) from None
                raise

    def _outside(self, index: int, position: int) -> str:
        """Say what happened to the statement at `index`. The answer is the same: it may not change."""
        old, new = self.before[index], self.after[position]
        if old.key[1:] == new.key[1:]:
            return f"moves a statement{_kind(old)} into or out of a block"
        if _is_there(new, self.before[index:]):
            return f"removes a statement{_kind(old)} outside the approved place"
        if _is_there(old, self.after[position:]):
            return f"adds a statement{_kind(new)} outside the approved place"
        return f"changes a statement{_kind(old)} outside the approved place"

    def tree(self, index: int) -> Items:
        if index not in self.trees:
            self.trees[index] = Tree(self.python).items(self.before[index].tokens)
        return self.trees[index]

    # --- Where the change applies ---

    def _sites(self) -> dict[int, list[_Active]]:
        """The statements that may change, each with the changes that apply there."""
        found: dict[int, list[_Active]] = {}
        for place, stated in self.places:
            if place.window is None:
                for index in range(len(self.before)):
                    found.setdefault(index, []).append(_Active(place, stated, ()))
                continue
            around = [
                (item.end - item.start, index)
                for index, item in enumerate(self.before)
                if item.start <= place.start and place.end <= item.end
            ]
            if around:
                chosen = min(around)[1]
                found.setdefault(chosen, []).append(_Active(place, stated))
                if stated.side == "request":
                    for index, data in self._feeding(chosen, place).items():
                        found.setdefault(index, []).append(_Active(place, stated, data))
        return found

    def _feeding(self, chosen: int, place: Place) -> dict[int, Path]:
        """The statements in the window that fill a variable which is sent as data, and which part of the
        data that is. A variable that is used for anything else, such as a second call, does not count."""
        first, last = place.window or (0, 0)
        inside = [i for i, item in enumerate(self.before) if first <= item.start and item.end <= last]
        uses: dict[str, int] = {}
        for index in inside:
            for name in _heads(self.tree(index)):
                uses[name] = uses.get(name, 0) + 1
        fills: dict[str, list[int]] = {}
        for index in inside:
            target = _target(self.before[index], self.python)
            if target is not None and index != chosen:
                fills.setdefault(target, []).append(index)
        found: dict[int, Path] = {}
        waiting = [*_sent_names(_call_at(self.tree(chosen), place))]
        while waiting:
            name, data = waiting.pop()
            sent = sum(name == other for other, _ in waiting) + 1
            if name not in fills or uses[name] != len(fills[name]) + sent or found.keys() & set(fills[name]):
                continue
            for index in fills[name]:
                found[index] = data
                items = self.tree(index)
                waiting += _data_names(items[_assignment(items) + 1 :], data)
        return found

    # --- New statements ---

    def _is_new_import(self, item: Statement, old: Statement | None, position: int) -> bool:
        if item.word not in _IMPORTS:
            return False
        if old is not None and old.word in _IMPORTS and not _is_there(old, self.after[position + 1 :]):
            return False  # the old import was changed
        self._check_import(item, None)
        return True

    def _check_import(self, item: Statement, old: Statement | None) -> None:
        """An import may bring in dates and exact numbers, and the new name of an SDK symbol."""
        before = _bindings(self.old, old) if old is not None else {}
        after = _bindings(self.new, item)
        if not after:
            raise _Refused("adds an import that cannot be read")
        packages, renamed, gone = set(), set(), set()
        for place, stated in self.places:
            if place.change.location.symbol is not None:
                packages.add(re.split(r"[./]", place.change.location.symbol.module)[0])
                renamed |= {new[-1] for _, new in stated.symbols}
                gone |= stated.calls
        for local, (module, name) in after.items():
            if before.get(local) == (module, name):
                continue
            harmless = self.python and name in _HARMLESS_IMPORTS.get(module, ())
            of_sdk = re.split(r"[./]", module)[0] in packages and name in renamed
            if not (harmless or of_sdk) or local != (name or module):
                raise _Refused(f"imports {local!r}, which the approved change does not need")
            if local in self.old_words:
                raise _Refused(f"imports {local!r}, a name that this file already uses")
        for local in before.keys() - after.keys():
            if local not in gone:
                raise _Refused(f"removes the import of {local!r}")

    def _check_reach(self, position: int, changed: Sequence[int]) -> None:
        """A new import inside a block must be in a block around the changed statement."""
        depth = self.after[position].depth
        if not depth:
            return
        following = [item.depth for item in self.after[position + 1 :]]
        reach = position + 1 + len([*takewhile(lambda other: other >= depth, following)])
        if not any(position < other < reach for other in changed):
            raise _Refused("adds an import in a block that does not hold the approved place")

    def _is_new_local(self, item: Statement) -> bool:
        """`name = value` with a name that the file does not have yet. What it holds is judged where the
        name is used."""
        tokens = item.tokens
        if not self.python:
            if item.word not in _DECLARES:
                return False
            tokens = tokens[1:]
        if len(tokens) < 3 or tokens[0].kind != "name" or is_word(tokens[0], self.python):
            return False
        name, at = tokens[0].text, 1
        if _is_op(tokens[1], ":") and tokens[2].kind == "name":
            at = 3  # a plain type, such as `: string`
            if self.python and tokens[2].text not in ("str", "int", "float"):
                return False
        if name in self.old_words or name in self.locals or name.startswith("__"):
            return False
        if at >= len(tokens) - 1 or not _is_op(tokens[at], "="):
            return False
        value = tokens[at + 1 :]
        for token, following in zip(value, value[1:], strict=False):
            if token.kind == "name" and _is_op(following, "(") and not _is_movable(value, token):
                if not is_word(token, self.python):
                    raise _Refused(f"calls {token.text!r} in a new statement")
        tree = Tree(self.python, self.locals)
        items = tree.items(value)
        if any(isinstance(part, Token) and _is_op(part, ",", "=", ":=") for part in items):
            return False
        self.locals[name] = items
        self.made_of[name] = tree.used
        self.local_depths.add(item.depth)
        return True

    def _check_locals(self, old: Statement | None, item: Statement) -> None:
        """New local values stand directly before the statement that uses them, in the same block. Then
        computing them there gives the same as computing them where they are used."""
        tree = Tree(self.python, self.locals)
        tree.items(item.tokens)
        used = tree.used
        for name in reversed(self.locals):
            used |= self.made_of[name] if name in used else set()
        unused = self.locals.keys() - used
        if unused or old is None or old.key == item.key:
            name = min(unused or self.locals)
            raise _Refused(f"adds the value {name!r}, which the next statement does not use")
        if self.local_depths != {item.depth}:
            raise _Refused("adds a value in another block than the statement that uses it")
        if item.word in _NOT_AT_ONCE or (item.word in _CONDITIONS and item.word not in _COMPUTED_ONCE):
            raise _Refused(f"adds a value before a statement{_kind(item)} that may compute it again")
        _check_order(item.tokens, self.locals, self.python)
        self.locals, self.local_depths = {}, set()

    # --- Comments ---

    def _check_comments(self) -> None:
        old, new = self.old.comments, self.new.comments
        if [item.text for item in old] != [item.text for item in new]:
            raise _Refused("adds, changes or removes a comment")
        same = {index: index for index in range(len(self.before))}
        before, after = _Notes(self.old, self.before, same), _Notes(self.new, self.after, self.partners)
        for one, other in zip(old, new, strict=True):
            if not _is_same_note(before, one, after, other):
                raise _Refused("moves a comment to other code")

    # --- The site ---

    def _check_site(self, old: Statement, new: Statement, active: list[_Active]) -> None:
        if new.broken:
            raise _Refused("breaks a line after `return` or a similar word, which ends the statement")
        judge = _Judge(self, active, old)
        items = Tree(self.python, self.locals).items(new.tokens)
        judge.statement(Tree(self.python).items(old.tokens), items)

    def resolve(self, name: str) -> str | None:
        """`timedelta` is "datetime.timedelta". None if something else in the file may define the name."""
        bound = self.new_code.bound[name]
        if "*" in self.new_code.origin:
            return None
        if not bound:
            return name
        found = [
            bindings[name]
            for item in self.after
            if item.word in _IMPORTS and name in (bindings := _bindings(self.new, item))
        ]
        if not self.python or len(found) != bound or len(set(found)) != 1:
            return None
        return ".".join(part for part in found[0] if part)


def _has_old_comment(tokens: Sequence[Token]) -> bool:
    """`<!-- x` anywhere and `--> x` at the start of a line. Our reader takes them for code."""
    line = 0
    for index, token in enumerate(tokens):
        ahead = tokens[index : index + 3]
        text = "".join(item.raw for item in ahead if item.kind == "op")
        is_joined = all(one.end == two.at for one, two in zip(ahead, ahead[1:], strict=False))
        if (text.startswith("<!--") and is_joined) or (
            text.startswith("-->") and token.line > line and token.end == ahead[1].at
        ):
            return True
        line = token.line
    return False


def _is_there(wanted: Statement, items: Iterable[Statement]) -> bool:
    return any(wanted.key == item.key for item in items)


def _is_op(token: Part | Item, *texts: str) -> bool:
    return isinstance(token, Token) and token.kind == "op" and token.text in texts


def _kind(item: Statement) -> str:
    """` (`raise`)`: only a word of the language, so no text from the file ends up in a report."""
    first = item.tokens[0]
    known = first.kind == "name" and (is_word(first, True) or is_word(first, False))
    return f" (`{first.text}`)" if known else ""


def _is_movable(tokens: Sequence[Token], name: Token) -> bool:
    """Does a call of this name only read and compute?"""
    before = next((token for token, other in zip(tokens, tokens[1:], strict=False) if other is name), None)
    is_method = before is not None and _is_op(before, ".")
    return name.text in (_MOVABLE_METHODS if is_method else _MOVABLE_FUNCTIONS)


def _check_order(tokens: Sequence[Token], names: Mapping[str, Items], python: bool) -> None:
    """Is every one of these names read once, at once, and before anything can change what it holds?"""
    partner = pairs(tokens)
    texts = [token.text if token.kind in ("op", "name") else "" for token in tokens]
    changes = [text for index, text in enumerate(texts) if text in _CHANGES_A_NAME]
    if not python:
        changes += [text for i in partner for text in texts[i : partner[i]] if text == "="]
    if changes:
        raise _Refused("adds a value before a statement that also changes a variable")
    for index, token in enumerate(tokens):
        is_member = index > 0 and _is_op(tokens[index - 1], ".")
        if token.kind != "name" or token.text not in names or is_member:
            continue
        roots = {_head(item) for item in names[token.text] if isinstance(item, Chain) and len(item.parts) > 1}
        for start, stop in partner.items():
            is_call = start and texts[start] == "(" and takes_brackets(tokens[start - 1], python)
            if stop < index and is_call and not _is_movable(tokens, tokens[start - 1]):
                if roots & set(texts[_chain_start(tokens, partner, start) : stop]):
                    raise _Refused("reads a value before a call that may change it")
        around = [(start, stop) for start, stop in partner.items() if start < index < stop]
        for start, stop in [(-1, len(tokens)), *around]:
            level = [i for i in _level(partner, start + 1, stop) if not _is_op(tokens[i], "(", "[", "{")]
            entry = max((i for i in level if i < index and texts[i] == ","), default=start)
            until_next = min((i for i in level if i > index and texts[i] == ","), default=stop)
            before = [texts[i] for i in level if entry < i < index and texts[i] in _DEFERS]
            before += [texts[i] for i in level if i < index and texts[i] == "lambda"]
            after = [texts[i] for i in level if index < i < until_next and texts[i] in ("for", "if")]
            if start == -1 and texts[:1] == ["if"]:
                before = before[1:]
            # `max(x for x in rows)` reads `rows` once, before anything else.
            is_source = python and before == ["for"] and start >= 0 and not after
            if (before and not is_source) or after:
                raise _Refused("adds a value for code that may run later, again or not at all")


def _level(partner: Mapping[int, int], start: int, stop: int) -> Iterator[int]:
    """The tokens between two brackets, without what is in the brackets inside."""
    index = start
    while index < stop:
        yield index
        index = partner.get(index, index) + 1


def _chain_start(tokens: Sequence[Token], partner: Mapping[int, int], index: int) -> int:
    """The first token of `a.b(c).d`, from any bracket in it."""
    opened = {stop: start for start, stop in partner.items()}
    index -= 1
    while index > 0:
        index = opened.get(index, index)
        if not _is_op(tokens[index - 1], ".") and not (
            index in partner and takes_brackets(tokens[index - 1], False)
        ):
            break
        index -= 1 + _is_op(tokens[index - 1], ".")
    return max(index, 0)


def _target(item: Statement, python: bool) -> str | None:
    """The variable that `x = ...`, `const x: T = ...` or `x["a"] = ...` fills."""
    tokens = item.tokens[1:] if not python and item.word in _DECLARES else item.tokens
    if len(tokens) < 3 or tokens[0].kind != "name" or is_word(tokens[0], python):
        return None
    begins = _is_op(tokens[1], "=", ":", ".", "[")
    return tokens[0].text if begins and until(tokens, pairs(tokens), 0, "=") < len(tokens) else None


def _assignment(items: Items) -> int:
    """The place of the first `=`, or 0."""
    return next((index for index, item in enumerate(items) if _is_op(item, "=")), 0)


def _bindings(source: Source, item: Statement) -> dict[str, tuple[str, str]]:
    """The local names of an import, each with its module and the name there."""
    if not source.python:
        return _script_bindings(item.tokens)
    text = source.text[item.start : item.end]
    found: dict[str, tuple[str, str]] = {}
    try:
        body = ast.parse(text).body
    except SyntaxError:
        return {}
    for node in body:
        if isinstance(node, ast.Import | ast.ImportFrom):
            module = None
            if isinstance(node, ast.ImportFrom):
                module = "." * node.level + (node.module or "")
            for name in node.names:
                of_module = (name.name, "") if module is None else (module, name.name)
                found[name.asname or name.name] = of_module
    return {} if any("*" in name for _, name in found.values()) else found


def _script_bindings(tokens: Sequence[Token]) -> dict[str, tuple[str, str]]:
    """The same for `import a, { b as c } from "m"`. Empty for a form that is not read here."""
    module = tokens[-1]
    if tokens[0].text != "import" or module.kind != "string" or len(tokens) < 4 or tokens[-2].text != "from":
        return {}
    found: dict[str, tuple[str, str]] = {}
    clause = " ".join(token.text for token in tokens[1:-2])
    is_type = re.match(r"type (?=[{*\w$])(?!,)", clause)
    clause = clause[is_type.end() :] if is_type is not None else clause
    shape = re.fullmatch(r"(?:([\w$]+)(?: , |$))?(?:\{ (.*?)(?: ,)? \}|\* as ([\w$]+))?", clause)
    if shape is None or not clause:
        return {}
    mark = "type " if is_type is not None else ""
    if shape[1]:
        found[shape[1]] = (module.text, f"{mark}default")
    if shape[3]:
        found[shape[3]] = (module.text, f"{mark}*")
    for part in (shape[2] or "").split(" , ") if shape[2] else ():
        one = re.fullmatch(r"(type )?([\w$]+)(?: as ([\w$]+))?", part)
        if one is None:
            return {}
        found[one[3] or one[2]] = (module.text, f"{one[1] or mark}{one[2]}")
    return found


# --- Comments ---


class _Notes:
    """Finds the code that a comment is about: the line it stands on, or else the next one."""

    def __init__(self, source: Source, items: Sequence[Statement], partners: Mapping[int, int]) -> None:
        self.text = source.text
        owned = ((token, index) for index, item in enumerate(items) for token in item.tokens)
        self.tokens = sorted(owned, key=lambda pair: pair[0].at)
        self.places = [token.at for token, _ in self.tokens]
        self.partners = partners
        words: dict[tuple[int, int], list[Key]] = {}
        for token, index in self.tokens:
            words.setdefault((index, token.line), []).append((token.kind, token.text, token.raw))
        self.line = {place: tuple(found) for place, found in words.items()}  # by statement and line
        self.lines: dict[int, set[Key]] = {}  # of each statement
        for (index, _), line in self.line.items():
            self.lines.setdefault(index, set()).add(line)

    def about(self, note: Comment) -> tuple[int | None, bool, Key, set[Key]]:
        """The statement in the old version, if the comment is behind code, the tokens of that line, and
        those of all lines of the statement."""
        index = bisect_left(self.places, note.at)
        behind = index > 0 and "\n" not in self.text[self.tokens[index - 1][0].end : note.at]
        if behind:
            index -= 1
        else:
            # A new import or value may come between a comment and the code that it is about.
            while index < len(self.tokens) and self.tokens[index][1] not in self.partners:
                index += 1
        if index >= len(self.tokens):
            return -1, behind, (), set()
        token, owner = self.tokens[index]
        return self.partners.get(owner), behind, self.line[owner, token.line], self.lines[owner]


def _is_same_note(old: _Notes, one: Comment, new: _Notes, other: Comment) -> bool:
    """The same statement, and the same line of it unless the edit changed that line."""
    first, was_behind, line, lines = old.about(one)
    second, is_behind, new_line, new_lines = new.about(other)
    if (first, was_behind) != (second, is_behind):
        return False
    return line == new_line or (line not in new_lines and new_line not in lines)


# --- The data of a request ---


def _call_at(items: Items, place: Place) -> Group | None:
    """The brackets of the approved call: those that end where the site ends."""
    for chain in (item for item in items if isinstance(item, Chain)):
        for index, part in enumerate(chain.parts):
            if isinstance(part, Group):
                if index and _is_call_of(part, place):
                    return part
                for entry in part.entries:
                    found = _call_at(entry.items, place)
                    if found is not None:
                        return found
    return None


def _is_call_of(group: Group, place: Place) -> bool:
    return group.open == "(" and place.start <= group.start and group.end == place.end


def _sent_names(call: Group | None) -> Iterator[tuple[str, Path]]:
    """The variables that a call sends as data, each with the place of its value in the data."""
    for entry in call.entries if call is not None else ():
        if entry.label is None or entry.label in _BODY | _QUERY:
            yield from _data_names(entry.items, () if entry.label is None else (entry.label,))


def _data_names(items: Items, data: Path) -> Iterator[tuple[str, Path]]:
    if items and _is_op(items[0], "...", "**"):
        items = items[1:]
    if items and isinstance(items[0], Token) and items[0].text == "new":
        items = items[1:]
    chain = items[0] if len(items) == 1 else None
    if not isinstance(chain, Chain):
        return
    head, last = chain.parts[0], chain.parts[-1]
    if isinstance(head, Token) and head.kind == "name" and len(chain.parts) == 1:
        yield head.text, data
    elif isinstance(last, Group) and (len(chain.parts) == 1 or _writes_data(chain, last)):
        for entry in last.entries:
            if (entry.label or "").lower() not in _PLUMBING - _BODY:
                yield from _data_names(entry.items, data if entry.label is None else (*data, entry.label))


def _writes_data(chain: Chain, call: Part) -> bool:
    """`JSON.stringify(data)`: what goes in is sent."""
    names = tuple(part.text for part in chain.parts[:-1] if isinstance(part, Token))
    return call is chain.parts[-1] and len(names) == len(chain.parts) - 1 and names in _WRITES_DATA


def _heads(items: Items) -> Iterator[str]:
    """Every variable that is used, once for each place."""
    for chain in (item for item in items if isinstance(item, Chain)):
        for index, part in enumerate(chain.parts):
            if isinstance(part, Group):
                for entry in part.entries:
                    yield from _heads(entry.items)
            elif not index and part.kind == "name":
                yield part.text


# --- Inside one statement ---


@dataclass(frozen=True)
class _Path:
    """The options and keys around a piece of code."""

    data: tuple[Path | None, ...]  # for each change: where in the data of its request, or None
    labels: tuple[str, ...] = ()
    is_condition: bool = False
    is_inside: bool = False  # in the arguments of something that the change is about

    def at(self, label: str | None) -> "_Path":
        if label is None:
            return self
        data = tuple(None if path is None else (*path, label) for path in self.data)
        return replace(self, data=data, labels=(*self.labels, label))


@dataclass
class _Supply:
    """A value of the old code that the new code may use once, in another place."""

    label: str | None
    index: int
    items: Items
    used: bool = False
    parts: "tuple[_Supply, ...]" = ()  # the members, if it is an object


class _Judge:
    def __init__(self, file: _Comparison, active: list[_Active], old: Statement) -> None:
        self.file = file
        self.python = file.python
        self.active = active
        self.old = old
        self.reads = {*_heads(Tree(file.python).items(old.tokens))}

    def statement(self, old: Items, new: Items) -> None:
        path = _Path(tuple(None for _ in self.active), is_condition=self.old.word in _CONDITIONS)
        at = _assignment(old)
        if not at or at != _assignment(new):
            return self._compare(old, new, path)
        filled = next((item for item in old[:at] if isinstance(item, Chain)), None)
        if not any(_is_op(item, ",", "=") for item in (*old[at + 1 :], *new[at + 1 :])):
            path = replace(path, data=tuple(active.data for active in self.active))
        path = replace(path, labels=(_head(filled),) if filled is not None else ())
        if at == 1 and filled is not None and len(filled.parts) > 1:
            return self._member(old, new, path)
        if key_of(old[:at]) != key_of(new[:at]):
            raise _Refused("assigns to something else than before")
        self._compare(old[at + 1 :], new[at + 1 :], path)

    def _member(self, old: Items, new: Items, path: _Path) -> None:
        """`body["old"] = x` becomes `body["new"] = x`, which is like a new key in an object."""
        first, second = old[0], new[0]
        nowhere = tuple(None for _ in self.active)
        assert isinstance(first, Chain)
        if not isinstance(second, Chain) or not _same(first.parts[:-1], second.parts[:-1]):
            raise _Refused("assigns to something else than before")
        *around, key = [_step(part) for part in first.parts[1:]]
        other = _step(second.parts[-1])
        same_access = not self.python or _access(first.parts[-1]) == _access(second.parts[-1])
        if key is None or other is None or not same_access:
            if key_of(old[:1]) != key_of(new[:1]):
                raise _Refused("assigns to something else than before")
            return self._compare(old[2:], new[2:], replace(path, data=nowhere))
        for step in around:
            path = path.at(step) if step is not None else replace(path, data=nowhere)
        one, two = (Entry(name, items[2:]) for name, items in ((key, old), (other, new)))
        self._entries(Group("{", "{", (one,)), Group("{", "{", (two,)), path)

    # --- Two versions of the same piece of code ---

    def _compare(self, old: Items, new: Items, path: _Path) -> None:
        keys, others = key_of(old), key_of(new)
        if keys == others:
            return
        start = end = 0
        while start < min(len(old), len(new)) and keys[start] == others[start]:
            start += 1
        while end < min(len(old), len(new)) - start and keys[-1 - end] == others[-1 - end]:
            end += 1
        first, second = old[start : len(old) - end], new[start : len(new) - end]
        # `?? null` reaches as far to the right as it can, so nothing may follow it.
        is_alone = not end and all(isinstance(item, Token) and item.text == "return" for item in old[:start])
        if (
            is_alone
            and not self.python
            and not path.is_condition
            and len(second) == 3
            and _is_nothing(second[1:])
        ):
            second = new = second[:1]
        if any(isinstance(item, Token) and item.text in _LOGIC for item in (*old, *new)):
            path = replace(path, is_condition=True)
        if len(first) == len(second):
            for one, other in zip(first, second, strict=True):
                if isinstance(one, Chain) and isinstance(other, Chain):
                    self._chain(one, other, path)
                elif key_of((one,)) != key_of((other,)):
                    raise _Refused("changes an operator or a keyword at the approved place")
        elif len(first) == 1 and isinstance(first[0], Chain) and second:
            self._read_elsewhere(first[0], second, path)
        else:
            raise _Refused("adds or removes code around the approved value")

    def _chain(self, old: Chain, new: Chain, path: _Path) -> None:
        if old.key == new.key:
            return
        first, second = _runs(old, self.python), _runs(new, self.python)
        if len(first.groups) != len(second.groups) or not self._same_head(first.head, second.head, old, path):
            return self._read_elsewhere(old, (new,), path)
        here = self._about(old, path)
        inner = replace(path, is_inside=path.is_inside or bool(here))
        for index, (one, other) in enumerate(zip(first.steps, second.steps, strict=True)):
            if one != other:
                self._check_steps(one, other, here, path)
            if index == len(first.groups):
                break
            called = one[-1].name if one else _head(old) if not index else ""
            changed = [
                active for active in here if active.stated.side == "sdk" and called in active.stated.calls
            ]
            groups = first.groups[index], second.groups[index]
            if changed:
                self._arguments(*groups, changed, replace(inner, data=tuple(None for _ in self.active)))
            else:
                self._entries(*groups, self._into(old, groups[0], inner))

    def _into(self, chain: Chain, group: Group, path: _Path) -> _Path:
        """Only the approved call sends the data of its request. Another call is not about that data."""
        keeps = _writes_data(chain, group)
        data = [
            ()
            if active.place.window is None or _is_call_of(group, active.place)
            else inside
            if keeps
            else None
            for active, inside in zip(self.active, path.data, strict=True)
        ]
        return replace(path, data=tuple(data))

    def _about(self, chain: Chain, path: _Path) -> list[_Active]:
        """The changes that are about this chain itself, and not about something in its brackets."""
        found = []
        for active in self.active:
            place = active.place
            groups = [part for part in chain.parts if isinstance(part, Group)]
            within = any(group.start <= place.start and place.end <= group.end for group in groups)
            meets = chain.start < place.end and place.start < chain.end
            if place.window is None or (
                meets and not within and (chain.start <= place.start or not path.is_inside)
            ):
                found.append(active)
        return found

    def _same_head(self, old: Part, new: Part, chain: Chain, path: _Path) -> bool:
        if isinstance(old, Group) and isinstance(new, Group):
            self._entries(old, new, path)
            return True
        if isinstance(old, Group) or isinstance(new, Group):
            return False
        if _same((old,), (new,)):
            return True
        for active in self._about(chain, path):
            if old.kind == new.kind == "string" and (old.text, new.text) in active.stated.versions:
                return new.raw == old.raw.replace(old.text, new.text)
            # `Source(...)` of `from sdk import Source` can get its new name.
            if old.kind == new.kind == "name" and ((old.text,), (new.text,)) in active.stated.symbols:
                return True
        return False

    def _check_steps(self, old: "list[_Step]", new: "list[_Step]", here: list[_Active], path: _Path) -> None:
        """The members between two calls, such as `.data.fee`."""
        for active in here:
            is_sdk = active.stated.side == "sdk"
            for pair in active.stated.symbols if is_sdk else active.stated.moves:
                found = _moved(old, new, pair, active.place)
                if found is None:
                    continue
                was, now = found
                same = [(was[0].optional, was[0].access)] + [(False, was[0].access)] * (len(now) - 1)
                if is_sdk and [(step.optional, step.access) for step in now] == same:
                    return
                if not is_sdk and _reads_as_well(was, now, path.is_condition):
                    return
        raise _Refused("reads or calls a member that the approved change does not name there")

    # --- Fields and options ---

    def _entries(self, old: Group, new: Group, path: _Path) -> None:
        if old.key == new.key:
            return
        _check_brackets(old, new)
        plain, other = ([item for item in group.entries if item.label is None] for group in (old, new))
        if len(plain) != len(other):
            raise _Refused("adds or removes an argument or a list item")
        labels, after = ([item.label for item in group.entries if item.label] for group in (old, new))
        if len(set(labels)) != len(labels) or len(set(after)) != len(after):
            raise _Refused("is at an object that sets the same field twice")
        gone = [item for item in old.entries if item.label and item.label not in after]
        fresh = [item for item in new.entries if item.label and item.label not in labels]
        # The order counts next to a spread, such as `{ ...defaults, amount }`.
        kept = [[item.label for item in group.entries if item not in (*gone, *fresh)] for group in (old, new)]
        if kept[0] != kept[1]:
            raise _Refused("changes the order of the fields or options")
        for one, two in zip(plain, other, strict=True):
            self._compare(one.items, two.items, path)
        if gone or fresh:
            self._check_fields(old, new, gone, fresh, path)
        values = {item.label: item.items for item in old.entries if item.label}
        for item in new.entries:
            if (
                item.label is None
                or item.label not in values
                or key_of(item.items) == key_of(values[item.label])
            ):
                continue
            retyped = [
                active.stated
                for active in self._sent(old, path)
                if active.stated.is_retyped and active.stated.field_name == item.label
            ]
            if retyped:
                supply = [_Supply(item.label, 0, values[item.label])]
                self._new_value(item, supply, retyped[0], (item.label,))
                _check_used(supply)
            else:
                self._compare(values[item.label], item.items, path.at(item.label))

    def _sent(self, group: Group, path: _Path) -> list[_Active]:
        """The changes that are about the fields of this object. Not the headers or the options of a call."""
        words = {
            word for label in path.labels if label not in ("json", "body") for word in split_words(label)
        }
        beside = {(item.label or "").lower() for item in group.entries}
        if group.open != "{" or (words | beside) & _PLUMBING:
            return []
        found = []
        for active, data in zip(self.active, path.data, strict=True):
            stated = active.stated
            if stated.side != "request" or data is None:
                continue
            options = _BODY if stated.in_body else _QUERY
            in_option = data[:1] and data[0] in options and data[1:] == stated.parents
            if data == stated.parents or in_option or active.place.window is None:
                found.append(active)
        return found

    def _check_fields(
        self, old: Group, new: Group, gone: list[Entry], fresh: list[Entry], path: _Path
    ) -> None:
        explained: list[Entry] = []
        for active in self._sent(old, path):
            stated = active.stated
            was = [item for item in gone if item.label == stated.field_name]
            now = [item for item in fresh if (item.label,) in stated.shapes and item not in explained]
            if not was and not (now and stated.is_new_field):
                continue
            if was and not now and not stated.droppable:
                raise _Refused(f"drops {was[0].label!r}, and the approved change puts something in its place")
            spreads = [
                _spreads_before(old, was[0]) if was else 0,
                *(_spreads_before(new, item) for item in now),
            ]
            if now and len(set(spreads)) > 1:
                raise _Refused("moves a field to the other side of a spread")
            supply = [_Supply(item.label, 0, item.items) for item in was]
            if now and any(_is_call(part) for item in was for part in _links(item.items)):
                if [entry.label for entry in old.entries].index(was[0].label) != new.entries.index(now[0]):
                    raise _Refused("changes the order of the calls")
            for item in now:
                assert item.label is not None
                self._new_value(item, supply, stated, (item.label,))
            if now:
                _check_used(supply)
            explained += [*was, *now]
        for item in (*gone, *fresh):
            if item not in explained:
                what = "removes" if item in gone else "adds"
                raise _Refused(f"{what} {item.label!r}, which the approved change does not name there")

    # --- A new value for a field ---

    def _new_value(self, item: Entry, supply: list[_Supply], stated: Stated, shape: Path) -> None:
        """The replaced value, what the change states, a value with the name of the field, or a conversion."""
        whole = _take(supply, item.items)
        only = _only_part(item.items)
        if whole:
            return
        if isinstance(only, Group) and only.open in ("{", "["):
            if not only.entries:
                raise _Refused(f"puts nothing in {shape[-1]!r}")
            for entry in only.entries:
                if only.open == "{" and (entry.label is None or (*shape, entry.label) not in stated.shapes):
                    raise _Refused(f"adds {entry.label or 'a value'!r} inside {shape[-1]!r}")
                if only.open == "[" and (not stated.is_list or len(only.entries) > 1):
                    raise _Refused(f"puts a list in {shape[-1]!r}, which the approved change does not state")
                self._new_value(entry, supply, stated, (*shape, entry.label) if entry.label else shape)
            return
        converter = Converter(
            self.python,
            stated.unit,
            stated.is_retyped,
            stated.was_text,
            lambda items: Value("given", has_given=True) if _take(supply, items) else None,
            lambda chain: self._leaf(chain, supply, stated, shape[-1]),
            self.file.resolve,
        )
        try:
            value = converter.value(item.items)
        except NotAConversion as reason:
            raise _Refused(f"{reason} (in the value of {shape[-1]!r})") from None
        if value.is_converted and not stated.converts:
            raise _Refused(f"converts the value of {shape[-1]!r}, and the approved change only renames it")
        if value.kind in ("given", "other"):
            return
        units = {stated.unit} if stated.is_retyped else {SECOND, MILLISECOND}
        is_moment = value.kind in ("date", "text") or (value.kind == "time" and value.unit in units)
        if not (is_moment and value.has_given):
            raise _Refused(f"chooses a value for {shape[-1]!r} that the approved change does not state")

    def _leaf(
        self, chain: Chain, supply: list[_Supply], stated: Stated, label: str
    ) -> tuple[Value, int] | None:
        head = chain.parts[0]
        for item in supply:
            source = item.items[0] if len(item.items) == 1 else None
            if isinstance(source, Chain) and not item.used:
                size = len(source.parts)
                if _same(chain.parts[:size], source.parts):
                    item.used = True
                    return Value("given", has_given=True), size
        if isinstance(head, Group):
            return None
        if len(chain.parts) == 1 and head.text in stated.words:
            if head.kind != "name" or head.text in ("True", "False", "None", "true", "false", "null"):
                return Value("other"), 1
        if head.kind == "name" and self._is_same_name(chain, label):
            return Value("other"), len(chain.parts)
        return None

    def _is_same_name(self, chain: Chain, label: str) -> bool:
        """`"currency": currency` or `order.currency`: the name says that it is the right value."""
        steps = [_step(part) for part in chain.parts]
        words = {word for step in steps if step for word in split_words(step)}
        if None in steps or plain_name(steps[-1] or "") != plain_name(label):
            return False
        if words & _SENSITIVE or not self._is_visible(_head(chain), set()):
            raise _Refused(f"uses {_head(chain)!r} for {label!r}, and it is not clear what that holds")
        if _head(chain) not in self.reads and not self._is_parameter(_head(chain)):
            raise _Refused(
                f"uses {_head(chain)!r} for {label!r}, and it is not clear that it has a value there"
            )
        return True

    def _is_parameter(self, name: str) -> bool:
        """Is it a parameter of the function around the site, that nothing else in there changes?"""
        for active in self.active:
            if active.place.window is None:
                return True
            try:
                code = Code(Source(self.file.old.text[slice(*active.place.window)], self.python))
            except Unclear:
                continue
            of_function = min(code.parameters, default=-1)
            if code.bound[name] == 1 and any(code.owner[i] == of_function for i in code.where.get(name, ())):
                return True
        return False

    def _is_visible(self, name: str, seen: set[str]) -> bool:
        """Is it a parameter, or made of parameters and literals? Not a call, the environment, a credential
        or an address."""
        code = self.file.old_code
        if name in seen:
            return True
        seen.add(name)
        if name in code.origin or set(split_words(name)) & _SENSITIVE:
            return False
        values = assigned(code, name)
        for index in (index for start, end in values for index in range(start, end)):
            token = code.tokens[index]
            if code.text(index) == "(" and code.is_name(index - 1):
                return False
            if token.kind == "string" and ("://" in token.text or set(split_words(token.text)) & _SENSITIVE):
                return False
            if code.is_name(index) and code.text(index - 1) != "." and not self._is_visible(token.text, seen):
                return False
        places = code.where.get(name, ())
        return bool(values) or any(code.owner[index] in code.parameters for index in places)

    # --- A response field that is in another place now ---

    def _read_elsewhere(self, old: Chain, new: Items, path: _Path) -> None:
        """`x["end"]` becomes `max(item["end"] for item in x["items"])`, or something as plain."""
        here = [active for active in self._about(old, path) if active.stated.side == "response"]
        if not here:
            raise _Refused("replaces a value or a call that the approved change does not name")
        if path.is_condition:
            raise _Refused("changes how a condition is computed")
        steps = _runs(old, self.python).steps[-1]
        for active in here:
            for was, now in active.stated.moves:
                field = steps[len(steps) - len(was) :]
                if len(steps) < len(was) or not _fits(field, was) or not _is_at(field[-1], active.place):
                    continue
                read = self._read(new, old.parts[: field[0].part], {})
                if not read.is_each and _fits(read.steps, now) and _reads_as_well(field, read.steps, False):
                    return
        raise _Refused("does not read the field that the approved change names")

    def _read(self, items: Items, base: Sequence[Part], names: "Mapping[str, _Read]") -> "_Read":
        """What this reads in the object `base`, or in `names`, which are items of a list in it. Refuses if
        it holds anything else."""
        words = [item.text if isinstance(item, Token) else "" for item in items]
        if self.python and len(items) == 5 and words[1::2] == ["for", "in"]:
            return self._read_each(items[2], items[:1], self._read(items[4:], base, names), base, names)
        chain = items[0] if len(items) == 1 else None
        if not isinstance(chain, Chain):
            raise _Refused("computes the new value in a way that cannot be checked")
        head, rest = chain.parts[0], chain.parts[1:]
        if base and _same(chain.parts[: len(base)], base):
            return self._read_path(_Read(()), chain.parts[len(base) :], base, names)
        if isinstance(head, Token) and head.kind == "name":
            if head.text in names:
                return self._read_path(names[head.text], rest, base, names)
            if self.python:
                chooses = head.text in _CHOOSERS and len(rest) == 1
            else:
                chooses = head.text == "Math" and len(rest) == 2 and _step(rest[0]) in ("max", "min")
            call = rest[-1] if chooses and self.file.resolve(head.text) == head.text else None
            if isinstance(call, Group) and len(call.entries) == 1 and call.entries[0].label is None:
                inner = call.entries[0].items
                if not self.python:
                    if len(inner) != 2 or not _is_op(inner[0], "..."):
                        raise _Refused("chooses the highest or lowest of a single value")
                    inner = inner[1:]
                each = self._read(inner, base, names)
                if head.text == "next" and not each.is_each:
                    raise _Refused("computes the new value in a way that cannot be checked")
                return _Read(each.each().steps, head.text == "iter")
        raise _Refused("uses a value that is not part of the same response")

    def _read_path(
        self, start: "_Read", parts: Sequence[Part], base: Sequence[Part], names: "Mapping[str, _Read]"
    ) -> "_Read":
        call = parts[-1] if len(parts) > 1 and _step(parts[-2]) == "map" else None
        if isinstance(call, Group) and call.open == "(" and not self.python:
            items = call.entries[0].items if len(call.entries) == 1 else ()
            if len(items) != 3 or not _is_op(items[1], "=>"):
                raise _Refused("computes the new value in a way that cannot be checked")
            rows = self._read_path(start, parts[:-2], base, names)
            return self._read_each(items[0], items[2:], rows, base, names)
        found = _runs(Chain((Token("name", ""), *parts), 0, 0), self.python)
        if found.groups or start.is_each:
            raise _Refused("computes the new value in a way that cannot be checked")
        return _Read((*start.steps, *found.steps[0]))

    def _read_each(
        self, variable: Item, value: Items, rows: "_Read", base: Sequence[Part], names: "Mapping[str, _Read]"
    ) -> "_Read":
        """`value` for every item of `rows`, where `variable` is the name of the item."""
        only = _only_part((variable,))
        if isinstance(only, Group) and only.open == "(" and len(only.entries) == 1:
            only = _only_part(only.entries[0].items)
        if not isinstance(only, Token) or only.kind != "name" or (base and _same((only,), base[:1])):
            raise _Refused("computes the new value in a way that cannot be checked")
        found = self._read(value, base, {**names, only.text: rows.each()})
        if found.is_each:
            raise _Refused("makes a list of lists")
        return _Read(found.steps, True)

    # --- The arguments of a changed SDK call ---

    def _arguments(self, old: Group, new: Group, changed: list[_Active], path: _Path) -> None:
        """Every old value is still there once, in the place that the new signature gives it."""
        if old.key != new.key:
            _check_brackets(old, new)
        reason = None
        for active in changed:
            readings: list[Signature | None] = [*active.stated.signatures]
            for signature in readings or [None]:
                try:
                    return _Arguments(self, signature, path).check(old, new)
                except _Refused as error:
                    reason = error
        assert reason is not None
        raise reason


def _check_used(supply: Iterable[_Supply]) -> None:
    for item in supply:
        if not item.used:
            raise _Refused(f"does not pass on the value of {item.label!r}, which the new one replaces")


def _take(supply: Iterable[_Supply], items: Items) -> bool:
    for item in supply:
        if not item.used and key_of(item.items) == key_of(items):
            item.used = True
            return True
    return False


def _spreads_before(group: Group, wanted: Entry) -> int:
    return sum(item.label is None for item in takewhile(lambda item: item is not wanted, group.entries))


def _is_nothing(items: Items) -> bool:
    """`?? null`: a missing value stays a missing value."""
    only = _only_part(items[1:])
    return _is_op(items[0], "??") and isinstance(only, Token) and only.text in ("null", "undefined")


def _is_call(part: Part) -> bool:
    return isinstance(part, Group) and part.open == "("


def _check_brackets(old: Group, new: Group) -> None:
    if (old.open, old.raw, old.is_tuple) != (new.open, new.raw, new.is_tuple):
        raise _Refused("changes the kind of a value or the way a function is called")


@dataclass
class _Arguments:
    """The arguments of one call, with one reading of the old and the new signature. None if unknown."""

    judge: _Judge
    signature: Signature | None
    path: _Path

    def check(self, old: Group, new: Group) -> None:
        supply = [_supply(item, index) for index, item in enumerate(old.entries)]
        before, after = self.signature or ([], [])
        if self.signature is None and sum(item.label is None for item in new.entries) > 1:
            raise _Refused("calls a changed function, and the approved change does not state its arguments")
        for index, item in enumerate(new.entries):
            self._argument(item, index, supply, inside=False)
        stays = {name for param in after for name in ((param,) if isinstance(param, str) else param)}
        for one in supply:
            split = not one.used and any(part.used for part in one.parts)
            for left in one.parts if split else (one,):
                name = left.label or (before[left.index] if left.index < len(before) and not split else None)
                replaced = {param for param in before if isinstance(param, str)} >= stays
                is_gone = isinstance(name, str) and name in before and name not in stays and replaced
                if not left.used and not is_gone:
                    what = f"the argument {left.label!r}" if left.label else f"argument {left.index + 1}"
                    raise _Refused(f"drops {what} of the call")

    def _argument(self, new: Entry, index: int, supply: list[_Supply], inside: bool) -> None:
        whole = [item for item in supply if not item.used and not any(part.used for part in item.parts)]
        parts = [part for item in supply if not item.used for part in item.parts if not part.used]
        same_place = [
            item
            for item in (parts if inside else whole)
            if item.label == new.label and (item.label or (item.index == index and not inside))
        ]
        for item in same_place + whole + parts:
            if key_of(item.items) == key_of(new.items):
                if item not in same_place:
                    self._check_move(item, item in parts, new.label, index, inside)
                elif not item.label:
                    self._check_stay(item)
                item.used = True
                return
        only = _only_part(new.items)
        after = self.signature[1] if self.signature is not None else []
        if isinstance(only, Group) and only.open == "{" and not self.judge.python and not inside:
            for entry in only.entries:
                self._argument(entry, index, supply, inside=True)
            return
        if isinstance(only, Token) and only.text == "undefined" and not inside:
            if index < len(after) and after[index] == "undefined":
                return
        for item in same_place:
            if not item.label:
                self._check_stay(item)
            item.used = True
            return self.judge._compare(item.items, new.items, self.path.at(new.label))
        raise _Refused("passes a value to the call that it did not get before")

    def _check_stay(self, item: _Supply) -> None:
        """An argument in its old place must have the same meaning there."""
        if self.signature is None:
            return
        before, after = self.signature
        if item.index < min(len(before), len(after)):
            was, now = before[item.index], after[item.index]
            both_objects = isinstance(was, tuple) and isinstance(now, tuple)
            if both_objects or (isinstance(was, str) and isinstance(now, str) and self._is_same(was, now)):
                return
        raise _Refused("leaves an argument in a place that has another meaning now")

    def _check_move(self, item: _Supply, is_part: bool, label: str | None, index: int, inside: bool) -> None:
        """Do the two signatures say that this value belongs in its new place?"""
        tokens = list(_tokens(item.items))
        if {word for token in tokens if token.kind == "name" for word in split_words(token.text)} & _SECRET:
            raise _Refused("moves a credential or an address to another argument")
        if any(_is_call(part) for part in _links(item.items)):
            raise _Refused("moves a call to another argument, which changes the order of the calls")
        before, after = self.signature or ([], [])
        was: Param | None = item.label
        if was is None and not is_part and item.index < len(before):
            was = before[item.index]
        now: Param | None = after[index] if index < len(after) and (inside or label is None) else None
        if inside:
            now = label if isinstance(now, tuple) and label in now else None
        elif label is not None:
            now = label if label in after else None
        if isinstance(was, str) and isinstance(now, str) and self._is_same(was, now):
            return
        raise _Refused("moves an argument to a place that the approved change does not give it")

    def _is_same(self, was: str, now: str) -> bool:
        """The same name, or the only name that changed."""
        if plain_name(was) == plain_name(now):
            return True
        old, new = ({*map(plain_name, _flat(names))} for names in self.signature or ([], []))
        return old - new == {plain_name(was)} and new - old == {plain_name(now)}


def _flat(names: Iterable[Param]) -> Iterator[str]:
    for name in names:
        yield from (name,) if isinstance(name, str) else name


def _supply(item: Entry, index: int) -> _Supply:
    only = _only_part(item.items)
    members = only.entries if isinstance(only, Group) and only.open == "{" else ()
    parts = tuple(_Supply(entry.label, 0, entry.items) for entry in members)
    return _Supply(item.label, index, item.items, parts=parts)


# --- Reading a chain ---


@dataclass(frozen=True)
class _Step:
    """One member. How it is read counts too: `x["a"]` stops if it is missing, and `x.get("a")` does not."""

    name: str
    access: str = ""  # Python: "index", "name" or "get"
    is_index: bool = False  # the first or last item of a list
    optional: bool = False  # `?.name`
    default: object = None  # of `.get("name", default)`
    at: int = field(default=0, compare=False)  # characters in the file
    part: int = field(default=0, compare=False)  # its place in the chain


@dataclass
class _Runs:
    """A chain as its first value, the calls in it, and the members before, between and after them."""

    head: Part
    steps: list[list[_Step]]
    groups: list[Group]


@dataclass(frozen=True)
class _Read:
    """A path in a response. With `is_each`, one value for every item of the list on the way."""

    steps: tuple[_Step, ...]
    is_each: bool = False

    def each(self) -> "_Read":
        return _Read(self.steps if self.is_each else (*self.steps, _Step("*", is_index=True)))


def _runs(chain: Chain, python: bool) -> _Runs:
    found = _Runs(chain.parts[0], [[]], [])
    for index, part in enumerate(chain.parts[1:], 1):
        run, name = found.steps[-1], _step(part)
        at = part.start if isinstance(part, Group) else part.at
        if name is not None:
            is_number = isinstance(part, Group) and next(_tokens(part.entries[0].items)).kind != "string"
            is_index = is_number and name in ("0", "-1")
            name = f"[{name}]" if is_number else name
            access = _access(part) if python else ""
            run.append(_Step(name, access, is_index, part.raw.startswith("?"), None, at, index))
            continue
        assert isinstance(part, Group)
        key = _literal_key(part)
        if python and run and run[-1] == _Step("get", "name") and key is not None:
            default = key_of(part.entries[1].items) if len(part.entries) > 1 else None
            run[-1] = _Step(key, "get", default=default, at=at, part=index - 1)
            continue
        found.groups.append(part)
        found.steps.append([])
    return found


def _access(part: Part) -> str:
    return "name" if isinstance(part, Token) else "index"


def _moved(
    old: "list[_Step]", new: "list[_Step]", pair: tuple[Path, Path], place: Place
) -> "tuple[list[_Step], list[_Step]] | None":
    """The members that differ, if the only difference is that the old path became the new one."""
    was, now = pair
    for start in range(len(old) - len(was) + 1):
        stop, rest = start + len(was), old[start + len(was) :]
        end = len(new) - len(rest)
        if end >= start and new[:start] == old[:start] and new[end:] == rest:
            if _fits(old[start:stop], was) and _fits(new[start:end], now) and _is_at(old[stop - 1], place):
                return old[start:stop], new[start:end]
    return None


def _fits(steps: "Sequence[_Step]", path: Path) -> bool:
    return len(steps) == len(path) and all(
        step.is_index if name == "*" else step.name == name for step, name in zip(steps, path, strict=True)
    )


def _is_at(step: "_Step", place: Place) -> bool:
    return place.window is None or place.start <= step.at < place.end


def _reads_as_well(was: "Sequence[_Step]", now: "Sequence[_Step]", is_condition: bool) -> bool:
    """Does a missing value still do what it did? `found.items` of a mapping is a method and never missing."""
    leaf = was[-1]
    if leaf.default != now[-1].default or was[0].optional > now[0].optional:
        return False
    for index, step in enumerate(now):
        if step.access == "get" and (
            leaf.access != "get" or (step is not now[-1] and step.default not in _EMPTY)
        ):
            return False
        if step.access == "name" and (leaf.access != "name" or step.name in _METHODS):
            return False
        if step.optional and is_condition and (index or not was[0].optional):
            return False
    return True


_EMPTY = {None, *(key_of(Tree(True).items(Source(text, True).tokens[:-1])) for text in ("{}", "None"))}
_METHODS = {*dir(dict), *dir(list)}


def _step(part: Part) -> str | None:
    """The member in `.name`, `["name"]` or `[0]`. None for a call or a computed member."""
    if isinstance(part, Token):
        return part.text
    if part.open != "[" or len(part.entries) != 1:
        return None
    items, sign = part.entries[0].items, ""
    if len(items) == 2 and _is_op(items[0], "-"):
        items, sign = items[1:], "-"
    only = _only_part(items)
    return sign + only.text if isinstance(only, Token) and only.kind in ("string", "number") else None


def _literal_key(call: Group) -> str | None:
    """`fee` in `.get("fee")` and `.get("fee", 0)`."""
    if call.open != "(" or not 1 <= len(call.entries) <= 2 or any(item.label for item in call.entries):
        return None
    only = _only_part(call.entries[0].items)
    return only.text if isinstance(only, Token) and only.kind == "string" else None


def _only_part(items: Items) -> Part | None:
    """The value, if there is one and nothing is done with it."""
    chain = items[0] if len(items) == 1 else None
    return chain.parts[0] if isinstance(chain, Chain) and len(chain.parts) == 1 else None


def _same(first: Sequence[Part], second: Sequence[Part]) -> bool:
    return Chain(tuple(first), 0, 0).key == Chain(tuple(second), 0, 0).key


def _head(chain: Chain) -> str:
    head = chain.parts[0]
    return head.text if isinstance(head, Token) else "an expression"


def _tokens(items: Items) -> Iterator[Token]:
    """Every name, value and operator, at any depth."""
    for item in items:
        for part in item.parts if isinstance(item, Chain) else (item,):
            if isinstance(part, Token):
                yield part
            else:
                for entry in part.entries:
                    yield from _tokens(entry.items)


def _links(items: Items) -> Iterator[Part]:
    """What is done with a value: members, indexes and calls, at any depth."""
    for item in items:
        if isinstance(item, Chain):
            yield from item.parts[1:]
            for part in item.parts:
                if isinstance(part, Group):
                    for entry in part.entries:
                        yield from _links(entry.items)
