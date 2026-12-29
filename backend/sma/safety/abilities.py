"""What new code can reach. This half of the gate is an allowlist.

A list of forbidden names is never complete, so the main rule is about words: an edit may use names that the
file already uses, names that the approved change states, names that it defines itself, and a short list of
harmless ones. Everything else is reported. On top of that, the ways to use a known name for something new are
counted: another name for a module, a computed member, a new address for a request, a weaker TLS check.
"""

import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import InitVar, dataclass, field
from typing import Literal

from sma.safety.tokens import Source, Token, fold, is_word, pairs, render, takes_brackets

_WORD = re.compile(r"[\w$]+")

_HARMLESS = frozenset(
    # Python built-ins without access to files, modules or code.
    "abs all any bool bytes dict enumerate filter float frozenset int isinstance issubclass iter len"
    " list map max min next print range repr reversed round set sorted str sum tuple zip self cls"
    " NotImplemented Exception ValueError TypeError KeyError IndexError AttributeError RuntimeError"
    " LookupError NotImplementedError StopIteration TimeoutError ArithmeticError ZeroDivisionError"
    " property staticmethod classmethod dataclass field"
    # Methods of text, numbers, lists and mappings, in both languages.
    " append extend insert pop get items keys values update setdefault copy clear sort index count"
    " split rsplit splitlines strip lstrip rstrip lower upper title join replace startswith endswith"
    " removeprefix removesuffix isdigit isalpha isalnum zfill format encode decode add discard union"
    " intersection difference map filter reduce forEach find findIndex findLast some every flat"
    " flatMap includes indexOf lastIndexOf slice splice push shift unshift concat reverse at entries"
    " fromEntries assign from of isArray has set size length trim trimStart trimEnd padStart padEnd"
    " startsWith endsWith toLowerCase toUpperCase replaceAll localeCompare toString toFixed toJSON"
    " stringify parse then catch finally resolve reject allSettled"
    # Dates and exact numbers.
    " datetime date time timedelta timezone utc UTC now utcnow today fromtimestamp timestamp isoformat"
    " fromisoformat strftime strptime combine astimezone total_seconds days seconds hours minutes"
    " weeks year month day hour minute second tzinfo decimal Decimal quantize ROUND_HALF_UP"
    " tz timespec toISOString getTime floor ceil trunc min max abs"
    # What a response holds.
    " get post put patch delete head options json text content status status_code statusText headers"
    " ok body data raise_for_status"
    # JavaScript globals without access to files, modules, code or the network.
    " undefined null true false NaN Infinity Array Boolean Date Error JSON Map Math Number Object"
    " Promise Set String TypeError RangeError BigInt parseInt parseFloat isNaN isFinite isInteger"
    " encodeURIComponent URLSearchParams console log info warn error message name"
    # Types.
    " typing typing_extensions enum Enum StrEnum IntEnum Any Optional Union Literal TypedDict"
    " NamedTuple cast Mapping Sequence Iterable Iterator Callable annotations __future__ any unknown"
    " never object string number boolean symbol bigint Record Partial Required Readonly Pick Omit"
    " ReturnType Awaited NonNullable".split()
)
# Modules that reach files, processes, code or raw connections. No edit adds another use of one.
_POWERFUL = frozenset(
    "asyncio atexit base64 binascii builtins cffi code codecs codeop concurrent ctypes dill fcntl"
    " ftplib gc glob http importlib inspect io marshal mmap multiprocessing nt operator os pathlib pdb"
    " pickle pkgutil platform posix pty pwd resource runpy select shelve shlex shutil signal site"
    " smtplib socket socketserver sqlite3 ssl string subprocess sys sysconfig telnetlib tempfile"
    " threading types webbrowser winreg xmlrpc zipimport child_process cluster crypto dgram dns fs"
    " https inspector module net node-pty perf_hooks process repl stream tls tty v8 vm wasi"
    " worker_threads zlib".split()
)
# These run or place code that is written in their arguments, which is judged like any other code.
_RUNNERS = frozenset(
    "asyncio concurrent threading select signal string types io http"
    " setTimeout setInterval setImmediate document module".split()
)
_TIMERS = frozenset({"setTimeout", "setInterval", "setImmediate"})
_POWERFUL_GLOBALS = {
    True: frozenset({"getattr", "setattr", "globals", "locals", "vars", "open", "compile", "breakpoint"}),
    False: frozenset(
        "process window globalThis global self document navigator location require module Deno Bun"
        " setTimeout setInterval setImmediate".split()
    ),
}
_HTTP_MODULES = frozenset(
    "requests httpx httpx2 aiohttp urllib urllib3 niquests pycurl httplib2 axios got ky superagent"
    " node-fetch cross-fetch isomorphic-fetch undici ofetch jquery".split()
)
# Methods that send something. `get` and `delete` are also methods of a mapping, so they count only after the
# name of an HTTP library, in `content`.
_SENDS = frozenset("post put patch request send stream urlopen urlretrieve ajax sendBeacon".split())
_READS = frozenset({"get", "delete", "head", "options"})
_ADDRESS_KEYS = frozenset(
    "url uri baseURL baseUrl base_url api_base host hostname proxy proxies prefixUrl".split()
)
_TEXT_CALLS = frozenset("str String quote quote_plus encodeURIComponent format int Number".split())
_TLS = frozenset(
    "verify verify_ssl ssl_verify ssl_context ssl rejectUnauthorized strictSSL check_hostname verify_mode"
    " cert_reqs checkServerIdentity trust_env insecure".split()
)


