"""Check that names in a reviewed pack exist in the two npm tarballs. v1 has no automatic TypeScript diff."""

import re

from sma.detect.archives import read_declarations


def find_symbols(old: bytes, new: bytes, probes: list[list[str]]) -> list[list[bool]]:
    """For each `[dotted name, module, ...]`: is it declared in the old and in the new package?"""
    packages = [read_declarations(data) for data in (old, new)]
    return [
        [any(_declares(files, module, name) for module in modules) for files in packages]
        for name, *modules in probes
    ]


def _declares(files: dict[str, str], module: str, name: str) -> bool:
    inside = module.partition("/")[2] if not module.startswith("@") else "/".join(module.split("/")[2:])
    own = [text for path, text in files.items() if inside and _stem(path) in (inside, f"{inside}/index")]
    texts = own or list(files.values())
    # Every part of a dotted name has to be declared in one file, since the parts may be nested blocks.
    return any(all(_declared(text, part) for part in name.split(".")) for text in texts)


def _stem(path: str) -> str:
    return re.sub(r"\.d\.[mc]?ts$", "", path)


def _declared(text: str, name: str) -> bool:
    word = rf"(?<![\w$]){re.escape(name)}(?![\w$])"
    keywords = r"(?:class|interface|namespace|module|type|enum|function|const|let|var|as|import)"
    # Bounded, and white space is never given back: the time must not grow with the square of the text.
    after = r"\s*+(?:<[^\n]{0,500}>\s*+)?(?:\?\s*+)?[(:]"
    return re.search(rf"\b{keywords}\s+{word}|{word}{after}", text) is not None
