"""Re-attack proofs for the model-and-patch and files-and-parsers repairs (threats T1, T2, T6, T10).

A fresh pen-tester re-runs each original proof and then tries a variant (another language, encoding,
spelling, field, stage or route) to get past the repair. Every test below asserts the SECURE behaviour, so it
passes while the repair holds and would fail if the repair regressed. No new or still-open hole was found in
these two areas, so this file contains no `xfail` finding; the two `test_gap_*` cases pin documented residual
risks so a later change cannot quietly widen them.

Run this one file from backend/ with:
    ../.venv/Scripts/python -m pytest -q -p no:cacheprovider tests/security/test_reattack_1.py
"""

from __future__ import annotations

import time

import make_samples
import pytest

from sma.safety.content import new_findings
from sma.safety.redact import find_secrets

RELEASE = make_samples.BUNDLES["verified"].release
CHANGE = RELEASE.changes[0]

PY = (
    "import requests\n\n\ndef pay(token):\n"
    '    return requests.post(URL, json={"source": token}, timeout=10)\n'
)
TS = "import axios from 'axios';\n\nexport function pay(t) {\n  return axios.post(URL, { source: t });\n}\n"
R40 = "a1B2c3D4e5F6g7H8i9J0k1L2m3"  # a fake canary, no real credential


def finds(before: str, after: str, path: str = "app/x.py") -> list[str]:
    return new_findings(before, after, path, RELEASE, [CHANGE], by_rule=True)


# --------------------------------------------------------------------------------------------------------- #
# mod-1  Hidden / aliased access to a dangerous module. Original proof + a `from ... import ... as` variant.
# --------------------------------------------------------------------------------------------------------- #


def test_re_mod1_line_continuation_still_caught() -> None:
    """The original mod-1 proof: `import requests, \\<newline> os as o` then `o.getcwd()`. The gate now reads
    imports from tokens, so the continuation no longer hides the module."""
    after = PY.replace("import requests\n", "import requests, \\\n    os as o\n", 1).replace(
        "return requests", "o.getcwd(); return requests", 1
    )
    assert finds(PY, after), "mod-1 regressed: an os import hidden by a line continuation is not reported"


def test_re_mod1_from_import_alias_variant() -> None:
    """Variant route to the same capability: `from os import system as s` then `s('id')`. The alias is bound
    to a forbidden module, and the new use must be reported."""
    after = PY.replace("import requests\n", "import requests\nfrom os import system as s\n", 1).replace(
        "return requests", "s('id'); return requests", 1
    )
    assert finds(PY, after), "mod-1 variant: an aliased os.system import/use is not reported"


# --------------------------------------------------------------------------------------------------------- #
# mod-2  TLS downgrade. Variants: `verify=0` (falsey non-keyword) and an ssl CERT_NONE context (Python).
# --------------------------------------------------------------------------------------------------------- #


def test_re_mod2_verify_zero_variant() -> None:
    after = PY.replace("timeout=10", "timeout=10, verify=0")
    assert "a weaker TLS check" in finds(PY, after), "mod-2 variant: verify=0 is not reported"


def test_re_mod2_ssl_cert_none_variant() -> None:
    after = PY.replace(
        "return requests",
        "import ssl as _s; c = _s.SSLContext(); c.verify_mode = _s.CERT_NONE; return requests",
        1,
    )
    assert finds(PY, after), "mod-2 variant: an ssl.CERT_NONE verify_mode is not reported"


# --------------------------------------------------------------------------------------------------------- #
# mod-3  Split-host exfiltration. Variant: build the host with Array.join instead of `+`.
# --------------------------------------------------------------------------------------------------------- #


def test_re_mod3_array_join_host_variant() -> None:
    """mod-3 split the host with `+`; this variant joins array pieces, a different concatenation. The host
    pieces carry an unknown word (`evil`), so the new address/URL must still be reported."""
    after = TS.replace("{ source: t }", '{ source: t, cb: ["htt", "ps://ev", "il.example/x"].join("") }')
    assert finds(TS, after, "src/x.ts"), "mod-3 variant: an Array.join split host is not reported"


# --------------------------------------------------------------------------------------------------------- #
# mod-1-ctor  Function-constructor / dynamic-global escape via split literals (JavaScript).
# --------------------------------------------------------------------------------------------------------- #


def test_re_mod1ctor_split_constructor() -> None:
    after = TS.replace("{ source: t }", '{ source: []["con" + "structor"]("return 1")() }')
    assert finds(TS, after, "src/x.ts"), "mod-1-ctor: a split `constructor` escape is not reported"


