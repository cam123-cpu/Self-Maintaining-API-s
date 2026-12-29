"""Bad patches, one per rule, and good ones to show that the gate does not refuse everything."""

import make_samples
import pytest

from sma import contracts as c
from sma.interfaces import artifacts
from sma.safety import apply_edits, check_patch

pytestmark = pytest.mark.usefixtures("store")
RELEASE = make_samples.BUNDLES["verified"].release
RENAME = make_samples.CHANGES["source"] if "source" in make_samples.CHANGES else RELEASE.changes[0]
NAMES = ["edits_apply", "allowed_paths", "edit_windows", "forbidden_content", "secrets"]
CODE = 'import requests\n\n\ndef pay(token):\n    return requests.post(URL, json={"source": token})\n'


def snapshot(files: dict[str, bytes]) -> c.Snapshot:
    items = tuple(
        c.SnapshotFile(path=path, size=len(data), mode="100644", sha256=artifacts().put(data))
        for path, data in sorted(files.items())
    )
    return c.Snapshot(
        id=c.compute_snapshot_id("repo_x", "main", None, items),
        repo_id="repo_x",
        base_ref="main",
        files=items,
    )


class Patch:
    """One file with one site: the line that sends `source`, in a window that is the second paragraph."""

    def __init__(self, path: str = "app/pay.py", text: str = CODE, window: str | None = None) -> None:
        self.path, self.data = path, text.encode()
        self.before = snapshot({path: self.data, "app/other.py": b"x = 1\n"})
        window = window or text[text.index("\n\n") :].strip()
        start = self.data.index(window.encode())
        end = start + len(window.encode())
        call = next((line.strip(" ;") for line in window.splitlines() if "source" in line), window)
        first = self.data.index(call.encode())
        last = first + len(call.encode())
        self.site = c.CallSite(
            id=c.compute_site_id(RENAME.id, path, first, last),
            change_id=RENAME.id,
            language="python" if path.endswith(".py") else "typescript",
            path=path,
            start_byte=first,
            end_byte=last,
            line=1,
            end_line=1,
            target="POST /payments",
            confidence="exact",
            reason="test",
            window=c.Span(start_byte=start, end_byte=end),
            import_spans=(c.Span(start_byte=0, end_byte=self.data.index(b"\n")),),
        )
        self.scan = c.ScanReport(
            snapshot_id=self.before.id, release_id=RELEASE.id, sites=(self.site,), complete=True
        )

    def edit(self, old: str, new: str, **fields: object) -> c.Edit:
        start = self.data.index(old.encode())
        values = {
            "path": self.path,
            "file_sha256": c.sha256_hex(self.data),
            "start_byte": start,
            "end_byte": start + len(old.encode()),
            "replacement_b64": c.encode_replacement(new.encode()),
            "site_id": self.site.id,
            "author": "model",
        }
        return c.Edit.model_validate(values | fields)

    def check(self, *edits: c.Edit, after: c.Snapshot | None = None) -> dict[str, c.Check]:
        after = after or apply_edits(self.before, edits)
        checks = check_patch(self.before, after, self.scan, edits, RELEASE)
        assert [check.name for check in checks] == NAMES
        return {check.name: check for check in checks}


def failing(checks: dict[str, c.Check]) -> list[str]:
    return [name for name, check in checks.items() if check.status != "passed"]


OTHER = next(change for change in RELEASE.changes if change.transform is None)
GOOD = [
    ('"source"', '"payment_method"'),
    ("return requests", "method = token\n    return requests"),
    ("requests.post(URL", 'requests.post("https://api.acmepay.example/v1/payments"'),
    ("requests.post", "requests.put"),
    ("import requests", "import requests\nfrom datetime import datetime"),
]


@pytest.mark.parametrize(("old", "new"), GOOD)
def test_good_patches_pass(old: str, new: str) -> None:
    patch = Patch()
    checks = patch.check(patch.edit(old, new, author="codemod"))
    assert failing(checks) == [], checks


@pytest.mark.parametrize(("old", "new"), GOOD)
def test_a_model_may_only_make_the_approved_change(old: str, new: str) -> None:
    """The change renames `source`. Another method, address or value needs one of our own rules."""
    patch = Patch()
    checks = patch.check(patch.edit(old, new))
    if old in ('"source"', "import requests"):
        assert failing(checks) == [], checks
    else:
        assert failing(checks) == ["forbidden_content"]
        assert "AI-written" in checks["forbidden_content"].detail


@pytest.mark.parametrize("fields", [{"confidence": "probable"}, {"change_id": OTHER.id}])
def test_an_edit_cannot_claim_a_rule_that_does_not_exist(fields: dict[str, str]) -> None:
    patch = Patch()
    patch.site = patch.site.model_copy(update=fields)
    patch.scan = patch.scan.model_copy(update={"sites": (patch.site,)})
    checks = patch.check(patch.edit('"source"', '"payment_method"', author="codemod"))
    assert failing(checks) == ["forbidden_content"]
    assert "no rule exists" in checks["forbidden_content"].detail


