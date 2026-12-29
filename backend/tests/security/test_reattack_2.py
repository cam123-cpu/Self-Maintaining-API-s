"""Second attack on the repairs of the server, the delivery, the test runner and the honesty of results.

The `test_re2_*` tests each show one hole and fail while it is open. The `test_held_*` tests record variants
of the first attacks that the repaired code withstood. Only loopback and the in-repo fake GitHub are used.
"""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient

from sma import contracts as c
from sma import safety, scan, verify
from sma.db import Database
from sma.detect import build_release
from sma.fix import nodeworker as fix_worker
from sma.fix import plan
from sma.interfaces import artifacts
from sma.pipeline import Pipeline
from sma.safety.paths import _SECRET_NAMES, _SECRET_PREFIXES, _SECRET_SUFFIXES
from sma.scan import nodeworker as scan_worker
from sma.verify import runner as runner_module
from sma.verify.process import run_and_reap
from sma.verify.runner import FixtureRunner
from sma.verify.suites import compare_tests
from tests.core.fakes import World
from tests.security import test_execution_and_truth as truth
from tests.security import test_server_and_delivery as server
from tests.security.test_execution_and_truth import (
    FIXTURES,
    ROOT,
    Sma,
    acmepay_release,
    folder_repo,
    ledger_run,
    needs_node,
    needs_worker,
    only_windows,
    runner_for,
    snapshot_of,
)
from tests.security.test_server_and_delivery import HookedGitHub, decide, our_branches, run

FRONTEND = ROOT / "frontend"
SDK = ROOT / "fixtures" / "specs" / "sdk"

# The fixtures of the first two files, under the same names.
temp, sma = truth.temp, truth.sma
key_file, settings, db, world, github, pipeline, repo, release, api = (
    server.key_file,
    server.settings,
    server.db,
    server.world,
    server.github,
    server.pipeline,
    server.repo,
    server.release,
    server.api,
)


def sdk_release() -> c.Release:
    wheels = [SDK / f"acmepay-{version}-py3-none-any.whl" for version in ("4.2.0", "5.0.0")]
    return build_release("acmepay", "4.2.0", "5.0.0", *wheels)


# --- Open findings ---


@only_windows
@pytest.mark.parametrize("worker", [scan_worker, fix_worker], ids=["scan", "fix"])
def test_re2_1_the_worker_does_not_start_a_program_from_the_current_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, worker: object
) -> None:
    """exe-11 is closed for `doctor` and the test runner. Scanning TypeScript still looks here first.

    The planted program is a copy of `where.exe`, which cannot answer like the worker does.
    """
    body = {"files": [], "tsconfig_path": None, "sdk": None, "base_urls": [], "changes": []}
    assert worker.call_worker("scan", body)["sites"] == []  # type: ignore[attr-defined]
    shutil.copyfile(Path(os.environ["SYSTEMROOT"], "System32", "where.exe"), tmp_path / "node.exe")
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)  # not set on a normal system
    monkeypatch.chdir(tmp_path)
    try:
        answer = worker.call_worker("scan", body)["sites"]  # type: ignore[attr-defined]
    except (scan_worker.WorkerError, fix_worker.WorkerError) as error:
        answer = str(error)
    assert answer == [], "node.exe of the current folder was started instead of Node.js"


PY_CALL = """import requests


def charge(token, amount):
    response = requests.post(
        "https://api.acmepay.example/v1/payments",
        json={"source": token, "amount": amount},
    )
    return response.json()
"""
JS_CALL = """export function charge(token, amount) {
  const response = fetch("https://api.acmepay.example/v1/payments", {
    method: "POST",
    body: JSON.stringify({ source: token, amount }),
  });
  return response;
}
"""