_FAR = 500  # tokens to look ahead for the end of a short construct


@dataclass
class Code:
    """One version of the file and what the rules need to know about it."""

    source: InitVar[Source]
    python: bool = field(init=False)
    tokens: list[Token] = field(init=False)
    owner: list[int] = field(init=False)  # index of the bracket around each token, or -1
    partner: dict[int, int] = field(init=False)
    opened: dict[int, int] = field(init=False)  # the same from the closing bracket
    imports: set[int] = field(default_factory=set)  # tokens of import statements
    origin: dict[str, str] = field(default_factory=dict)  # local name -> module
    clients: set[str] = field(default_factory=set)  # variables that hold a client of an HTTP library
    where: dict[str, list[int]] = field(default_factory=dict)  # the places of each name
    members: set[int] = field(default_factory=set)  # imported names, which are looked up in a module
    bound: Counter[str] = field(default_factory=Counter)
    # The same without plain assignments: parameters, loops, `as` and patterns.
    bound_oddly: Counter[str] = field(default_factory=Counter)
    parameters: set[int] = field(default_factory=set)  # brackets that hold parameters

    def __post_init__(self, source: Source) -> None:
        self.python, self.tokens = source.python, source.tokens
        self.partner = pairs(self.tokens)
        self.opened = {end: start for start, end in self.partner.items()}
        for index, token in enumerate(self.tokens):
            if token.kind == "name":
                self.where.setdefault(token.text, []).append(index)
        self.owner = _owners(self.tokens, self.partner)
        if self.python:
            _read_python_names(self)
        else:
            _read_script_names(self)
        _follow_clients(self)

    def text(self, index: int) -> str:
        """The operator or name at this place. A string is never mistaken for one."""
        if 0 <= index < len(self.tokens) and self.tokens[index].kind != "string":
            return self.tokens[index].text
        return ""

    def is_name(self, index: int) -> bool:
        inside = 0 <= index < len(self.tokens)
        return inside and self.tokens[index].kind == "name" and not is_word(self.tokens[index], self.python)

    def find(self, text: str, start: int, far: int = _FAR) -> int:
        """The next place of an operator or word, or `start` if it is not near."""
        stop = min(start + far, len(self.tokens))
        return next((index for index in range(start, stop) if self.text(index) == text), start)

    def bind(self, index: int, oddly: bool = True) -> None:
        if self.is_name(index) and self.text(index - 1) != ".":
            self.bound[self.text(index)] += 1
            self.bound_oddly[self.text(index)] += oddly