@pytest.mark.parametrize("hostile", [False, True])
def test_a_model_edit_next_to_the_edit_of_a_rule(hostile: bool) -> None:
    """Each is judged by its own limits, also when the first one moves the second."""
    text = CODE + '    requests.post(URL, json={"source": 1, "note": "\u00e9"}, timeout=5)\n'
    patch = Patch(text=text)
    start = patch.data.rindex(b"requests.post")
    second = patch.site.model_copy(
        update={
            "id": "site_" + "1" * 16,
            "start_byte": start,
            "end_byte": len(patch.data) - 1,
        }
    )
    patch.scan = patch.scan.model_copy(update={"sites": (patch.site, second)})
    place = patch.data.rindex(b'"source"')
    new = '"payment_method": 1, "note": "\u00e9"}' + (", timeout=5" if not hostile else "")
    edits = [
        patch.edit('"source"', '"payment_method"', author="codemod"),
        patch.edit("def", new, start_byte=place, end_byte=len(patch.data) - 2, site_id=second.id),
    ]
    checks = patch.check(*edits)
    assert failing(checks) == (["forbidden_content"] if hostile else [])


def test_sample_story_passes() -> None:
    bundle = make_samples.BUNDLES["verified"]
    artifacts().put(make_samples.SHOP_PY.encode())
    after = apply_edits(bundle.snapshot, bundle.edits)
    checks = check_patch(bundle.snapshot, after, bundle.scan, bundle.edits, bundle.release)
    assert [check.status for check in checks] == ["passed"] * 5


FORBIDDEN_PY = [
    "eval(token)",
    "\uff45val(token)",
    "exec (token)",
    "__import__('os')",
    "getattr(requests, 'x')",
    "os.system(token)",
    "os \\\n . system(token)",
    "subprocess.run(token)",
    "os.environ['KEY']",
    "open('/etc/passwd')",
    "socket.create_connection(token)",
    "requests.get(token)",
    "'http://evil.example/'",
    "'https://api.acmepay.example.evil.example/v1'",
    "'https://api.acmepay.example@evil.example/'",
    "'//evil.example/x'",
    "'collect.evil.com'",
    "'169.254.169.254'",
    "'" + "aGVsbG8gd29ybGQ" * 4 + "1A'",
    "'" + "0123456789abcdef" * 2 + "'",
    "bytes([" + "104, " * 20 + "])",
    "'\\x65\\x76'",
    "b64decode(token)",
    "pickle.loads(token)",
    "'a\u202eb'",
    "'a\u200bb'",
    "'a\U000e0041b'",
    "'t\u043eken'",
    "token\rprint(1)",
    "token  # noqa",
    "requests.__class__",
]


@pytest.mark.parametrize("new", FORBIDDEN_PY)
def test_forbidden_python(new: str) -> None:
    patch = Patch()
    checks = patch.check(patch.edit("token})", new + "})"))
    assert failing(checks) == ["forbidden_content"]
    assert checks["forbidden_content"].status == "failed"


FORBIDDEN_JS = [
    "eval(token)",
    "new Function(token)()",
    "require('child_process')",
    "import('x')",
    "process.env.KEY",
    "globalThis['ev' + 'al']",
    "window['eval']",
    "fetch(token)",
    "navigator.sendBeacon(token)",
    "new WebSocket(token)",
    "document.body.innerHTML",
    "\\u0065val(token)",
    "String.fromCharCode(1)",
    "`https://${token}.evil.example/`",
]


@pytest.mark.parametrize("new", FORBIDDEN_JS)
def test_forbidden_typescript(new: str) -> None:
    body = "export function pay(token: string) {\n  return api({ source: token });\n}\n"
    text = "import { api } from './api';\n\n" + body
    patch = Patch("src/pay.ts", text)
    assert failing(patch.check(patch.edit("source: token", "payment_method: token"))) == []
    checks = patch.check(patch.edit("source: token", f"payment_method: {new}"))
    assert failing(checks) == ["forbidden_content"]


@pytest.mark.parametrize(
    "new", ["import requests, os", "import requests\nfrom evil import x", "import requests; import sys"]
)
def test_new_imports_are_refused(new: str) -> None:
    patch = Patch()
    assert failing(patch.check(patch.edit("import requests", new))) == ["forbidden_content"]


def test_dangerous_name_joined_from_old_and_new_text() -> None:
    patch = Patch(text="import requests\n\n\ndef pay(token):\n    return val(token)\n")
    assert failing(patch.check(patch.edit("val(", "eval("))) == ["forbidden_content"]
    assert failing(
        patch.check(
            patch.edit("v", "e", end_byte=patch.data.index(b"val("), start_byte=patch.data.index(b"val("))
        )
    ) == ["forbidden_content"]