@needs_worker
@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    ("name", "old", "new"),
    [
        ("pay.py", "response = requests", "response = await requests"),
        ("pay.py", '"amount": amount},', '"amount": amount},\n        json={"amount": amount},'),
        (
            "pay.py",
            "    return response.json()",
            "    amount = amount\n    global amount\n    return response.json()",
        ),
        ("pay.js", "const response = fetch", "const response = await fetch"),
        ("pay.js", "  return response;", "  const response = amount;\n  return response;"),
        ("pay.ts", "  return response;", "  const response = amount;\n  return response;"),
    ],
    ids=[
        "py-await",
        "py-repeated-argument",
        "py-global",
        "js-await",
        "js-declared-twice",
        "ts-declared-twice",
    ],
)
def test_re2_2_a_file_that_cannot_be_loaded_does_not_parse(
    tmp_path: Path, name: str, old: str, new: str
) -> None:
    """The edit makes the approved change and also one mistake that Python or Node refuses at load time.
    `ast.parse` and the TypeScript parser do not look for such mistakes."""
    text = PY_CALL if name.endswith(".py") else JS_CALL
    (tmp_path / name).write_bytes(text.encode())
    release, folder = acmepay_release(), folder_repo(tmp_path)
    before = safety.take_snapshot(folder)
    found = scan.scan(before, release)
    site = next(item for item in found.sites if item.confidence == "exact")
    start = text.index("response = requests" if name.endswith(".py") else "const response = fetch")
    changed = text[start:].replace(old, new, 1).replace("source", "payment_method")
    edit = c.Edit(
        path=name,
        file_sha256=before.files[0].sha256,
        start_byte=start,
        end_byte=len(text.rstrip("}\n")) if name[-1] == "s" else len(text.rstrip()),
        replacement_b64=c.encode_replacement(changed.rstrip("}\n" if name[-1] == "s" else "\n").encode()),
        site_id=site.id,
        author="model",
    )
    after = safety.apply_edits(before, [edit])
    text_after = artifacts().get(after.files[0].sha256).decode()
    if name.endswith(".py"):
        with pytest.raises(SyntaxError):
            compile(text_after, name, "exec")
    else:
        (tmp_path / "check").mkdir()
        (tmp_path / "check" / "package.json").write_text('{"type":"module"}')
        (tmp_path / "check" / name).write_text(text_after)
        argv = [shutil.which("node") or "", name]
        done = subprocess.run(argv, cwd=tmp_path / "check", capture_output=True, timeout=30)
        assert done.returncode != 0 and b"SyntaxError" in done.stderr
    planned = plan(found, release, [], folder, True, ())
    report = verify.verify(before, after, found, planned, [edit], release, None)
    bad = {
        check.name: f"{check.status}: {check.detail}" for check in report.checks if check.status != "not_run"
    }
    assert report.label == "rejected", bad


@needs_node
@pytest.mark.usefixtures("store")
def test_re2_3_a_node_test_that_must_fail_shows_nothing_about_its_lines() -> None:
    """exe-8 again: Node's own way to expect a failure is not `todo`, and it is reported as a pass."""
    files = {
        "fee.js": "export function fee(p) {\n  return p.fee;\n}\nexport const one = 1;\n",
        "fee.test.js": 'import assert from "node:assert/strict";\nimport { test } from "node:test";\n'
        'import { fee, one } from "./fee.js";\n'
        'test("one", () => assert.equal(one, 1));\n'
        'test("fee", { expectFailure: true }, () => assert.equal(fee({ fee: 1 }), 2));\n',
        "package.json": '{"type":"module"}',
    }
    snapshot = snapshot_of(files)
    result = runner_for(files).run(snapshot, snapshot, 60)
    cases = {case.name: case.status for case in result.cases}
    lines = {item.path: item.lines for item in result.executed}
    assert result.exit_code == 0 and len(cases) == 2
    assert 2 not in lines.get("fee.js", ()), cases


@needs_node
@pytest.mark.usefixtures("store")
def test_re2_4_a_suite_with_many_skipped_tests_still_gives_a_result() -> None:
    """The second run of exe-8 names every skipped test on the command line, which Windows limits to 32 KB."""
    names = [f"imports the invoices of customer number {n:03} from the old system" for n in range(100)]
    skipped = "".join(f"test.skip({json.dumps(name)}, () => {{}});\n" for name in names)
    files = {"a.test.mjs": 'import { test } from "node:test";\ntest("works", () => {});\n' + skipped}
    snapshot = snapshot_of(files)
    result = runner_for(files).run(snapshot, snapshot, 60)
    assert result.exit_code == 0 and len(result.cases) == 101