def new_abilities(before: Source, after: Source, stated: str, bases: Sequence[str]) -> list[str]:
    """Descriptions of what `after` can do and `before` could not.

    `stated` is what the approved change says; `bases` are the addresses of the API.
    """
    old, new = Code(before), Code(after)
    known = set(_WORD.findall(before.text)) | set(_WORD.findall(stated)) | _HARMLESS
    addresses = known | {word for base in bases for word in _WORD.findall(base)}
    found = [f"an unknown name {name[:60]!r}" for name in list(dict.fromkeys(_unknown_names(new, known)))[:5]]
    said = set(_WORD.findall(stated))
    uses = _powerful_uses(new, old.bound) - _powerful_uses(old, old.bound)
    found += [f"a new use of {name!r}" for name in sorted({name for name, _ in uses})]
    aliases = _aliases(new) - _aliases(old)
    found += [f"another name for {name!r}" for name in sorted(aliases) if name not in said]
    # `session.get` may become `session.post`. On its own, `x.get` could also read a mapping.
    sends = _sends(new, said) - _sends(old, said)
    if sends > 0 and sends > _reads(old) - _reads(new):
        found.append("an extra network call")
    if _computed_members(new) - _computed_members(old):
        found.append("a computed member name")
    if any(
        not text.endswith(("=True", ":true", ":True")) for text in _tls_settings(new) - _tls_settings(old)
    ):
        found.append("a weaker TLS check")
    if _changes_an_address(old, new, addresses, said, bases):
        found.append("a new address for a network call")
    if _inputs(new, old.bound) - _inputs(old, old.bound):
        found.append("a new input for a call that reaches files or processes")
    return found


# --- Names ---


def _unknown_names(code: Code, known: set[str]) -> Iterator[str]:
    for index, token in enumerate(code.tokens):
        if token.kind == "string":
            # `x["name"]` reads a member in JavaScript.
            if not code.python and _is_index_key(code, index):
                yield from (word for word in _WORD.findall(token.text) if word not in known)
            continue
        if not code.is_name(index) or token.text in known:
            continue
        if token.text not in code.bound or _is_member(code, index):
            yield token.text


def _is_member(code: Code, index: int) -> bool:
    """The name is looked up in an object or a module, or names an option. Defining it changes nothing."""
    before, after = code.text(index - 1), code.text(index + 1)
    if before == "." or index in code.members:
        return True
    listed = before in ("(", "{", ",")
    if code.python:
        return listed and after == "=" and code.owner[index] not in (-1, *code.parameters)
    in_braces = code.owner[index] >= 0 and code.text(code.owner[index]) == "{"
    return listed and in_braces and before != "(" and after in (":", ",", "}", "=", "(", "?", "as")


def _is_index_key(code: Code, index: int) -> bool:
    start = index - 1
    return (
        code.text(start) == "["
        and code.text(index + 1) == "]"
        and start > 0
        and takes_brackets(code.tokens[start - 1], code.python)
    )


def _references(code: Code) -> Iterator[int]:
    """Names that are read: not members, keys, options or parts of an import."""
    for index, token in enumerate(code.tokens):
        if token.kind == "name" and index not in code.imports and code.text(index - 1) != ".":
            is_key = code.text(index + 1) == (":" if not code.python else "=") and _is_member(code, index)
            if not is_key:
                yield index


def _powerful(code: Code, own: Counter[str]) -> Iterator[int]:
    """`own` are names that the old code defined, such as a variable called `document`."""
    names = {name for name, module in code.origin.items() if _top(module) in _POWERFUL}
    names |= _POWERFUL_GLOBALS[code.python] - own.keys()
    return (index for index in _references(code) if code.text(index) in names)


def _powerful_uses(code: Code, own: Counter[str]) -> Counter[tuple[str, str]]:
    """The name and the whole of `os.environ["KEY"]`, since another key is another secret."""
    found: Counter[tuple[str, str]] = Counter()
    for index in _powerful(code, own):
        name, end = code.text(index), _end_of_chain(code, index)
        if name in _TIMERS and code.text(index + 1) == "(":
            # `setTimeout("code")` runs the text.
            end = _end_of_value(code, index + 2)
            is_code = end == index + 3 or any(code.text(i) in ("=>", "function") for i in range(index, end))
            end = index + 1 if is_code and code.tokens[index + 2].kind != "string" else end
        elif name in _RUNNERS or _top(code.origin.get(name, "")) in _RUNNERS:
            end = index + 1
        found[name, render(fold(code.tokens[index:end], code.python))] += 1
    return found


