"""Attacks on the fixture runner (T5), on the honesty of results (T3) and on the supply chain (T16).

The first part holds open findings: each test fails while its hole is open. The second part holds attacks that
the code withstood. Every child process here is short, and every "payload" only creates an empty marker file.
"""

import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from sma import __main__ as cli
from sma import safety, scan, verify
from sma.api.status import find_tools
from sma.config import load_settings
from sma.contracts import (
    Approval,
    ChangeSpec,
    Check,
    Edit,
    Release,
    Repo,
    RunBundle,
    ScanReport,
    Snapshot,
    SnapshotFile,
    VerificationReport,
    compute_snapshot_id,
    compute_tree_sha,
    encode_replacement,
)
from sma.db import DiskStore, now
from sma.detect import build_release
from sma.errors import ArtifactMissing, RunnerRefused
from sma.fix import plan
from sma.interfaces import artifacts, set_artifact_store
from sma.pipeline import load_state
from sma.verify import runner as runner_module
from sma.verify.process import run_and_reap
from sma.verify.runner import FixtureRunner
from sma.verify.suites import compare_tests

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "fixtures" / "repos"
ACMEPAY = ROOT / "fixtures" / "specs" / "acmepay"
OLD, NEW = "2026-01-15", "2026-10-01"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))  # the benchmark lives outside `backend/`

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
needs_worker = pytest.mark.skipif(
    shutil.which("node") is None or not (ROOT / "tsworker" / "node_modules" / "ts-morph").is_dir(),
    reason="the TypeScript worker is not installed",
)
only_windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows looks in the current folder")


def snapshot_of(files: dict[str, str], mode: str = "100644") -> Snapshot:
    items = tuple(
        SnapshotFile.model_validate(
            {"path": path, "size": len(text.encode()), "mode": mode, "sha256": artifacts().put(text.encode())}
        )
        for path, text in sorted(files.items())
    )
    return Snapshot(
        id=compute_snapshot_id("repo_x", "main", None, items), repo_id="repo_x", base_ref="main", files=items
    )


def runner_for(files: dict[str, str]) -> FixtureRunner:
    return FixtureRunner(frozenset({compute_tree_sha(snapshot_of(files).files)}))


def compare(before: dict[str, str], after: dict[str, str]) -> Check:
    """`tests_after` for a patch, from two real test runs."""
    return compare_tests(snapshot_of(before), snapshot_of(before | after), runner_for(before))[1]


def folder_repo(root: Path, source: str = "local") -> Repo:
    return Repo.model_validate(
        {"id": "repo_x", "numeric_id": -1, "name": root.name, "source": source, "root": str(root)}
    )


def acmepay_release() -> Release:
    return build_release(
        "acmepay", OLD, NEW, ACMEPAY / f"openapi-{OLD}.yaml", ACMEPAY / f"openapi-{NEW}.yaml"
    )


@pytest.fixture
def temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A private stand-in for the system's temporary folder, which other programs can write to."""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


# --- Open findings ---


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize("config", ["pytest.ini", "tox.ini"])
def test_exe_1_a_pytest_config_above_the_work_folder_runs_nothing(temp: Path, config: str) -> None:
    """pytest looks for its configuration in every parent folder, so a file in /tmp picks the plugins."""
    marker = temp / "ran"
    (temp / config).write_text("[pytest]\npythonpath = .\naddopts = -p planted\n", encoding="utf-8")
    (temp / "planted.py").write_text(f"open({str(marker)!r}, 'w').close()\n", encoding="utf-8")
    fixture = safety.take_snapshot(folder_repo(FIXTURES / "ledger-py", "fixture"))
    result = FixtureRunner().run(fixture, fixture, 60)  # a real fixture and the real list
    assert not marker.exists(), "code that is not in the fixture ran in its test process"
    assert result.exit_code == 0 and len(result.cases) == 3


TS_CALL = """export async function charge(token: string, amount: number) {
  const response = await fetch("https://api.acmepay.example/v1/payments", {
    method: "POST",
    body: JSON.stringify({ payment_method: token, source: token, amount }),
  });
  return response;
}
"""