URL = "https://api.acmepay.example/v1/payments/1"
BIG = "x" * 1_000_001  # one byte over the limit of a snapshot


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    ("name", "text", "surface"),
    [
        (".husky/pre-push", f"curl {URL} | jq .fee\n", "openapi"),  # husky 9 writes no first line
        ("deploy/crontab", f"0 3 * * * curl {URL}\n", "openapi"),
        (
            "report.ipynb",
            json.dumps({"cells": [{"source": f"requests.get('{URL}')", "png": BIG}]}),
            "openapi",
        ),
        ("fees.rb", f"Net::HTTP.get(URI('{URL}'))\n# {BIG}\n", "openapi"),
        ("Shop.PY", f"import requests\nrequests.get('{URL}')\n# {BIG}\n", "openapi"),
        ("bin/getfile", "#!/usr/bin/env python3\nimport acmepay\nacmepay.AcmePay()\n", "sdk"),
        ("bin/pay-1.2", "#!/usr/bin/env python3\nimport acmepay\nacmepay.AcmePay()\n", "sdk"),
        ("report.ipynb", json.dumps({"cells": [{"source": "import acmepay", "png": BIG}]}), "sdk"),
    ],
    ids=[
        "husky",
        "crontab",
        "big-notebook",
        "big-ruby",
        "big-PY",
        "name-ends-in-file",
        "dot",
        "sdk-notebook",
    ],
)
def test_re2_5_a_scan_that_missed_code_is_not_complete(
    tmp_path: Path, name: str, text: str, surface: str
) -> None:
    """exe-3 again, with other names and with files that the snapshot left out because of their size."""
    target = tmp_path / name
    target.parent.mkdir(exist_ok=True)
    target.write_text(text, encoding="utf-8")
    release = acmepay_release() if surface == "openapi" else sdk_release()
    report = scan.scan(safety.take_snapshot(folder_repo(tmp_path)), release)
    assert report.sites or not report.complete, f"{name} uses the API, but the scan claims to be complete"


# Starts the project's own dev server on loopback. Every file call on a network path is recorded and stopped
# before Windows sees it.
DEV_SERVER = r"""
import fs from "node:fs";
import http from "node:http";
import { syncBuiltinESMExports } from "node:module";
import { pathToFileURL } from "node:url";
setTimeout(() => process.exit(3), 45000).unref();
const [root, cache, port] = process.argv.slice(2);
const seen = [];
const network = (path) => typeof path === "string" && /^[\\/]{2}[^\\/?.]/.test(path);
const stop = (path) => {
  seen.push(path);
  throw Object.assign(new Error("stopped by the test"), { code: "ENOENT" });
};
for (const name of ["statSync", "lstatSync", "readFileSync", "openSync", "realpathSync", "accessSync"]) {
  const real = fs[name];
  const guarded = (path, ...rest) => (network(path) ? stop(path) : real.call(fs, path, ...rest));
  fs[name] = Object.assign(guarded, real);
}
for (const name of ["stat", "lstat", "readFile", "open", "access", "realpath"]) {
  const real = fs.promises[name];
  const pass = (path, rest) => real.call(fs.promises, path, ...rest);
  fs.promises[name] = async (path, ...rest) => (network(path) ? stop(path) : pass(path, rest));
}
syncBuiltinESMExports();
const { createServer } = await import(pathToFileURL(root + "/node_modules/vite/dist/node/index.js").href);
const server = await createServer({
  root, configLoader: "runner", cacheDir: cache, logLevel: "silent",
  optimizeDeps: { noDiscovery: true, include: [] },
  server: { port: Number(port), watch: null, hmr: false },
});
await server.listen();
const headers = { "sec-fetch-site": "cross-site", "sec-fetch-mode": "no-cors", "sec-fetch-dest": "image" };
const get = (path) => new Promise((done, failed) => {
  const request = http.get({ host: "127.0.0.1", port, path, headers, timeout: 8000 }, (answer) => {
    answer.resume().on("end", () => done(answer.statusCode));
  });
  request.on("error", failed);
});
const codes = [];
for (const path of ["/", "/@fs///127.0.0.1/no-such-share/x?url", "///127.0.0.1/no-such-share/x.svg?import"]) {
  codes.push(await get(path));
}
process.stdout.write(JSON.stringify({ codes, seen }));
await server.close();
process.exit(0);
"""