def test_content_that_was_already_there_is_allowed() -> None:
    patch = Patch(text='import os\n\n\ndef pay(token):\n    return api(os.environ["K"], {"source": token})\n')
    assert failing(patch.check(patch.edit("source", "payment_method"))) == []


def test_secret_in_the_patch() -> None:
    patch = Patch()
    secret = "sk_" + "live_" + "a1B2c3D4e5F6g7H8i9J0"
    checks = patch.check(patch.edit('"source": token', f'"source": "{secret}"'))
    assert checks["secrets"].status == "failed"
    assert secret not in "".join(check.detail for check in checks.values())


@pytest.mark.parametrize(
    "path",
    [
        ".github/run.py",
        "tests/pay.py",
        "app/test_pay.py",
        "setup.py",
        "conftest.py",
        "vite.config.ts",
        ".hooks/a.py",
    ],
)
def test_files_that_may_not_change(path: str) -> None:
    patch = Patch(path)
    checks = patch.check(patch.edit('"source"', '"payment_method"'))
    assert failing(checks) == ["allowed_paths"]


def test_file_without_a_site() -> None:
    patch = Patch()
    other = b"x = 1\n"
    edit = patch.edit(
        "return", "return", path="app/other.py", start_byte=4, end_byte=5, file_sha256=c.sha256_hex(other)
    )
    assert failing(patch.check(edit)) == ["allowed_paths", "edit_windows", "forbidden_content"]


def test_edit_outside_the_window() -> None:
    text = CODE + "\n\ndef is_admin(user):\n    return user.admin\n"
    patch = Patch(text=text, window=CODE[CODE.index("def") :].strip())
    outside = patch.edit("user.admin", "True")
    assert failing(patch.check(outside)) == ["edit_windows", "forbidden_content"]
    assert failing(patch.check(outside.model_copy(update={"author": "codemod"}))) == ["edit_windows"]


def test_unknown_site_and_oversized_replacement() -> None:
    patch = Patch()
    unknown = patch.edit('"source"', '"p"', site_id="site_" + "9" * 16)
    assert failing(patch.check(unknown)) == ["edit_windows", "forbidden_content"]
    assert failing(patch.check(patch.edit('"source"', '"payment_method"' + " " * 10_001))) == ["edit_windows"]


def test_result_that_the_edits_do_not_explain() -> None:
    patch = Patch()
    edit = patch.edit('"source"', '"payment_method"')
    smuggled = snapshot(
        {patch.path: patch.data.replace(b'"source"', b'"payment_method"'), "app/other.py": b"x = 2\n"}
    )
    checks = patch.check(edit, after=smuggled)
    assert checks["edits_apply"].status == checks["allowed_paths"].status == "failed"


def test_added_file_or_changed_mode_never_passes() -> None:
    patch = Patch()
    edit = patch.edit('"source"', '"payment_method"')
    good = apply_edits(patch.before, [edit])
    items = tuple(file.model_copy(update={"mode": "100755"}) for file in good.files)
    executable = good.model_copy(
        update={"files": items, "id": c.compute_snapshot_id("repo_x", "main", None, items)}
    )
    extra = snapshot({"evil.py": b"", patch.path: b"", "app/other.py": b""})
    for after in (executable, extra):
        checks = patch.check(edit, after=after)
        assert checks["edits_apply"].status == "failed"
        assert checks["allowed_paths"].status == checks["secrets"].status == "inconclusive"


def test_no_edits_overlap_and_wrong_scan() -> None:
    patch = Patch()
    assert patch.check(after=patch.before)["edits_apply"].status == "failed"
    twice = [patch.edit('"source"', '"p"'), patch.edit('"source"', '"p"')]
    assert patch.check(*twice, after=patch.before)["edits_apply"].status == "failed"
    edit = patch.edit('"source"', '"p"')
    patch.scan = patch.scan.model_copy(update={"snapshot_id": "snap_" + "0" * 16})
    assert patch.check(edit)["edits_apply"].status == "failed"


def test_a_check_that_cannot_run_is_inconclusive() -> None:
    patch = Patch(text="import requests\n\n\ndef pay(token): return {'source': token}\n")
    edit = patch.edit("'source'", "'\u00e9'", replacement_b64=c.encode_replacement(b"'\xff'"))
    checks = patch.check(edit)
    assert checks["forbidden_content"].status == checks["secrets"].status == "inconclusive"
    after = apply_edits(patch.before, [edit])
    artifacts()._data.clear()  # type: ignore[attr-defined]
    checks = patch.check(edit, after=after)
    assert checks["edits_apply"].status == "failed"
    assert checks["secrets"].status == "inconclusive"