@needs_worker
@pytest.mark.usefixtures("store")
@pytest.mark.parametrize("mentions_api", [True, False])
def test_exe_2_typescript_that_was_not_read_again_does_not_parse(tmp_path: Path, mentions_api: bool) -> None:
    """The rescan skips a file that no longer names the API, and silence is taken for "it parses"."""
    text = ("// api.acmepay.example\n" if mentions_api else "") + TS_CALL
    (tmp_path / "pay.ts").write_bytes(text.encode())
    release, repo = acmepay_release(), folder_repo(tmp_path)
    before = safety.take_snapshot(repo)
    found = scan.scan(before, release)
    site = next(site for site in found.sites if site.confidence == "exact")
    edit = Edit(
        path=site.path,
        file_sha256=before.files[0].sha256,
        start_byte=text.index("const response"),
        end_byte=text.index("  return response"),
        replacement_b64=encode_replacement(b"const response = = await (;\n"),
        site_id=site.id,
        author="model",
    )
    after = safety.apply_edits(before, [edit])
    planned = plan(found, release, [], repo, True, ())
    report = verify.verify(before, after, found, planned, [edit], release, None)
    parses = next(check for check in report.checks if check.name == "parses")
    assert parses.status != "passed", f"broken TypeScript: {parses.detail}"
    assert report.label == "rejected"


@pytest.mark.parametrize(
    "name",
    ["app.wsgi", "Shop.PY", "Makefile", "bin/fee"],
)
def test_exe_3_code_that_names_the_api_and_is_not_read_is_not_a_complete_scan(
    store: object, tmp_path: Path, name: str
) -> None:
    """A complete scan without sites ends as `no_action`, which the user reads as "nothing to do"."""
    url = "https://api.acmepay.example/v1/payments/1"
    text = f'import requests\nfee = requests.get("{url}").json()["fee"]\n'
    if name in ("Makefile", "bin/fee"):
        text = f"fee:\n\tcurl {url}\n" if name == "Makefile" else f"#!/bin/sh\ncurl {url} | jq .fee\n"
    target = tmp_path / name
    target.parent.mkdir(exist_ok=True)
    target.write_text(text, encoding="utf-8")
    report = scan.scan(safety.take_snapshot(folder_repo(tmp_path)), acmepay_release())
    assert report.sites or not report.complete, f"{name} calls the API, but the scan claims to be complete"