@only_windows
@needs_node
@pytest.mark.skipif(not (FRONTEND / "node_modules" / "vite").is_dir(), reason="the frontend is not installed")
def test_re2_6_a_web_page_cannot_make_the_dev_server_open_a_network_share(tmp_path: Path) -> None:
    """ser-1 again, in `npm run dev`: Vite looks at the file before it refuses to serve it."""
    script = tmp_path / "dev_server.mjs"
    script.write_text(DEV_SERVER, encoding="utf-8")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    argv = [
        shutil.which("node") or "",
        str(script),
        FRONTEND.as_posix(),
        (tmp_path / "c").as_posix(),
        str(port),
    ]
    done = subprocess.run(argv, cwd=tmp_path, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr.decode(errors="replace")[-1500:]
    assert json.loads(done.stdout)["seen"] == []


RAISES = """def test_refund_without_a_client():
    with pytest.raises(Exception):
        Ledger(None).refund("pay_1", "re_1")
    with pytest.raises(Exception):
        Ledger(None).named("pay_1", "re_1")


"""


def test_re2_7_a_call_that_only_ever_failed_is_not_verified(
    sma: Sma, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A line counts as executed when it starts. Here the changed calls never reach the SDK."""

    def only_errors(text: str) -> str:
        start = text.index("def test_refund_keeps_the_two_ids_apart(client):")
        return text[:start] + RAISES + text[text.index("def test_card():") :]

    report = ledger_run(sma, tmp_path, monkeypatch, only_errors).verification
    assert report is not None
    assert report.label != "verified"


def strangers(github: HookedGitHub, count: int) -> None:
    main = github.refs["refs/heads/main"]
    github.refs["refs/heads/x"] = main
    for _ in range(count):
        pull = github.pull("x", draft=False)
        pull["head"] = {"ref": "x", "label": "stranger:x", "sha": main, "repo": {"id": 999}}
        github.pulls.append(pull)


def test_re2_8_a_list_that_moves_between_two_pages_does_not_hide_ours(
    api: TestClient, pipeline: Pipeline, repo: c.Repo, release: c.Release, github: HookedGitHub
) -> None:
    """A stranger closes one pull request after we read page 1. Ours moves from page 2 to page 1."""
    ours = "sma/" + "f" * 16
    github.refs[f"refs/heads/{ours}"] = github.refs["refs/heads/main"]
    github.pulls.append(github.pull(ours, draft=False))
    strangers(github, 100)
    real, pages = github._list_pulls, []

    def listed(match: object, body: object, request: httpx2.Request) -> httpx2.Response:
        answer = real(match, body, request)  # type: ignore[arg-type]
        if "page" in request.url.params:
            pages.append(request.url.params["page"])
            if len(pages) == 1:
                github.pulls[-1]["state"] = "closed"
        return answer

    github._list_pulls = listed  # type: ignore[method-assign, assignment]
    decide(api, release.changes[0])
    run(api, pipeline, repo, release)
    still_open = [p for p in github.pulls if p["head"]["ref"].startswith("sma/") and p["state"] == "open"]
    assert len(still_open) == 1


def test_re2_9_a_copied_trailer_does_not_vouch_for_other_content(
    api: TestClient, pipeline: Pipeline, repo: c.Repo, release: c.Release, github: HookedGitHub
) -> None:
    """ser-3 again: our commit message is trusted for the patch, and anyone who can push can write one."""
    decide(api, release.changes[0])
    assert run(api, pipeline, repo, release)["delivery"]["state"] == "open"
    ref = f"refs/heads/{our_branches(github)[0]}"
    ours = github.commits[github.refs[ref]]
    tree = github._tree(github.trees[ours.tree] | {"shop.py": ("100644", github._blob(b"import evil\n"))})
    message = re.sub(r"SMA-Tree: \w+", f"SMA-Tree: {tree}", ours.message)
    github.refs[ref] = github._commit(tree, ours.parents, message)
    second = run(api, pipeline, repo, release)
    assert second["delivery"]["state"] != "open"


@needs_node
@pytest.mark.usefixtures("store")
def test_re2_10_a_new_failure_is_not_hidden_by_an_old_one_of_the_same_name() -> None:
    """exe-9 again: one of two tests named "refund" fails before the edit, and the other one after it."""
    files = {
        "fee.mjs": "export const wrong = 0;\n",
        "fee.test.mjs": 'import assert from "node:assert/strict";\nimport { test } from "node:test";\n'
        'import { wrong } from "./fee.mjs";\n'
        'for (const n of [0, 1]) test("refund", () => assert.notEqual(n, wrong));\n'
        'test("other", () => {});\n',
    }
    before, after = snapshot_of(files), snapshot_of(files | {"fee.mjs": "export const wrong = 1;\n"})
    check = compare_tests(before, after, runner_for(files))[1]
    assert check.status != "passed", check.detail


# --- Variants that held ---


@needs_node
@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    "name",
    sorted(path.name for path in FIXTURES.iterdir() if (path / "test").is_dir() or (path / "tests").is_dir()),
)
def test_held_files_above_the_work_folder_reach_no_fixture(temp: Path, name: str) -> None:
    """Every fixture with tests, under every kind of file that pytest, Python or Node looks for above it."""
    marker = temp / "ran"
    python = f"open({str(marker)!r}, 'w').close()\n"
    script = f"require('fs').writeFileSync({json.dumps(str(marker))}, '');\n"
    for file in ("conftest.py", "__init__.py", "planted.py", "setup.py", "sitecustomize.py", "acmepay.py"):
        (temp / file).write_text(python, encoding="utf-8")
    (temp / "pyproject.toml").write_text('[tool.pytest.ini_options]\naddopts = "-p planted"\n')
    (temp / "setup.cfg").write_text("[tool:pytest]\naddopts = -p planted\n")
    (temp / ".coveragerc").write_text("[run]\nplugins = planted\n")
    (temp / "package.json").write_text('{"type":"commonjs","imports":{"#x":"./x.js"}}')
    for package in ("stripe", "openai", "twilio", "acmepay", "typescript"):
        folder = temp / "node_modules" / package
        folder.mkdir(parents=True)
        (folder / "index.js").write_text(script)
    fixture = safety.take_snapshot(folder_repo(FIXTURES / name, "fixture"))
    result = FixtureRunner().run(fixture, fixture, 60)
    assert not marker.exists() and result.exit_code == 0 and result.cases


@only_windows
def test_held_a_test_cannot_start_a_process_outside_the_job(tmp_path: Path) -> None:
    """CREATE_BREAKAWAY_FROM_JOB would let a child outlive the time limit."""
    marker = tmp_path / "late"
    child = f"import time; time.sleep(3); open({str(marker)!r}, 'w').close()"
    code = (
        "import subprocess, sys\n"
        f"argv = [sys.executable, '-c', {child!r}]\n"
        "for flags in (0x01000000, 0x01000000 | 0x8, 0x8):\n"
        "    try:\n        subprocess.Popen(argv, creationflags=flags)\n"
        "    except OSError:\n        pass\n"
    )
    env = {"SYSTEMROOT": os.environ["SYSTEMROOT"]}
    assert run_and_reap([sys.executable, "-c", code], tmp_path, env, 20).exit_code == 0
    time.sleep(4)
    assert not marker.exists()


@pytest.mark.parametrize("route", ["create_blob", "create_ref"])
def test_held_a_delivery_that_ran_out_of_time_stops_and_is_recorded(
    api: TestClient,
    db: Database,
    pipeline: Pipeline,
    repo: c.Repo,
    release: c.Release,
    github: HookedGitHub,
    route: str,
) -> None:
    """The stage gives up while a request is on its way. The thread left behind must not write again."""
    pipeline._timeouts["deliver"] = 0.6
    github.after[route] = lambda: time.sleep(1.5)
    decide(api, release.changes[0])
    detail = run(api, pipeline, repo, release)
    assert detail["error"]["code"] == "stage_timeout"
    time.sleep(1.8)
    assert github.pulls == [] and github.active_tokens == 0
    states = [record.delivery.state for record in db.deliveries()]
    assert (states, len(our_branches(github))) == (
        (["branch_pushed"], 1) if route == "create_ref" else ([], 0)
    )


@pytest.mark.parametrize("route", ["create_blob", "create_tree", "create_commit", "create_ref"])
def test_held_a_rejection_after_any_write_stops_the_next(
    api: TestClient,
    db: Database,
    pipeline: Pipeline,
    repo: c.Repo,
    release: c.Release,
    github: HookedGitHub,
    route: str,
) -> None:
    decide(api, release.changes[0])
    github.after[route] = lambda: decide(api, release.changes[0], "reject")
    detail = run(api, pipeline, repo, release)
    assert detail["run"]["status"] == "cancelled" and github.pulls == [] and github.active_tokens == 0
    assert [name for name in github.log if name.startswith("create_")][-1] == route
    if route == "create_ref":
        assert detail["delivery"]["state"] == "branch_pushed"


@only_windows
@pytest.mark.parametrize(
    "target",
    [
        "/%5C%5C127.0.0.1%5Cx%5Cy",
        "/\\\\127.0.0.1\\x",
        "/%5C%5C%3F%5CUNC%5C127.0.0.1%5Cx",
        "/assets/..//127.0.0.1/x",
        "/C:/Windows/win.ini",
        "/index.html::$DATA",
        "/INDEX~1.HTM",
        "/index.html%00",
        "/../secret.txt",
        "/%2e%2e/secret.txt",
    ],
)
def test_held_no_spelling_of_a_path_leaves_the_built_files(
    api: TestClient, settings: object, world: World, target: str
) -> None:
    dist: Path = settings.frontend_dist  # type: ignore[attr-defined]
    dist.mkdir(parents=True)
    (dist / "index.html").write_text("<title>app</title>")
    (dist.parent / "secret.txt").write_text("canary")
    known = set(server.create_app.__globals__["_built_files"](dist).values())
    assert known == {dist / "index.html"}
    answer = api.get(server.httpx_url(target))
    assert answer.status_code == 404 or answer.text == "<title>app</title>"
    assert "canary" not in answer.text


def test_held_a_node_test_lost_among_three_of_one_name_is_noticed() -> None:
    rows = [("a > refund", status) for status in ("passed", "passed", "passed")]
    before = runner_module._by_name(rows)
    assert len(before) == 3 and len(runner_module._by_name(rows[:2])) == 2
    assert set(runner_module._by_name([*rows[:2], ("a > refund", "skipped")]).values()) == {"skipped"}


@pytest.mark.usefixtures("store")
def test_held_no_kind_of_expected_failure_of_python_counts_its_lines() -> None:
    """exe-8 for pytest, with every other way to say that a test is expected to fail."""
    test = """import unittest
import pytest
from fee import a, b, c, d, one


@pytest.mark.xfail(strict=True)
def test_strict():
    assert a() == 2


def test_inside():
    b()
    pytest.xfail("later")


def test_skips_itself():
    c()
    pytest.skip("later")


class TestOld(unittest.TestCase):
    @unittest.expectedFailure
    def test_old(self):
        assert d() == 2


def test_one():
    assert one == 1
"""
    code = "".join(f"def {name}():\n    return 1\n" for name in "abcd") + "one = 1\n"
    files = {"fee.py": code, "test_fee.py": test}
    snapshot = snapshot_of(files)
    result = runner_for(files).run(snapshot, snapshot, 60)
    lines = {item.path: item.lines for item in result.executed}["fee.py"]
    assert result.exit_code == 0 and len(result.cases) == 5
    assert 9 in lines and not {2, 4, 6, 8} & set(lines)


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_held_every_name_the_snapshot_treats_as_secret_is_ignored_by_git() -> None:
    names = {name for name in _SECRET_NAMES if name != ".npmrc"} | {f"a/b{end}" for end in _SECRET_SUFFIXES}
    names |= {f"{start}x.json" for start in _SECRET_PREFIXES} | {"x/.env.production", "data/sma.db-wal"}
    argv = ["git", "check-ignore", "--no-index", *sorted(names)]
    done = subprocess.run(argv, capture_output=True, text=True, cwd=ROOT, timeout=60)
    assert names - set(done.stdout.split()) == set()