def _end_of_chain(code: Code, index: int) -> int:
    end = index + 1
    while code.text(end) in (".", "(", "["):
        end = code.partner.get(end, end) + 1 if code.text(end) != "." else end + 2
    return end


def _aliases(code: Code) -> Counter[str]:
    """`f = requests.post` or `call(fetch)`: the name can then send something without being seen."""
    found: Counter[str] = Counter()
    functions = {"fetch"} if not code.python else set()
    modules = {name for name, module in code.origin.items() if _top(module) in _HTTP_MODULES}
    for index in _references(code):
        name, after = code.text(index), code.text(index + 1)
        if (name in functions and after != "(") or (name in modules and after not in (".", "(")):
            found[name] += 1
    for index, token in enumerate(code.tokens):
        if token.kind == "name" and code.text(index - 1) == "." and code.text(index + 1) != "(":
            of_module = code.text(index - 2) in modules and code.text(index - 3) != "."
            verbs = _READS | _SENDS if of_module else _SENDS - {"request"}
            if token.text in verbs and index not in code.imports:
                found[token.text] += 1
    return found


def _sends(code: Code, stated: set[str]) -> int:
    return sum(code.text(start - 1) not in stated for start in _send_calls(code))


def _reads(code: Code) -> int:
    called = (code.text(start - 1) for start in code.partner if code.text(start - 2) == ".")
    return sum(name in _READS for name in called)


def _send_calls(code: Code) -> Iterator[int]:
    """The opening bracket of every call that sends something."""
    senders = {name for name, module in code.origin.items() if _top(module) in _HTTP_MODULES} | code.clients
    for start in code.partner:
        name = code.text(start - 1)
        if code.text(start) != "(" or not code.is_name(start - 1):
            continue
        if code.text(start - 2) == ".":
            of_module = code.text(start - 3) in senders
            if name in _SENDS or (of_module and name in _READS):
                yield start
        elif name in senders or name in ("fetch", "urlopen"):
            yield start


def _computed_members(code: Code) -> Counter[str]:
    """`x[name]` and `{ [name]: y }` in JavaScript, where the name of the member is not written out."""
    found: Counter[str] = Counter()
    if code.python:
        return found
    for start, end in code.partner.items():
        if code.text(start) != "[" or end == start + 1:
            continue
        if end == start + 2 and code.tokens[start + 1].kind in ("string", "number"):
            continue
        in_pattern = code.text(end + 1) in (":", "(") and code.text(start - 1) in ("{", ",")
        if in_pattern or (start and takes_brackets(code.tokens[start - 1], False)):
            found[render(code.tokens[start : end + 1])] += 1
    return found


def _tls_settings(code: Code) -> Counter[str]:
    """`verify=False` and `"verify": False`, with the value as it is written."""
    found: Counter[str] = Counter()
    for index, token in enumerate(code.tokens):
        if (
            token.kind in ("name", "string")
            and token.text in _TLS
            and code.text(index + 1) in ("=", ":", "]")
        ):
            start = index + 1 + (code.text(index + 1) == "]")
            stop = _end_of_value(code, start + 1)
            found[token.text + render(code.tokens[start:stop])] += 1
    return found


def _inputs(code: Code, own: Counter[str]) -> Counter[str]:
    """What the names in the arguments of powerful calls hold, and the names that those are made of."""
    found: Counter[str] = Counter()
    waiting: list[tuple[int, int]] = []
    for index in _powerful(code, own):
        if _top(code.origin.get(code.text(index), code.text(index))) not in _RUNNERS:
            waiting.append((index + 1, _end_of_chain(code, index)))
    done: set[str] = set()
    while waiting:
        for index in range(*waiting.pop()):
            name = code.text(index)
            if code.is_name(index) and name not in done and code.text(index - 1) != ".":
                done.add(name)
                found[f"{name} bound"] = code.bound_oddly[name]
                for span in assigned(code, name):
                    found[render(fold(code.tokens[span[0] : span[1]], code.python))] += 1
                    waiting.append(span)
    return found