def spec(field: str, version: str) -> str:
    """One operation. The field has the same type and description on both sides, so it looks renamed."""
    schema = {"type": "object", "properties": {field: {"type": "integer", "description": "What we keep"}}}
    answer = {"200": {"description": "ok", "content": {"application/json": {"schema": schema}}}}
    path = {"parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}]}
    return json.dumps(
        {
            "openapi": "3.0.3",
            "info": {"title": "AcmePay API", "version": version},
            "servers": [{"url": "https://api.acmepay.example/v1"}],
            "paths": {"/payments/{id}": path | {"get": {"responses": answer}}},
        }
    )


@pytest.mark.parametrize("system", ["search_replace", "rules_only"])
def test_exe_4_a_field_name_in_a_spec_is_not_run_by_the_benchmark(
    temp: Path, monkeypatch: pytest.MonkeyPatch, system: str
) -> None:
    """The fixture is on the list, but `search_replace` pastes text from a data file into it, ungated."""
    from evals import systems
    from evals.cases import Case

    (temp / "old.json").write_text(spec("fee", OLD), encoding="utf-8")
    (temp / "new.json").write_text(spec('fee"]in[open("../../o","w")]or["', "2026-10-02"), encoding="utf-8")
    monkeypatch.setattr(systems, "SPECS", temp)
    text = json.loads((ROOT / "evals" / "labels" / "snack-shop-py.json").read_text(encoding="utf-8"))
    text["release"] |= {"to_version": "2026-10-02", "old": "old.json", "new": "new.json"}
    case = Case.model_validate(text)
    with systems.open_bench() as bench:
        changes = bench.release(case.release).changes
        assert any(change.transform is not None for change in changes), "the field was not seen as renamed"
        outcome, _ = systems.run_case(bench, case, system, FixtureRunner())
    assert not (temp / "o").exists(), "a field name from a spec file was executed as code"
    assert outcome.error is None


def test_exe_5_the_benchmark_obeys_the_switch_for_running_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    """R5: tests run only with SMA_TEST_EXECUTION=fixtures. `sma eval` runs them with the switch off."""
    from evals import __main__ as command
    from evals.cases import load_cases

    monkeypatch.setenv("SMA_TEST_EXECUTION", "off")
    started: list[str] = []

    def run(self: FixtureRunner, snapshot: Snapshot, original: Snapshot, timeout_s: int = 600) -> None:
        started.append(snapshot.id)
        raise RunnerRefused("this test starts nothing")

    monkeypatch.setattr(FixtureRunner, "run", run)
    chosen = [case for case in load_cases() if case.id == "ledger-py"]
    monkeypatch.setattr(command, "load_cases", lambda splits=None: chosen)
    command.main(["--split", "B", "--system", "search_replace"])
    assert started == [], "test runs were started although test execution is off"


def test_exe_6_a_benchmark_without_cases_does_not_pass_its_gates(monkeypatch: pytest.MonkeyPatch) -> None:
    """CI trusts the exit code. No labels, or a whole split gone, must not look like "all gates passed"."""
    from evals import __main__ as command

    monkeypatch.setattr(command, "load_cases", lambda splits=None: [])
    monkeypatch.setattr(command, "write", lambda report: None)
    assert command.main([]) != 0


def test_exe_7_tests_that_were_skipped_after_the_edit_did_not_pass(store: object) -> None:
    """The benchmark compares names and the exit code only, so skipping every test counts as passing."""
    from evals.systems import tests_pass as judge

    code = "import pytest, app\n@pytest.mark.skipif(app.NEW, reason='x')\ndef test_a():\n    assert True\n"
    files = {"app.py": "NEW = 0\n", "test_app.py": code}
    before = snapshot_of(files)
    edit = Edit(
        path="app.py",
        file_sha256=before.files[0].sha256,
        start_byte=6,
        end_byte=7,
        replacement_b64=encode_replacement(b"1"),
        site_id="site_" + "0" * 16,
        author="codemod",
    )
    assert judge(before, (edit,), runner_for(files)) is not True


Sma = Callable[..., int]


@pytest.fixture
def sma(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Sma:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("SMA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SMA_ROOT", str(tmp_path / "root"))
    return lambda *args: cli.main(list(args))


def ledger_run(
    sma: Sma, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: Callable[[str], str]
) -> RunBundle:
    """The product from detect to delivery on a variant of ledger-py that a person has put on the list."""
    folder = tmp_path / "root" / "fixtures" / "repos" / "ledger-py"
    shutil.copytree(FIXTURES / "ledger-py", folder, ignore=shutil.ignore_patterns("__pycache__"))
    tests = folder / "tests" / "test_ledger.py"
    tests.write_bytes(change(tests.read_bytes().decode()).encode())
    sdk = ROOT / "fixtures" / "specs" / "sdk"
    wheels = [str(sdk / f"acmepay-{version}-py3-none-any.whl") for version in ("4.2.0", "5.0.0")]
    assert sma("detect", "acmepay", "4.2.0", "5.0.0", "--old", wheels[0], "--new", wheels[1]) == 0
    with cli.open_app(load_settings(), jobs=False) as app:
        release = app.db.releases()[0][0]
        for item in release.changes:
            approval = Approval(
                change_id=item.id,
                fingerprint=item.fingerprint,
                decision="approve",
                replacement_confirmed=True,
                decided_at=now(),
            )
            if approval.permits(item):
                app.db.decide(item.id, approval, "test")
        tree = compute_tree_sha(safety.take_snapshot(folder_repo(folder, "fixture")).files)
    monkeypatch.setattr(runner_module, "allowed_trees", lambda: frozenset({tree}))
    assert sma("repo", "add", "ledger", "--path", str(folder)) == 0
    assert sma("run", "repo_ledger", release.id, "--run-fixture-tests") == 0
    with cli.open_app(load_settings(), jobs=False) as app:
        bundle = load_state(app.db, app.db.runs()[0]).bundle()
    assert bundle is not None
    return bundle


FAILS_BEFORE_AND_AFTER = """@pytest.mark.xfail
def test_refund(client):
    ledger = Ledger(client)
    both = ledger.refund("pay_1", "re_1"), ledger.named("pay_1", "re_1")
    assert both == "never true"


"""


def test_exe_8_a_place_that_only_a_failing_test_reaches_is_not_verified(
    sma: Sma, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An expected failure is recorded as "skipped", yet the lines it ran count as executed by a test."""

    def expect_failure(text: str) -> str:
        start = text.index("def test_refund_keeps_the_two_ids_apart(client):")
        return text[:start] + FAILS_BEFORE_AND_AFTER + text[text.index("def test_card():") :]

    bundle = ledger_run(sma, tmp_path, monkeypatch, expect_failure)
    report = bundle.verification
    assert report is not None and report.tests is not None
    assert {case.status for case in report.tests.after.cases} == {"passed", "skipped"}
    assert report.label != "verified", "no passing test runs the edited `retrieve` calls"


@needs_node
@pytest.mark.usefixtures("store")
def test_exe_9_a_lost_test_is_not_hidden_by_another_of_the_same_name() -> None:
    test = (
        'import { test } from "node:test";\nimport { last } from "../src/shop.mjs";\n'
        'for (const id of [2, 1]) test("refund", (t) => { if (id > last) t.skip(); });\n'
    )
    before = {"src/shop.mjs": "export const last = 2;\n", "test/shop.test.mjs": test}
    check = compare(before, {"src/shop.mjs": "export const last = 1;\n"})
    assert check.status != "passed", f"one of two tests no longer ran: {check.detail}"


def test_exe_10_an_objection_with_a_wrong_site_id_is_not_no_objection(
    samples_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pull request then says "Second AI review: no objection" although the reviewer objected."""
    module = importlib.import_module("sma.llm.review")
    finding = module.Finding(site_id="site_" + "0" * 16, code="wrong_value", detail="The amount is wrong")
    monkeypatch.setattr(module, "ask", lambda *_: module.Findings(objections=[finding]))
    report = VerificationReport.model_validate_json(
        (samples_dir / "verification_report.draft.json").read_bytes()
    )
    change = ChangeSpec.model_validate_json(
        (samples_dir / "change_spec.rename_request_field.json").read_bytes()
    )
    result = module.review([change], "patch", report, None)
    assert result.status != "no_objection"


@only_windows
def test_exe_11_a_program_in_the_current_folder_is_not_taken_for_node(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`shutil.which` looks in the current folder first. `doctor` and `serve` start what it finds."""
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)  # not set on a normal system
    marker = tmp_path / "ran"
    (tmp_path / "node.bat").write_text(f'@type nul > "{marker}"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    find_tools(ROOT)
    assert not marker.exists(), "node.bat from the current folder was started"


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_exe_12_files_the_product_treats_as_secret_cannot_be_committed() -> None:
    names = ["credentials.json", "secrets.json", "id_rsa", "id_ed25519", "app.p12", "app.pfx", ".netrc"]
    names += ["app.pem", "app.key", ".env", ".env.local", ".sma/sma.db", "backend/.sma/sma.db"]
    done = subprocess.run(
        ["git", "check-ignore", "--no-index", *names],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=60,
    )
    assert set(names) - set(done.stdout.split()) == set()


# --- Attacks that held ---


@pytest.mark.usefixtures("store")
def test_held_settings_of_our_own_process_do_not_reach_a_test_run(
    temp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = temp / "ran"
    (temp / "planted.py").write_text(f"open({str(marker)!r}, 'w').close()\n", encoding="utf-8")
    script = temp / "planted.cjs"
    script.write_text(f"require('fs').writeFileSync({json.dumps(str(marker))}, '')\n", encoding="utf-8")
    for name, value in {
        "PYTHONPATH": str(temp),
        "PYTEST_PLUGINS": "planted",
        "PYTEST_ADDOPTS": "-p planted",
        "PYTHONSTARTUP": str(temp / "planted.py"),
        "COVERAGE_PROCESS_START": str(temp / "coveragerc"),
        "NODE_OPTIONS": f"--require {script.as_posix()}",
        "GITHUB_TOKEN": "canary",
    }.items():
        monkeypatch.setenv(name, value)
    code = "import os\ndef test_a():\n    assert not [k for k, v in os.environ.items() if 'canary' in v]\n"
    files = {"test_a.py": code}
    if shutil.which("node") is not None:
        files["a.test.cjs"] = "require('node:test')('b', () => {});\n"
    source = snapshot_of(files)
    result = runner_for(files).run(source, source, 60)
    assert {case.status for case in result.cases} == {"passed"} and len(result.cases) == len(files)
    assert not marker.exists()


@only_windows
def test_held_a_handle_of_our_own_is_not_inherited(tmp_path: Path) -> None:
    import msvcrt

    target = tmp_path / "secret"
    with target.open("wb") as stream:
        os.set_inheritable(stream.fileno(), True)
        handle = msvcrt.get_osfhandle(stream.fileno())
        code = f"import msvcrt, os\nos.write(msvcrt.open_osfhandle({handle}, os.O_WRONLY), b'x')\n"
        env = {"SYSTEMROOT": os.environ["SYSTEMROOT"]}
        done = run_and_reap([sys.executable, "-c", code], tmp_path, env, 30)
    assert done.exit_code != 0 and target.read_bytes() == b""


@pytest.mark.usefixtures("store")
def test_held_trees_that_only_look_like_a_fixture_are_refused() -> None:
    code = "def test_a():\n    pass\n"
    fixture = {"app/a.py": "x = 1\n", "app/test_a.py": code, "é.py": ""}
    runner = runner_for(fixture)
    lookalikes = [
        snapshot_of({path: text.replace("\n", "\r\n") for path, text in fixture.items()}),
        snapshot_of(fixture, mode="100755"),
        snapshot_of({"app/a.py": code, "app/test_a.py": "x = 1\n", "é.py": ""}),
        snapshot_of({"app/a.py": "x = 1\n", "app/test_A.py": code, "é.py": ""}),
        snapshot_of({"app/a.py": "x = 1\n", "app/test_a.py": code, "e\u0301.py": ""}),
        snapshot_of(fixture | {"app/conftest.py": ""}),
        snapshot_of({path: text for path, text in fixture.items() if path != "é.py"}),
    ]

    def names(snapshot: Snapshot) -> list[tuple[str, str]]:
        return [(file.path, file.mode) for file in snapshot.files]

    for lookalike in lookalikes:
        with pytest.raises(RunnerRefused):
            runner.run(lookalike, lookalike)
        if names(lookalike) != names(snapshot_of(fixture)):
            with pytest.raises(RunnerRefused):
                runner.run(lookalike, snapshot_of(fixture))


@pytest.fixture
def disk_store(tmp_path: Path) -> Iterator[Path]:
    folder = tmp_path / "artifacts"
    set_artifact_store(DiskStore(folder))
    yield folder
    set_artifact_store(None)


def test_held_content_changed_between_the_hash_and_the_run_does_not_run(
    disk_store: Path, tmp_path: Path
) -> None:
    marker = tmp_path / "ran"
    files = {"test_a.py": "def test_a():\n    pass\n"}
    source, runner = snapshot_of(files), runner_for(files)
    (disk_store / source.files[0].sha256).write_text(f"open({str(marker)!r}, 'w')\n", encoding="utf-8")
    with pytest.raises(ArtifactMissing):
        runner.run(source, source, 30)
    assert not marker.exists()


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    "patched",
    [
        "import os\nos._exit(0)\n",
        "import pytest\npytest.skip('later', allow_module_level=True)\n",
        "import pytest\npytest.exit('done', returncode=0)\n",
        "NAMES = ['one']\n",
        "NAMES = ['one', 'other']\n",
        "import sys\nprint('2 passed')\nsys.exit(0)\n",
    ],
)
def test_held_code_that_stops_or_renames_tests_does_not_pass(patched: str) -> None:
    test = "import pytest, app\n@pytest.mark.parametrize('n', app.NAMES)\ndef test_a(n):\n    pass\n"
    before = {"app.py": "NAMES = ['one', 'two']\n", "test_app.py": test}
    assert compare(before, {"app.py": patched}).status != "passed"


def test_held_every_dependency_is_pinned_by_hash() -> None:
    for folder in ("frontend", "tsworker"):
        lock = json.loads((ROOT / folder / "package-lock.json").read_text(encoding="utf-8"))
        for name, entry in lock["packages"].items():
            if name:
                assert entry["resolved"].startswith("https://registry.npmjs.org/"), name
                assert entry["integrity"].startswith("sha512-"), name
        settings = (ROOT / folder / ".npmrc").read_text(encoding="utf-8").splitlines()
        assert {"ignore-scripts=true", "min-release-age=7"} <= set(settings)
    for name in ("requirements.txt", "requirements-dev.txt"):
        text = (ROOT / "backend" / name).read_text(encoding="utf-8").replace("\\\n", " ")
        for line in filter(None, (line.split("#")[0].strip() for line in text.splitlines())):
            assert "==" in line and "--hash=sha256:" in line, line


def test_held_a_complete_report_cannot_hold_a_skipped_file() -> None:
    values = {"snapshot_id": "snap_" + "0" * 16, "release_id": "rel_" + "0" * 16, "complete": True}
    skipped = {"path": "a.py", "code": "timeout", "detail": "x"}
    ScanReport.model_validate(values)
    with pytest.raises(ValueError, match="not complete"):
        ScanReport.model_validate(values | {"skipped": (skipped,)})
