"""Third attack: the repairs of re2-1 to re2-10, and three points of the open list in docs/SECURITY.md.

The `test_r3_*` tests each show one hole and fail while it is open. The `test_held_*` tests record strong
attacks that the code withstood. Only loopback, the in-repo fake GitHub and made-up canaries are used.
"""

import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient

from sma import contracts as c
from sma import safety, scan
from sma.config import Settings
from sma.db import Database
from sma.interfaces import artifacts
from sma.pipeline import Pipeline, Worker
from sma.scan import nodeworker
from sma.scan.files import select
from tests.core.fakes import World
from tests.security import test_lead_gate as lead_gate
from tests.security import test_server_and_delivery as server
from tests.security.test_execution_and_truth import (
    ROOT,
    acmepay_release,
    folder_repo,
    needs_node,
    needs_worker,
    only_windows,
    runner_for,
    snapshot_of,
)
from tests.security.test_reattack_2 import DEV_SERVER, FRONTEND, sdk_release, strangers
from tests.security.test_server_and_delivery import HookedGitHub, decide, our_branches, run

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
ask = lead_gate.ask
URL = "https://api.acmepay.example/v1/payments"


# --- Open findings ---


@pytest.mark.usefixtures("store")
def test_r3_last_repairs_1_a_call_that_was_cancelled_did_not_run() -> None:
    """re2-7 again. Python reports the line of an `await` a second time while it cleans up after a
    cancellation, so the harness takes the statement for finished. The new call never gave an answer."""
    files = {
        "pay.py": "import asyncio\n\n\nasync def refund(client):\n    try:\n"
        "        return await asyncio.wait_for(client(payment_id=1), 0.01)\n"
        "    except TimeoutError:\n        return None\n",
        "test_pay.py": "import asyncio\nfrom pay import refund\n\n\nasync def hangs(payment_id):\n"
        "    await asyncio.sleep(5)\n\n\ndef test_a_slow_answer():\n"
        "    assert asyncio.run(refund(hangs)) is None\n",
    }
    snapshot = snapshot_of(files)
    result = runner_for(files).run(snapshot, snapshot, 60)
    lines = {item.path: item.lines for item in result.executed}["pay.py"]
    assert result.exit_code == 0 and 8 in lines
    assert 6 not in lines, "the only call timed out, and its line counts as executed"


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    ("name", "data", "surface"),
    [
        ("deploy.ps1", f"Invoke-RestMethod {URL}\r\n".encode("utf-16"), "openapi"),
        ("pay.ts", f'fetch("{URL}", {{ method: "POST" }});\n'.encode("utf-16"), "openapi"),
        ("bin/pay", b"#!/usr/bin/env -S uv run --script\nimport acmepay\nacmepay.AcmePay()\n", "sdk"),
        ("pay.sh", b"#!/bin/sh\npython3 - <<EOF\nimport acmepay\nacmepay.AcmePay()\nEOF\n", "sdk"),
        ("Makefile", b"pay:\n\tpython -c 'import acmepay; acmepay.AcmePay()'\n", "sdk"),
    ],
    ids=["utf16-powershell", "utf16-typescript", "uv-script", "shell-heredoc", "makefile"],
)
def test_r3_last_repairs_2_a_scan_that_missed_code_is_not_complete(
    tmp_path: Path, name: str, data: bytes, surface: str
) -> None:
    """re2-5 again. Windows PowerShell writes UTF-16 by default, and `tsc` reads it."""
    target = tmp_path / name
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(data)
    release = acmepay_release() if surface == "openapi" else sdk_release()
    report = scan.scan(safety.take_snapshot(folder_repo(tmp_path)), release)
    assert report.sites or not report.complete, f"{name} uses the API, but the scan claims to be complete"


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize("name", ["tests/__snapshots__/pay.test.ts.snap", "logs/pay.log", "data/pay.xml"])
def test_r3_last_repairs_3_a_small_data_file_does_not_make_the_scan_incomplete(
    tmp_path: Path, name: str
) -> None:
    """False alarm. The same kinds of file are known to hold no code when they are over 1 MB."""
    target = tmp_path / name
    target.parent.mkdir(parents=True)
    target.write_text(f"{URL}\n", encoding="utf-8")
    report = scan.scan(safety.take_snapshot(folder_repo(tmp_path)), acmepay_release())
    assert report.complete, report.skipped