# --- Addresses ---

# What a piece of an address can still change. The first piece names the host. The next one can continue the
# host name, as in "https://api.example.com" + ".evil.com", until a slash. After that the host is fixed.
Role = Literal["host", "next", "path"]


@dataclass
class _Addresses:
    found: list[tuple[Role, list[Token]]] = field(default_factory=list)
    names: set[str] = field(default_factory=set)


def _changes_an_address(
    old: Code, new: Code, known: set[str], stated: set[str], bases: Sequence[str]
) -> bool:
    after = _addresses(new, stated, set())
    before = _addresses(old, stated, after.names)
    if any(new.bound_oddly[name] > old.bound_oddly[name] for name in after.names):
        return True
    seen = Counter(render(item) for _, item in before.found)
    hosts = {render(_pieces(item)[0]) for role, item in before.found if role == "host"}
    calls = _TEXT_CALLS | {
        item[index - 1].text
        for _, item in before.found
        for index in range(1, len(item))
        if item[index].text == "("
    }
    for role, item in after.found:
        text = render(item)
        if seen[text]:
            seen[text] -= 1
        elif not _is_plain(item, known, calls) or not _keeps_host(role, item, hosts, new, bases):
            return True
    return False


def _keeps_host(role: Role, item: list[Token], hosts: set[str], code: Code, bases: Sequence[str]) -> bool:
    first = _pieces(item)[0]
    text = first[0].text if len(first) == 1 and first[0].kind == "string" else None
    if role == "path":
        return True
    if text is not None:
        inside = re.match(r"[/?][^/\\]|/$", text) is not None
        if role == "next":
            return inside
        return inside or any(re.match(rf"{re.escape(base.rstrip('/'))}(?:[/?]|$)", text) for base in bases)
    if render(first) in hosts:
        return True
    # A new variable is fine: what it holds is judged in its place.
    return len(first) == 1 and bool(assigned(code, first[0].text))


def _pieces(item: list[Token]) -> list[list[Token]]:
    """The parts of `a + "b" + c`. Never empty."""
    parts: list[list[Token]] = [[]]
    depth = 0
    for token in item:
        if token.kind == "op":
            depth += (token.text in ("(", "[", "{")) - (token.text in (")", "]", "}"))
        if token.kind == "op" and token.text == "+" and depth == 0:
            parts.append([])
        else:
            parts[-1].append(token)
    nothing = [Token("string", "")]
    return [part for part in parts if part and (len(part) > 1 or part[0].shown() != '""')] or [nothing]


def _addresses(code: Code, stated: set[str], more_names: set[str]) -> _Addresses:
    """Every expression that an address of a network call is made of, and the names in them.
    `more_names` are followed even if no address uses them."""
    waiting: list[tuple[Role, tuple[int, int]]] = [
        ("path", span) for name in sorted(more_names) for span in assigned(code, name)
    ]
    for start in _send_calls(code):
        name, first = code.text(start - 1), _end_of_value(code, start + 1)
        if name == "send":
            continue  # `res.send(data)`: what is sent, not where
        if name in ("request", "stream") and code.text(first) == ",":
            waiting.append(("host", (first + 1, _end_of_value(code, first + 1))))
        elif code.text(start + 2) != "=" or not code.python:
            waiting.append(("host", (start + 1, first)))
    for index, token in enumerate(code.tokens):
        if token.kind in ("name", "string") and token.text in _ADDRESS_KEYS - stated:
            place = index + 1 + (code.text(index + 1) == "]")
            if code.text(place) in ("=", ":") and code.owner[place] >= 0 or code.text(place - 1) == "]":
                waiting.append(("host", (place + 1, _end_of_value(code, place + 1))))
    result = _Addresses()
    done: set[tuple[str, tuple[int, int]]] = set()
    followed: set[tuple[str, str]] = set()
    while waiting:
        role, span = waiting.pop()
        if (role, span) in done or span[0] >= span[1]:
            continue
        done.add((role, span))
        if code.text(span[0]) == "{":
            continue  # an object with options: its address is found by the name of the key
        item = fold(code.tokens[span[0] : span[1]], code.python)
        result.found.append((role, item))
        for name, inner in _names_in(item, role):
            result.names.add(name)
            if (name, inner) not in followed:
                followed.add((name, inner))
                waiting += [(inner, value) for value in assigned(code, name)]
    return result