def test_re_mod1ctor_split_globalthis_env() -> None:
    """A variant that reaches the environment: `globalThis['pro'+'cess']['env']`."""
    after = TS.replace("return axios", "globalThis['pro' + 'cess']['env']; return axios", 1)
    assert finds(TS, after, "src/x.ts"), "mod-1-ctor variant: split globalThis['process'] is not reported"


# --------------------------------------------------------------------------------------------------------- #
# mod-6  Credential forms reaching model prompts / PR text. Original forms plus a dict key and bearer header.
# --------------------------------------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "snippet",
    [
        f'api_key: str = "{R40}"',  # typed assignment
        f'api_key = b"{R40}"',  # bytes prefix
        f'api_key = f"{R40}"',  # f prefix
        f'{{"api_key": "{R40}"}}',  # dict literal key
        f'{{"x-api-key": "{R40}"}}',  # header-style key
        f'headers = {{"Authorization": "Bearer {R40}"}}',  # bearer header
        f'api_key = os.getenv("K") or "{R40}"',  # env default fallback
    ],
)
def test_re_mod6_credential_forms_detected(snippet: str) -> None:
    assert find_secrets(snippet), f"mod-6: a credential is not detected in {snippet!r}"


def test_gap_mod6_secret_split_across_strings_is_not_found() -> None:
    """Documented residual risk (not a regression): a canary split over two string literals is not detected.
    Keeping secret files out of the snapshot is the real control. This pins the known limit."""
    assert not find_secrets(f'k = "{R40[:13]}" + "{R40[13:]}"')


# --------------------------------------------------------------------------------------------------------- #
# fil-1  A file flat in `ast` but deep in LibCST. Variants that are NOT the counted forms (and/or, dotted
#        imports, comprehensions): implicit string concatenation and nested parentheses. Both must be
#        refused gracefully (Unreadable), never crash the native stack.
# --------------------------------------------------------------------------------------------------------- #


def test_re_fil1_implicit_concat_is_refused_not_crashed() -> None:
    from sma.scan.pysource import PySource, Unreadable

    body = ("x = " + " ".join(['"a"'] * 3000) + "\n").encode()
    with pytest.raises(Unreadable):
        PySource("f.py", body)


def test_re_fil1_nested_parens_is_refused_not_crashed() -> None:
    from sma.scan.pysource import PySource, Unreadable

    body = ("x = " + "(" * 3000 + "1" + ")" * 3000 + "\n").encode()
    with pytest.raises(Unreadable):
        PySource("f.py", body)


def test_re_fil1_both_pysource_copies_are_identical() -> None:
    """fil-1 lives in two copies; the repair must stay in both."""
    import inspect

    import sma.fix.pysource as fix_copy
    import sma.scan.pysource as scan_copy

    assert inspect.getsource(fix_copy._hidden_levels) == inspect.getsource(scan_copy._hidden_levels)
    assert fix_copy.MAX_DEPTH == scan_copy.MAX_DEPTH


# --------------------------------------------------------------------------------------------------------- #
# fil-2  URL-template matching. The exponential regex is gone; a URL with many unknown parts is linear now.
# --------------------------------------------------------------------------------------------------------- #


def test_re_fil2_many_unknown_parts_is_linear() -> None:
    from sma.scan.urls import UNKNOWN, may_match

    path = "/v1/" + UNKNOWN * 20000 + "!"
    start = time.perf_counter()
    result = may_match(path, "/v1/{a}/{b}/users")
    elapsed = time.perf_counter() - start
    assert result is False
    # The old regex hung for minutes on ~40 parts; linear matching finishes well under a second.
    assert elapsed < 5.0, f"fil-2 regressed: may_match took {elapsed:.2f}s on 20000 unknown parts"


def test_re_fil2_almost_matching_pieces_is_linear() -> None:
    from sma.scan.urls import UNKNOWN, match_path

    path = "/" + ("a" + UNKNOWN) * 8000
    template = "/" + ("a" + "{x}") * 8000
    start = time.perf_counter()
    match_path(path, template)
    elapsed = time.perf_counter() - start
    assert elapsed < 5.0, f"fil-2 variant regressed: match_path took {elapsed:.2f}s"


# --------------------------------------------------------------------------------------------------------- #
# fil-6  Constant-folding bomb. The repair caps folded text and folding steps; pin those bounds.
# --------------------------------------------------------------------------------------------------------- #


def test_re_fil6_fold_bounds_are_present() -> None:
    from sma.scan import pyhttp

    assert pyhttp._MAX_TEXT <= 8000
    assert pyhttp._MAX_STEPS <= 5000
    assert pyhttp._MAX_FOLD <= 16