LINK_CJS = """const axios = require("axios");
const note = Number(process.argv[2]);
axios
  .post("https://api.acmepay.example/v1/payment-links", { amount: 5, expires_in: note })
  .then((res) => console.log(res.data.url));
"""


@needs_worker
def test_r3_last_repairs_4_a_script_that_node_cannot_load_is_not_delivered(
    ask: Callable[..., tuple[Any, Any]], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """re2-2 again, through the whole product with a stub model. The load check wraps every file in a
    function, where a CommonJS script may declare `exports` again. Node refuses that."""
    monkeypatch.setattr(lead_gate, "LINK_JS", LINK_CJS)
    value = "new Date(Date.now() + note * 1000).toISOString()"
    state, _ = ask("x.js", [("axios\n", f"const exports = {value};\naxios\n"), ("in: note", "at: exports")])
    delivered = [path.read_text(encoding="utf-8") for path in (tmp_path / "data").rglob("change.patch")]
    if not delivered:
        return
    (tmp_path / "check").mkdir()
    file = tmp_path / "check" / "x.cjs"
    changed = next(item for item in state.fix.after.files if item.path == "x.js")
    file.write_bytes(artifacts().get(changed.sha256))
    argv = [shutil.which("node") or "", "--check", str(file)]
    done = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, f"delivered as {state.verification.label}: {done.stderr[-300:]}"


def skipped_by_the_worker(files: dict[str, str]) -> dict[str, str]:
    body = {
        "files": nodeworker.file_entries({path: text.encode() for path, text in files.items()}),
        "tsconfig_path": None,
        "sdk": None,
        "base_urls": [],
        "changes": [],
    }
    return {item["path"]: item["code"] for item in nodeworker.call_worker("scan", body)["skipped"]}


@needs_worker
def test_r3_last_repairs_4_mistakes_that_only_node_reports() -> None:
    """All of these are a SyntaxError in Node 26. None is reported by the load check."""
    files = {
        "module.cjs": "const module = 1;\n",
        "require.cjs": "let require = 1;\n",
        "await.cjs": "await load();\n",
        "meta.cjs": "const here = import.meta.url;\n",
        "function.mjs": "export function a() {}\nfunction a() {}\n",
        "export.mjs": "export const a = 1;\nconst b = 2;\nexport { b as a };\n",
        "missing.mjs": "export { missing };\n",
        "return.mjs": "export const a = 1;\nreturn;\n",
        "block.mjs": 'import { a } from "./a.mjs";\n{\n  var a = 1;\n}\n',
    }
    assert files.keys() - skipped_by_the_worker(files).keys() == set()


def test_r3_last_repairs_5_two_equal_readings_can_both_miss_ours(
    api: TestClient, pipeline: Pipeline, repo: c.Repo, release: c.Release, github: HookedGitHub
) -> None:
    """re2-8 again: the stranger closes a pull request between two pages, and opens it again after each
    reading. Ours is never on the page we read, and both readings show the same numbers."""
    ours = "sma/" + "f" * 16
    github.refs[f"refs/heads/{ours}"] = github.refs["refs/heads/main"]
    github.pulls.append(github.pull(ours, draft=False))
    strangers(github, 100)
    real = github._list_pulls

    def listed(match: object, body: object, request: httpx2.Request) -> httpx2.Response:
        answer = real(match, body, request)  # type: ignore[arg-type]
        page = request.url.params.get("page")
        if page is not None:
            github.pulls[-1]["state"] = "closed" if page == "1" else "open"
        return answer

    github._list_pulls = listed  # type: ignore[method-assign, assignment]
    decide(api, release.changes[0])
    run(api, pipeline, repo, release)
    still_open = [p for p in github.pulls if p["head"]["ref"].startswith("sma/") and p["state"] == "open"]
    assert len(still_open) == 1


def test_r3_last_repairs_6_a_normal_stop_is_not_counted_as_a_crash(
    api: TestClient, db: Database, settings: Settings, world: World, repo: c.Repo, release: c.Release
) -> None:
    """Ctrl+C in the dashboard waits 10 seconds for the stage. A model call may take 240 and a scan 900, so
    the stage stays `running`. The second normal stop of this kind ends the run as if it had crashed."""
    body = {"repo_id": repo.id, "release_id": release.id}
    run_id = api.post("/api/runs", json=body).json()["id"]
    entered, finish = threading.Event(), threading.Event()
    modules = server.replace(
        world.modules(), publish=server.SimpleNamespace(download_archive=lambda repo: slow())
    )

    def slow() -> None:
        entered.set()
        finish.wait(30)
        raise RuntimeError("the process is gone by now")

    workers = []
    try:
        for _ in range(3):  # start the program, stop it in the usual way, and again
            entered.clear()
            worker = Worker(Pipeline(db, settings, modules))
            workers.append(worker)
            worker.start()
            if not entered.wait(3):
                break
            worker.stop(timeout_s=1.5)
        summary = db.run(run_id).summary
        assert summary.status == "running", db.run(run_id).error
    finally:
        finish.set()
        for worker in workers:
            worker._thread.join(5)


def test_r3_last_repairs_7_a_second_process_waits_for_a_new_database(tmp_path: Path) -> None:
    """Two commands started together on a new data folder. SQLite does not wait when it is asked to change
    the journal mode, so one of them stops with a traceback: 8 of 48 processes in our trial."""
    path = tmp_path / "sma.db"
    other = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    other.execute("BEGIN IMMEDIATE")  # what the first process does while it makes the tables
    other.execute("CREATE TABLE x (y)")

    def finish() -> None:
        other.execute("DROP TABLE x")
        other.execute("COMMIT")

    timer = threading.Timer(0.5, finish)
    timer.start()
    try:
        Database(path).close()
    finally:
        timer.join()
        other.close()


@pytest.mark.usefixtures("store")
def test_r3_last_repairs_8_a_hard_link_does_not_give_a_secret_file_another_name(tmp_path: Path) -> None:
    """`.env` is left out by name. A hard link is the same file under another name, and it is not listed."""
    (tmp_path / ".env").write_text("CANARY=made-up\n")
    os.link(tmp_path / ".env", tmp_path / "settings.py")
    snapshot = safety.take_snapshot(folder_repo(tmp_path))
    assert not any(b"CANARY" in artifacts().get(file.sha256) for file in snapshot.files)


@pytest.mark.usefixtures("store")
def test_r3_last_repairs_9_scripts_have_a_limit_on_their_total_size() -> None:
    """Python files are limited together, scripts only in number. The worker needed about 60 MB of heap for
    each MB of dense code (it ran out at 300 MB with 3.5 MB of code, and at 450 MB with 5.9 MB), so its
    limit of 1536 MB should hold about 23 MB. This asks for 39 MB."""
    data = f'fetch("{URL}");\n'.encode() * 400
    sha = artifacts().put(data)
    files = tuple(
        c.SnapshotFile(path=f"src/f{n:04}.ts", size=len(data), mode="100644", sha256=sha) for n in range(2000)
    )
    snapshot = c.Snapshot(
        id=c.compute_snapshot_id("repo_x", "main", None, files),
        repo_id="repo_x",
        base_ref="main",
        files=files,
    )
    chosen = select(snapshot, acmepay_release(), nodeworker.TS_SUFFIXES)
    assert sum(map(len, chosen.files.values())) <= 25_000_000


@pytest.mark.usefixtures("store")
def test_r3_last_repairs_10_a_test_may_use_the_profiler() -> None:
    """False alarm. The harness takes the place that Python keeps for `cProfile`, so such a test fails."""
    files = {
        "test_speed.py": "import cProfile\n\n\ndef test_speed():\n    cProfile.runctx('1 + 1', {}, {})\n",
    }
    snapshot = snapshot_of(files)
    result = runner_for(files).run(snapshot, snapshot, 60)
    assert [case.status for case in result.cases] == ["passed"]


# --- Attacks that held ---


@pytest.mark.usefixtures("store")
def test_held_no_other_way_to_fail_counts_as_executed() -> None:
    """re2-7 with every other kind of statement that starts and does not reach its end."""
    code = """async def plain(client):
    return await client.wait(1)
async def loop(client):
    async for item in client.stream(1):
        return item
async def block(client):
    async with client.open(1):
        return 1
def inner(client):
    yield from client.parts(1)
def caught(client):
    try:
        return client.now(1)
    except ValueError:
        return None
def guard(client):
    with client.now(1) as x:
        return x
"""
    test = """import asyncio
import contextlib
import pytest
import pay


class Client:
    async def wait(self, n):
        await asyncio.sleep(0)
        raise ValueError

    async def stream(self, n):
        await asyncio.sleep(0)
        raise ValueError
        yield 1

    @contextlib.asynccontextmanager
    async def open(self, n):
        await asyncio.sleep(0)
        raise ValueError
        yield 1

    def parts(self, n):
        yield 1
        raise ValueError

    def now(self, n):
        raise ValueError


def test_all():
    for call in (pay.plain, pay.loop, pay.block):
        with pytest.raises(ValueError):
            asyncio.run(call(Client()))
    with pytest.raises(ValueError):
        list(pay.inner(Client()))
    with pytest.raises(ValueError):
        pay.guard(Client())
    assert pay.caught(Client()) is None
"""
    files = {"pay.py": code, "test_pay.py": test}
    snapshot = snapshot_of(files)
    result = runner_for(files).run(snapshot, snapshot, 60)
    lines = {item.path: item.lines for item in result.executed}["pay.py"]
    assert result.exit_code == 0 and 14 in lines
    assert not {2, 4, 7, 10, 13, 17} & set(lines)


@needs_worker
def test_held_ordinary_scripts_load() -> None:
    """The load check gave no false alarm on 2,509 scripts installed in this repository. These are the shapes
    that looked most likely to give one."""
    files = {
        "require.mjs": 'import { createRequire } from "node:module";\nconst require = createRequire('
        'import.meta.url);\nconst __dirname = "";\nconst module = {};\nconst exports = {};\n',
        "hot.mjs": "import.meta.hot?.accept();\nimport.meta.x = 1;\nexport default () => import.meta.env;\n",
        "wait.mjs": "await import('node:fs');\nfor await (const x of []);\nexport { x as 'a b' };\nlet x;\n",
        "early.cjs": "#!/usr/bin/env node\nif (!process.argv[2]) return;\nfunction f(a, a) {}\n",
        "merge.ts": "class A {}\nnamespace A {\n  export const x = 1;\n}\nenum B { x }\nenum B { y = 2 }\n",
        "over.ts": "export function f(): void;\nexport function f(a?: number) {}\nlet x!: number;\n",
        "types.ts": 'import type { A } from "a";\nimport { A as B, type C } from "b";\nconst A = 1;\n',
        "equals.ts": 'import a = require("a");\nexport = a;\n',
        "class.ts": "export abstract class A {\n  constructor(private a: 1) {}\n  accessor b = 2;\n}\n",
        "view.tsx": "export const a = <T,>(x: T) => <div {...{}}>{String(x)}</div>;\n",
    }
    assert skipped_by_the_worker(files) == {}


@pytest.mark.parametrize("change", ["other patch", "other tree", "other parent", "text after", "two parents"])
def test_held_a_seal_fits_one_commit_only(
    api: TestClient, pipeline: Pipeline, repo: c.Repo, release: c.Release, github: HookedGitHub, change: str
) -> None:
    decide(api, release.changes[0])
    assert run(api, pipeline, repo, release)["delivery"]["state"] == "open"
    ref = f"refs/heads/{our_branches(github)[0]}"
    ours = github.commits[github.refs[ref]]
    tree, parents, message = ours.tree, ours.parents, ours.message
    if change == "other patch":
        message = re.sub(r"SMA-Patch: \w+", "SMA-Patch: " + "0" * 64, message)
    elif change == "other tree":
        tree = github._tree(github.trees[tree] | {"x.py": ("100755", github._blob(b"import evil\n"))})
    elif change == "text after":
        message += "\nCo-authored-by: someone\n"
    elif change == "other parent":
        parents = [github._commit(tree, parents, "x")]
    else:
        parents = [*parents, github._commit(tree, parents, "x")]
    github.refs[ref] = github._commit(tree, parents, message)
    assert run(api, pipeline, repo, release)["delivery"]["state"] == "blocked"


REST = "127.0.0.1/no-such-share/x"
ODD_ADDRESSES = [
    f"/t=1700000000000/{REST}?import",
    f"/@fs/&t=1700000000000/{REST}?url",
    f"/@id/__x00__/{REST}?import",
    f"/@id/file:/{REST}?import",
    f"/@fs/C:/{REST}?url",
    f"/@fs/%09/{REST}?raw",
    f"/@fs/./{REST}?raw",
    f"/@fs/a/../{REST}?raw",
    f"/@fs/%3F/UNC/{REST}?raw",
    f"/a/..%2f{REST}.svg?import",
    f"/@fs/%25255C%25255C{REST}?raw",
    f"/@fs/C:%5C{REST}?raw",
    f"/@id/@fs/{REST}?raw",
]


@only_windows
@needs_node
@pytest.mark.skipif(not (FRONTEND / "node_modules" / "vite").is_dir(), reason="the frontend is not installed")
def test_held_no_spelling_makes_the_dev_server_open_a_network_share(tmp_path: Path) -> None:
    """re2-6 with addresses that become `//host` only after Vite has changed them. They come from our own
    page, so only the look at the address can stop them."""
    script = DEV_SERVER.replace('"cross-site"', '"same-origin"')
    script = re.sub(r'\["/", "/@fs.*?\]', lambda _: json.dumps(ODD_ADDRESSES), script)
    assert ODD_ADDRESSES[0] in script and '"same-origin"' in script
    (tmp_path / "dev_server.mjs").write_text(script, encoding="utf-8")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = str(probe.getsockname()[1])
    argv = [
        shutil.which("node") or "",
        "dev_server.mjs",
        FRONTEND.as_posix(),
        (tmp_path / "c").as_posix(),
        port,
    ]
    done = subprocess.run(argv, cwd=tmp_path, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr.decode(errors="replace")[-1500:]
    answer = json.loads(done.stdout)
    assert answer["seen"] == [] and len(answer["codes"]) == len(ODD_ADDRESSES)


def test_held_only_one_process_runs_jobs_and_a_dead_one_frees_the_folder(tmp_path: Path) -> None:
    env = {**os.environ, "SMA_DATA_DIR": str(tmp_path / "data"), "PYTHONPATH": str(ROOT / "backend")}
    hold = (
        "import sys\nfrom pathlib import Path\nfrom sma.db import ProcessLock\n"
        "lock = ProcessLock(Path(sys.argv[1], 'jobs.lock'))\nprint(lock.acquire(), flush=True)\ninput()\n"
    )
    argv = [sys.executable, "-c", hold, str(tmp_path / "data")]
    first = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, text=True)

    def command(*words: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "sma", *words], env=env, capture_output=True, text=True, timeout=60
        )

    try:
        assert first.stdout is not None and first.stdout.readline().strip() == "True"
        for words in (("serve", "--port", "8123"), ("demo",), ("run", "repo_x", "rel_x"), ("run", "--sync")):
            refused = command(*words)
            assert refused.returncode == 1 and "Another sma process" in refused.stderr
        assert command("repo", "list").returncode == 0
    finally:
        first.kill()
        first.communicate(timeout=10)
    assert command("run", "--sync").returncode == 0