def _names_in(item: list[Token], role: Role) -> Iterator[tuple[str, Role]]:
    """The names in an address, and what each of them can change."""
    for piece in _pieces(item):
        for index, token in enumerate(piece):
            is_call = index + 1 < len(piece) and piece[index + 1].text == "("
            if token.kind == "name" and not is_call:
                yield token.text, role
        if role == "host":
            literal = piece[0].text if piece[0].kind == "string" else ""
            role = "path" if re.search(r"[^:/][/?]", literal) else "next"
        elif role == "next" and piece[0].kind == "string" and re.match(r"[/?]", piece[0].text):
            role = "path"


def assigned(code: Code, name: str) -> list[tuple[int, int]]:
    """The values that plain assignments give to this name, or to a member with this name."""
    found = []
    for index in code.where.get(name, ()):
        if _is_member(code, index) and code.text(index - 1) != ".":
            continue
        start = index + 1
        if code.text(start) == ":":
            # An annotation: `url: str = ...`
            start = code.find("=", start, 12)
        if code.text(start) in ("=", ":=", "+=", "||=", "??=", "&&="):
            found.append((start + 1, _end_of_value(code, start + 1)))
    return found


def _is_plain(item: list[Token], known: set[str], calls: frozenset[str] | set[str]) -> bool:
    """Only names, known words, `+`, and calls that turn a value into text. No slices, loops or choices."""
    for index, token in enumerate(item):
        before = item[index - 1] if index else None
        if token.kind == "string":
            if any(word not in known and not word.isdigit() for word in _WORD.findall(token.text)):
                return False
        elif token.kind == "number":
            if before is not None and before.text == "[":
                return False
        elif token.kind == "op":
            if token.text not in ("+", ".", "(", ")", ",", "[", "]"):
                return False
            if (
                token.text == "("
                and before is not None
                and before.kind == "name"
                and before.text not in calls
            ):
                return False
            if token.text == "[" and (index + 1 == len(item) or item[index + 1].kind != "string"):
                return False
    return True


# --- Structure ---


def _top(module: str) -> str:
    return re.split(r"[./]", module.removeprefix("node:"), maxsplit=1)[0]


def _owners(tokens: list[Token], partner: dict[int, int]) -> list[int]:
    owners: list[int] = []
    waiting: list[int] = []
    for index in range(len(tokens)):
        if waiting and partner.get(waiting[-1]) == index:
            waiting.pop()
        owners.append(waiting[-1] if waiting else -1)
        if index in partner:
            waiting.append(index)
    return owners


def _end_of_value(code: Code, start: int) -> int:
    """The end of an expression: a comma, a bracket that was open before it, or the end of the statement."""
    index = start
    while index < len(code.tokens):
        text = code.text(index)
        if text in (",", ";", ")", "]", "}"):
            break
        if index > start and not code.python and code.tokens[index].line > code.tokens[index - 1].line:
            joins = text in (".", "+", "?", ":", "||", "&&", "??", "(", "[") or code.text(index - 1) in (
                *("+", "=", "?", ":", "||", "&&", "??", "=>", "."),
            )
            if not joins:
                break
        index = code.partner.get(index, index) + 1
    return index


def _read_python_names(code: Code) -> None:
    index = 0
    while index < len(code.tokens):
        text, start = code.text(index), index
        begins = index == 0 or code.text(index - 1) in (";", ":")
        if text in ("import", "from") and begins and code.owner[index] == -1:
            while index < len(code.tokens) and not (code.owner[index] == -1 and code.text(index) == ";"):
                index += 1
            _python_import(code, start, index)
            continue
        if text == "as":
            code.bind(index + 1)
            if code.text(index + 1) == "(":
                _bind_all(code, index + 1, code.partner[index + 1])
        elif text == "for":
            stop = code.find("in", index)
            _bind_all(code, index, stop)
        elif text in ("def", "class"):
            code.bind(index + 1)
            opened = code.find("(", index)
            if text == "def" and opened in code.partner:
                code.parameters.add(opened)
                for i in range(opened + 1, code.partner[opened]):
                    if code.owner[i] == opened and code.text(i - 1) in ("(", ",", "*", "**"):
                        code.bind(i)
        elif text == "case" and begins:
            stop = code.find(":", index)
            for i in range(index + 1, stop):
                code.bind(i)
        elif text == "lambda":
            for i in range(index + 1, min(index + _FAR, len(code.tokens))):
                if code.text(i) == ":" and code.owner[i] == code.owner[index]:
                    break
                if code.owner[i] == code.owner[index] and code.text(i - 1) in ("lambda", ",", "*", "**"):
                    code.bind(i)
        elif text == ":=":
            code.bind(index - 1, oddly=False)
        elif text == "=" and code.owner[index] == -1:
            _python_assignment(code, index)
        index += 1


def _python_assignment(code: Code, index: int) -> None:
    start = index
    while start and not (code.owner[start - 1] == -1 and code.text(start - 1) in (";", ":", "=")):
        start -= 1
    if code.text(start - 1) == ":" and code.is_name(start - 2) and code.text(start - 3) in ("", ";", ":"):
        code.bind(start - 2, oddly=False)
    simple = index == start + 1
    for item in range(start, index):
        if code.text(item + 1) not in (".", "["):
            code.bind(item, oddly=not simple)


def _bind_all(code: Code, start: int, stop: int) -> None:
    for index in range(start, stop):
        if code.text(index + 1) not in (".", "[", ":"):
            code.bind(index)


def _python_import(code: Code, start: int, stop: int) -> None:
    code.imports |= set(range(start, stop))
    module = ""
    index = start + 1
    if code.text(start) == "from":
        while index < stop and code.text(index) != "import":
            module += code.text(index)
            index += 1
        index += 1
    while index < stop:
        first = index
        while index < stop and code.text(index) not in (",", "as", "(", ")", ";"):
            index += 1
        name = "".join(code.text(i) for i in range(first, index))
        if name:
            code.members |= set(range(first, index))
            local = name.split(".")[0]
            if code.text(index) == "as":
                local = code.text(index + 1)
                index += 2
            code.origin[local] = module or name
            code.bound[local] += 1
            code.bound_oddly[local] += 1
        index += 1


def _follow_clients(code: Code) -> None:
    """`session = requests.Session()`: calls on this name send something too."""
    for index in range(1, len(code.tokens) - 1):
        name = ""
        if code.text(index) == "=" and code.is_name(index - 1):
            name, start, stop = code.text(index - 1), index + 1, -1
        elif code.text(index) == "as" and code.text(index - 1) == ")" and index not in code.imports:
            start = code.opened[index - 1]
            while code.text(start - 1) == "." or code.is_name(start - 1):
                start -= 1
            name, stop = code.text(index + 1), index
        if not name or _top(code.origin.get(code.text(start), "")) not in _HTTP_MODULES:
            continue
        stop = _end_of_value(code, start) if stop < 0 else stop
        made_by = code.text(code.opened.get(stop - 1, 0) - 1)
        if code.text(stop - 1) == ")" and made_by not in _SENDS | _READS | {"fetch", "", ")"}:
            code.clients.add(name)


def imported_modules(tokens: Sequence[Token]) -> set[str]:
    """Every module that Python code imports, wherever the statement stands."""
    found: set[str] = set()
    for index, token in enumerate(tokens):
        if token != Token("name", "import", token.line):
            continue
        start = index
        while (
            start and tokens[start - 1].text not in (";", ":", "from") and tokens[start - 1].kind != "string"
        ):
            start -= 1
        if start and tokens[start - 1].text == "from":
            found.add("".join(item.text for item in tokens[start:index]))
            continue
        name = ""
        for item in tokens[index + 1 :]:
            if item.text in (",", "as", ";"):
                found |= {name} - {""}
                name = "" if item.text == "," else "\0"
            elif not name.startswith("\0"):
                name += item.text
            if item.text == ";":
                break
    return {name for name in found if not name.startswith("\0")}


def _read_script_names(code: Code) -> None:
    for index in range(len(code.tokens)):
        text = code.text(index)
        if text == "import" and code.text(index + 1) not in ("(", "."):
            _script_import(code, index)
        elif text in ("const", "let", "var"):
            _script_declaration(code, index + 1)
        elif text in ("function", "class", "interface", "type", "enum", "namespace"):
            code.bind(index + 1 + (code.text(index + 1) == "*"))
        elif text == "=>":
            _script_parameters(code, index - 1)
        elif text == "=" and code.text(index - 1) in ("]", "}"):
            opened = code.opened[index - 1]
            if code.text(opened - 1) not in ("const", "let", "var") and code.text(opened - 1) in (
                "",
                ";",
                "(",
                "}",
            ):
                _bind_all_script(code, opened, index - 1)
        if text == "(" and code.text(code.partner.get(index, -1) + 1) in ("{", ":"):
            named = code.is_name(index - 1) or code.text(index - 1) in ("function", "catch", "constructor")
            if named and code.text(index - 1) not in ("if", "for", "while", "switch"):
                _script_parameters(code, code.partner[index])


def _script_import(code: Code, start: int) -> None:
    stop = start + 1
    while stop < min(len(code.tokens), start + 2000) and code.tokens[stop].kind != "string":
        stop += 1
    if stop >= len(code.tokens) or code.tokens[stop].kind != "string":
        return
    module = code.tokens[stop].text
    code.imports |= set(range(start, stop + 1))
    for index in range(start + 1, stop):
        if not code.is_name(index):
            continue
        in_braces = code.owner[index] > start
        if code.text(index + 1) == "as":
            code.members.add(index)
            continue
        if in_braces and code.text(index - 1) != "as":
            code.members.add(index)
        code.origin[code.text(index)] = module
        code.bound[code.text(index)] += 1
        code.bound_oddly[code.text(index)] += 1


def _script_declaration(code: Code, index: int) -> None:
    while index < len(code.tokens):
        if code.text(index) in ("{", "["):
            stop = code.partner[index]
            names = _bind_all_script(code, index, stop)
        else:
            stop = index
            names = [code.text(index)] if code.is_name(index) else []
            code.bind(index, oddly=code.text(index + 1) in ("of", "in"))
        at = stop + 1
        while at < min(stop + _FAR, len(code.tokens)) and code.text(at) not in (
            "=",
            ",",
            ";",
            "of",
            "in",
            ")",
            "}",
        ):
            if code.tokens[at].line > code.tokens[at - 1].line:
                break
            at = code.partner.get(at, at) + 1
        if code.text(at) == "=":
            if code.text(at + 1) == "require" and code.text(at + 2) == "(" and at + 3 < len(code.tokens):
                code.origin |= dict.fromkeys(names, code.tokens[at + 3].text)
            at = _end_of_value(code, at + 1)
        if code.text(at) != ",":
            return
        index = at + 1


def _bind_all_script(code: Code, start: int, stop: int) -> list[str]:
    names = []
    for index in range(start, stop):
        # In `{ a: b }` only `b` gets a value. Default values are over-counted, which is harmless here.
        if code.is_name(index) and code.text(index + 1) not in (":", "(", "."):
            code.bind(index)
            names.append(code.text(index))
    return names


def _script_parameters(code: Code, last: int) -> None:
    """`last` is the closing bracket of the list, or the one parameter in `x => ...`."""
    if code.is_name(last):
        code.bind(last)
        return
    opened = code.opened.get(last)
    if code.text(last) != ")" or opened is None:
        return
    code.parameters.add(opened)
    for index in range(opened + 1, last):
        if code.owner[index] == opened and code.text(index - 1) in ("(", ",", "..."):
            code.bind(index)
        elif (
            code.text(index) in ("{", "[")
            and code.owner[index] == opened
            and code.text(index - 1) in ("(", ",")
        ):
            _bind_all_script(code, index, code.partner[index])
