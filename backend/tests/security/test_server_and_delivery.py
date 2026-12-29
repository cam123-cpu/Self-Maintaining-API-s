"""Attacks on the loopback server, the approvals and the delivery (threats T12, T13, T17, T18, T19).

Only the in-repo fake GitHub and loopback are used; every secret is a made-up canary. The `test_ser_*` tests
each show one hole and fail while it is open. The tests below "Attacks that held" record strong attacks the
code withstood.
"""

import json
import logging
import os
import re
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from sma import contracts as c
from sma import publish
from sma.api import create_app
from sma.config import Settings, set_settings
from sma.db import Database, DiskStore, now
from sma.interfaces import artifacts, set_artifact_store
from sma.pipeline import Pipeline, Worker
from sma.publish.fake_github import WRITES, FakeGitHub
from sma.publish.github import GitHub
from tests.core.fakes import World, make_change, make_release

BASE = "http://127.0.0.1:8000"
CLIENT = {"X-SMA-Client": "test"}
OUR_BRANCH = re.compile(r"sma/[0-9a-f]{16}")
# The two token shapes GitHub uses, and one it might use next. All made up.
TOKEN = "ghs_678_" + "eyJhbGciOiJSUzI1NiJ9" + ".eyJjYW5hcnkiOiJzZXItOSJ9" + ".Y2FuYXJ5LXNpZ25hdHVyZQ"
FUTURE_TOKEN = "gha9." + "canary~" * 5 + "Zz"


class IdleWorker(Worker):
    def start(self) -> None: ...


class HookedGitHub(FakeGitHub):
    """Calls `after[route]` once, right after GitHub did that request. Lists pull requests in pages."""

    def __init__(self) -> None:
        super().__init__()
        self.after: dict[str, Callable[[], object]] = {}
        self.token = TOKEN

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        response = super().handle(request)
        hook = self.after.pop(self.log[-1], None)
        if hook is not None:
            hook()
        return response

    def _mint_token(self, match: Any, body: dict[str, Any], request: httpx2.Request) -> httpx2.Response:
        reply = super()._mint_token(match, body, request).json()
        return httpx2.Response(201, json=reply | {"token": self.token})

    def _list_pulls(self, match: Any, body: dict[str, Any], request: httpx2.Request) -> httpx2.Response:
        found = super()._list_pulls(match, body, request).json()
        if request.url.params.get("direction") == "asc":
            found.reverse()
        size = min(int(request.url.params.get("per_page", 30)), 100)
        first = (int(request.url.params.get("page", 1)) - 1) * size
        return httpx2.Response(200, json=found[first : first + size])


@pytest.fixture(scope="module")
def key_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = (serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    path = tmp_path_factory.mktemp("key") / "app-key"
    path.write_bytes(key.private_bytes(*pem))
    return path


@pytest.fixture
def settings(tmp_path: Path, key_file: Path) -> Iterator[Settings]:
    settings = Settings(
        root=tmp_path,
        data_dir=tmp_path / "data",
        publish="github",
        github_app_id="12345",
        github_installation_id="678",
        github_private_key_file=key_file,
        github_allowlist=frozenset({"acme-snacks/reports"}),
    )
    set_settings(settings)
    yield settings
    set_settings(None)


@pytest.fixture
def db(settings: Settings) -> Iterator[Database]:
    set_artifact_store(DiskStore(settings.data_dir / "artifacts"))
    database = Database(settings.data_dir / "sma.db")
    yield database
    database.close()
    set_artifact_store(None)


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def github(world: World, monkeypatch: pytest.MonkeyPatch) -> HookedGitHub:
    fake = HookedGitHub()
    fake.commit_files("main", {path: text.encode() for path, text in world.files.items()})
    monkeypatch.setattr(publish, "GitHub", lambda: GitHub(fake.transport()))
    monkeypatch.setattr("sma.publish.delivery.SECONDS_BETWEEN_WRITES", 0.0)
    return fake


@pytest.fixture
def pipeline(db: Database, settings: Settings, world: World, github: HookedGitHub) -> Pipeline:
    """Toy stages up to the pull request text, then the real `publish.deliver` against the fake GitHub."""
    modules = world.modules()
    real = SimpleNamespace(
        compose=world.compose,
        deliver=publish.deliver,
        download_archive=lambda repo: c.RepoArchive(
            sha256=artifacts().put(b"tar"), base_sha=github.refs["refs/heads/main"]
        ),
    )
    return Pipeline(db, settings, replace(modules, publish=real))


@pytest.fixture
def repo(db: Database) -> c.Repo:
    repo = c.Repo(
        id="repo_reports",
        numeric_id=700100200,
        name="reports",
        source="github",
        full_name="acme-snacks/reports",
        allow_publish=True,
    )
    db.save_repo(repo, "test")
    return repo


@pytest.fixture
def release(db: Database) -> c.Release:
    release = make_release()
    db.save_release(release)
    return release


@pytest.fixture
def api(db: Database, settings: Settings, pipeline: Pipeline) -> Iterator[TestClient]:
    app = create_app(db, settings, IdleWorker(pipeline), ())
    with TestClient(app, base_url=BASE, headers=CLIENT, raise_server_exceptions=False) as client:
        yield client


def decide(api: TestClient, change: c.ChangeSpec, decision: str = "approve") -> None:
    body = {"decision": decision, "fingerprint": change.fingerprint}
    assert api.post(f"/api/changes/{change.id}/decision", json=body).status_code == 200


def run(api: TestClient, pipeline: Pipeline, repo: c.Repo, release: c.Release) -> dict[str, Any]:
    body = {"repo_id": repo.id, "release_id": release.id}
    run_id = api.post("/api/runs", json=body).json()["id"]
    pipeline.execute(run_id)
    return api.get(f"/api/runs/{run_id}").json()


def our_branches(github: FakeGitHub) -> list[str]:
    return [branch for branch in github.branches() if OUR_BRANCH.fullmatch(branch)]


# --- Open holes ---


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows reads //host/share as a network path")
@pytest.mark.parametrize("target", ["///127.0.0.1/no-such-share/x", "/%2F%2F127.0.0.1/no-such-share/x"])
def test_ser_1_a_web_page_cannot_make_the_server_open_a_network_share(
    api: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    """An image tag on any site is enough. Windows signs in to the named host with the user's account."""
    settings.frontend_dist.mkdir(parents=True)
    (settings.frontend_dist / "index.html").write_text("<title>app</title>")
    touched: list[str] = []

    def record(original: Callable[..., Any]) -> Callable[..., Any]:
        def call(path: Any, *args: Any, **named: Any) -> Any:
            text = os.fspath(path) if not isinstance(path, int) else ""
            if str(text).startswith(("\\\\", "//")) and not str(text).startswith(("\\\\?\\", "\\\\.\\")):
                touched.append(str(text))
                raise FileNotFoundError(2, "stopped by the test before any network use")
            return original(path, *args, **named)

        return call

    monkeypatch.setattr("ntpath._getfinalpathname", record(__import__("nt")._getfinalpathname))
    monkeypatch.setattr("ntpath._nt_readlink", record(__import__("nt").readlink))
    for name in ("stat", "lstat", "open"):
        monkeypatch.setattr(os, name, record(getattr(os, name)))
    image = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "image"}
    api.get(httpx_url(target), headers=image)
    assert touched == []


def httpx_url(target: str) -> str:
    """The absolute address, so that the client does not read `//` as the start of a host."""
    return BASE + target


def test_ser_2_a_rejection_during_delivery_stops_the_push(
    api: TestClient, db: Database, pipeline: Pipeline, repo: c.Repo, release: c.Release, github: HookedGitHub
) -> None:
    """The dashboard answers 200 to "Reject" and records it; afterwards the branch is still pushed."""
    change = release.changes[0]
    decide(api, change)
    github.after["create_blob"] = lambda: decide(api, change, "reject")
    run(api, pipeline, repo, release)
    assert db.approvals(release)[change.id].decision == "reject"
    assert "create_ref" not in github.log and github.pulls == []


def test_ser_3_an_open_pull_request_with_other_content_is_not_shown_as_this_one(
    api: TestClient,
    db: Database,
    pipeline: Pipeline,
    repo: c.Repo,
    github: HookedGitHub,
    world: World,
) -> None:
    """Approve two changes, deliver, reject one, run again. The second run must not say that its smaller
    patch is what is open on GitHub: the rejected change is still in there."""
    world.files["shop.py"] = "a = old_name(1)\nb = older_name(2)\n"
    github.commit_files("main", {"shop.py": world.files["shop.py"].encode()})
    base = make_release()
    changes = [make_change(base.id, name, "new_name") for name in ("old_name", "older_name")]
    release = c.Release.model_validate(base.model_dump() | {"changes": changes})
    db.save_release(release)
    for change in changes:
        decide(api, change)
    assert run(api, pipeline, repo, release)["delivery"]["state"] == "open"

    decide(api, changes[1], "reject")
    second = run(api, pipeline, repo, release)
    shown = api.get(f"/api/runs/{second['run']['id']}/pull-request").json()
    assert "older_name" not in "".join(line for line in shown["patch"].splitlines() if line[:1] in "+-")
    head = github.commits[github.refs[f"refs/heads/{github.pulls[0]['head']['ref']}"]]
    really_open = github.blobs[github.trees[head.tree]["shop.py"][1]].decode()
    assert shown["delivery"]["state"] != "open" or "older_name" in really_open


def test_ser_4_withdrawn_draft_permission_counts_for_a_run_that_has_not_delivered(
    api: TestClient,
    db: Database,
    pipeline: Pipeline,
    repo: c.Repo,
    release: c.Release,
    github: HookedGitHub,
    world: World,
) -> None:
    """The model switch and `allow_publish` are read again before use; this switch is not."""
    world.label_tests = False
    db.save_repo(repo.model_copy(update={"allow_unverified_draft": True}), "test")
    decide(api, release.changes[0])

    def withdraw() -> None:
        reply = api.patch(f"/api/repos/{repo.id}", json={"allow_unverified_draft": False})
        assert reply.json()["repo"]["allow_unverified_draft"] is False

    world.hooks["snapshot"] = withdraw
    run(api, pipeline, repo, release)
    assert our_branches(github) == [] and github.pulls == []


def test_ser_5_a_push_that_the_kill_switch_cut_off_is_recorded(
    api: TestClient, db: Database, pipeline: Pipeline, repo: c.Repo, release: c.Release, github: HookedGitHub
) -> None:
    """The code is on GitHub, where it can start CI. The operator must be able to see that."""
    decide(api, release.changes[0])
    github.after["create_ref"] = lambda: api.post("/api/kill-switch", json={"engaged": True})
    detail = run(api, pipeline, repo, release)
    assert detail["run"]["status"] == "cancelled" and github.pulls == []
    (branch,) = our_branches(github)
    told = json.dumps([detail, db.audit_entries()]) + "".join(
        record.delivery.model_dump_json() for record in db.deliveries()
    )
    assert "branch_pushed" in told or branch in told


def test_ser_5b_the_audit_log_tells_a_real_pull_request_from_a_dry_run(
    api: TestClient, db: Database, pipeline: Pipeline, repo: c.Repo, release: c.Release, github: HookedGitHub
) -> None:
    decide(api, release.changes[0])
    detail = run(api, pipeline, repo, release)
    assert detail["delivery"]["mode"] == "github" and len(github.pulls) == 1
    log = json.dumps(db.audit_entries())
    assert "github" in log.lower() or detail["delivery"]["url"] in log


def test_ser_6_pull_requests_of_strangers_cannot_hide_ours(
    api: TestClient, pipeline: Pipeline, repo: c.Repo, release: c.Release, github: HookedGitHub
) -> None:
    """In a public repository anybody can open 100 pull requests, which pushes ours off the first page."""
    main = github.refs["refs/heads/main"]
    github.refs["refs/heads/sma/" + "f" * 16] = main
    github.pulls.append(github.pull("sma/" + "f" * 16, draft=False))
    github.refs["refs/heads/x"] = main
    for _ in range(100):
        pull = github.pull("x", draft=False)
        pull["head"] = {"ref": "x", "label": "stranger:x", "sha": main, "repo": {"id": 999}}
        github.pulls.append(pull)
    decide(api, release.changes[0])
    run(api, pipeline, repo, release)
    ours = [p for p in github.pulls if OUR_BRANCH.fullmatch(p["head"]["ref"]) and p["state"] == "open"]
    assert len(ours) == 1


def test_ser_7_equal_detections_are_queued_once(api: TestClient, db: Database) -> None:
    """A run is refused while an equal one is active. A detection is not, and each one is a long job."""
    body = {"provider": "github", "from_version": "2022-11-28", "to_version": "2026-03-10"}
    for _ in range(50):
        api.post("/api/releases/detect", json=body)
    queued = [entry for entry in db.audit_entries() if entry[1] == "detect"]
    waiting = db._all("SELECT id FROM detection WHERE status = 'queued'")
    assert len(waiting) == 1, f"{len(queued)} accepted"


def test_ser_8_security_headers_are_on_unexpected_errors_too(api: TestClient, settings: Settings) -> None:
    folder = settings.root / "evals" / "results"
    folder.mkdir(parents=True)
    (folder / "latest.json").write_text("{}")
    response = api.get("/api/evals")
    assert response.status_code == 500
    for name in ("content-security-policy", "x-content-type-options", "cross-origin-resource-policy"):
        assert name in response.headers
    assert response.headers.get("cache-control") == "no-store"


def test_ser_9_our_own_token_is_removed_from_errors_whatever_it_looks_like(
    api: TestClient, pipeline: Pipeline, repo: c.Repo, release: c.Release, github: HookedGitHub
) -> None:
    """Section 10 promises that tokens are opaque in redaction, because GitHub changes their format."""
    github.token = FUTURE_TOKEN
    github.replies["create_blob"] = httpx2.Response(422, json={"message": f"refused for {FUTURE_TOKEN}"})
    decide(api, release.changes[0])
    detail = run(api, pipeline, repo, release)
    assert detail["error"]["code"] == "delivery_failed"
    assert FUTURE_TOKEN not in json.dumps(detail)


# --- Attacks that held ---


@pytest.fixture
def wire(db: Database, settings: Settings, pipeline: Pipeline) -> Iterator[Callable[[bytes], bytes]]:
    """The real server on a free loopback port, spoken to with raw bytes."""
    import uvicorn

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    app = create_app(db, replace(settings, port=port), IdleWorker(pipeline), ())
    config = uvicorn.Config(
        app, host="127.0.0.1", port=port, ws="none", proxy_headers=False, access_log=False, log_level="error"
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    assert server.started

    def send(data: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", port), 5) as link:
            link.settimeout(1.5)
            link.sendall(data.replace(b"HOST", b"127.0.0.1:%d" % port))
            answer = b""
            try:
                while part := link.recv(65536):
                    answer += part
            except (TimeoutError, ConnectionError):
                pass
            return answer

    yield send
    server.should_exit = True
    thread.join(10)


ENGAGE = b'{"engaged":true}'
WRITE = b"POST /api/kill-switch HTTP/1.1\r\nHost: HOST\r\nContent-Type: application/json\r\n"
LENGTH = b"Content-Length: 16\r\n"


@pytest.mark.parametrize(
    "request_bytes",
    [
        WRITE + LENGTH + b"\r\n" + ENGAGE,
        WRITE + LENGTH + b"X-SMA-Client:  \r\n\r\n" + ENGAGE,
        WRITE + LENGTH + b"X_SMA_Client: 1\r\n\r\n" + ENGAGE,
        WRITE + LENGTH + b"X-SMA-Client : 1\r\n\r\n" + ENGAGE,
        WRITE + b"X: a\r\n X-SMA-Client: 1\r\n" + LENGTH + b"\r\n" + ENGAGE,
        WRITE + b"Host: evil.example\r\nX-SMA-Client: 1\r\n" + LENGTH + b"\r\n" + ENGAGE,
        WRITE + b"X-SMA-Client: 1\r\nOrigin: HOST\r\nOrigin: null\r\n" + LENGTH + b"\r\n" + ENGAGE,
        WRITE
        + b"X-SMA-Client: 1\r\nX-HTTP-Method-Override: POST\r\nOrigin: http://localhost:1\r\n"
        + LENGTH
        + b"\r\n"
        + ENGAGE,
        WRITE.replace(b"Host: HOST\r\n", b"X-Forwarded-Host: HOST\r\nHost: evil.example\r\n")
        + b"X-SMA-Client: 1\r\n"
        + LENGTH
        + b"\r\n"
        + ENGAGE,
        WRITE.replace(b"POST /api", b"POST http://evil.example/api")
        + b"X-SMA-Client: 1\r\n"
        + LENGTH
        + b"\r\n"
        + ENGAGE,
        # A second request inside the refused body of a form post, which needs no preflight.
        b"POST /api/runs HTTP/1.1\r\nHost: HOST\r\nContent-Type: text/plain\r\nContent-Length: 1000\r\n\r\n"
        + WRITE
        + b"X-SMA-Client: 1\r\n"
        + LENGTH
        + b"\r\n"
        + ENGAGE,
        b"GET /api/status HTTP/1.1\r\nHost: HOST\r\nContent-Length: 1000\r\n\r\n"
        + WRITE
        + b"X-SMA-Client: 1\r\n"
        + LENGTH
        + b"\r\n"
        + ENGAGE,
    ],
)
def test_held_raw_requests_cannot_get_past_the_header_checks(
    wire: Callable[[bytes], bytes], db: Database, request_bytes: bytes
) -> None:
    wire(request_bytes)
    assert not db.kill_switch().engaged


def test_held_the_same_raw_request_works_when_it_is_ours(
    wire: Callable[[bytes], bytes], db: Database
) -> None:
    """Shows that the test above fails for the right reason."""
    wire(WRITE + b"X-SMA-Client: 1\r\n" + LENGTH + b"\r\n" + ENGAGE)
    assert db.kill_switch().engaged


@pytest.mark.parametrize(
    "body",
    [
        b"[" * 60_000,
        b'{"a":' * 12_000,
        b'{"engaged":' + b"9" * 6_000 + b"}",
        b'{"engaged":NaN}',
        b'{"engaged":"\xff"}',
        b'{"engaged":true,"allow_publish":true}',
        b'{"provider":"acmepay","from_version":"\\ud800","to_version":"b"}',
        b"\x00",
        b"",
    ],
)
def test_held_malformed_bodies_are_refused_and_change_nothing(
    api: TestClient, db: Database, repo: c.Repo, release: c.Release, body: bytes
) -> None:
    before = (db.repo(repo.id), db.audit_entries())
    writes = [
        ("POST", "/api/releases/detect"),
        ("POST", f"/api/changes/{release.changes[0].id}/decision"),
        ("PATCH", f"/api/repos/{repo.id}"),
        ("POST", "/api/runs"),
        ("POST", "/api/kill-switch"),
    ]
    for method, path in writes:
        for kind in ("application/json", "text/plain", "application/x-www-form-urlencoded"):
            response = api.request(method, path, content=body, headers={"Content-Type": kind})
            assert response.status_code in (400, 422), (path, kind, response.status_code)
    assert (db.repo(repo.id), db.audit_entries()) == before


@pytest.mark.parametrize(
    "field", ["allow_publish", "root", "full_name", "numeric_id", "base_branch", "source"]
)
def test_held_the_api_cannot_widen_or_move_a_repository(
    api: TestClient, db: Database, repo: c.Repo, tmp_path: Path, field: str
) -> None:
    value: object = {"allow_publish": True, "numeric_id": 1}.get(field, str(tmp_path))
    for body in ({field: value}, {field: value, "allow_model": True}):
        assert api.patch(f"/api/repos/{repo.id}", json=body).status_code == 422
    new = {"id": "repo_new", "name": "new", "numeric_id": -5, "source": "local", "root": str(tmp_path)}
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        for path in ("/api/repos", "/api/repos/repo_new"):
            assert api.request(method, path, json=new).status_code in (404, 405, 422)
    assert db.repos() == [repo]


def test_held_inferred_rename_without_the_tick_survives_no_combination(
    api: TestClient, db: Database, pipeline: Pipeline, repo: c.Repo, github: HookedGitHub
) -> None:
    release = make_release(inferred=True)
    db.save_release(release)
    change = release.changes[0]
    path = f"/api/changes/{change.id}/decision"
    good = {"decision": "approve", "fingerprint": change.fingerprint}
    assert api.post(path, json=good).status_code == 422
    # A tick on a rejection must not count for a later approval.
    assert api.post(path, json=good | {"decision": "reject", "confirm_replacement": True}).status_code == 200
    assert api.post(path, json=good).status_code == 422
    # A row written by another program without the tick is refused by the planner's own rule.
    row = c.Approval(
        change_id=change.id, fingerprint=change.fingerprint, decision="approve", decided_at=now()
    )
    db.decide(change.id, row, "test")
    assert run(api, pipeline, repo, release)["run"]["outcome"] == "report_only"
    # The approval of the stated version of the same change does not carry over either.
    stated = make_release()
    assert stated.changes[0].id == change.id and stated.changes[0].fingerprint != change.fingerprint
    assert api.post(path, json=good | {"fingerprint": stated.changes[0].fingerprint}).status_code == 409
    assert github.requests == []


@pytest.mark.parametrize("route", WRITES[:-1])
def test_held_kill_switch_flicked_on_and_off_stops_the_next_write(
    api: TestClient,
    pipeline: Pipeline,
    repo: c.Repo,
    release: c.Release,
    github: HookedGitHub,
    route: str,
) -> None:
    def flick() -> None:
        for engaged in (True, False):
            assert api.post("/api/kill-switch", json={"engaged": engaged}).status_code == 200

    decide(api, release.changes[0])
    github.after[route] = flick
    assert run(api, pipeline, repo, release)["run"]["status"] == "cancelled"
    assert [name for name in github.log if name in WRITES][-1] == route
    assert github.pulls == [] and github.active_tokens == 0


@pytest.mark.parametrize(
    "route",
    ["mint_token", "get_repo", "list_pulls", "get_branch", "create_blob", "create_ref", "create_pull"],
)
def test_held_a_redirect_is_never_followed_and_no_token_leaves(
    api: TestClient, pipeline: Pipeline, repo: c.Repo, release: c.Release, github: HookedGitHub, route: str
) -> None:
    github.replies[route] = httpx2.Response(307, headers={"location": "https://evil.example/take"})
    decide(api, release.changes[0])
    assert run(api, pipeline, repo, release)["error"]["code"] == "delivery_failed"
    assert {request.url.host for request in github.requests} == {"api.github.com"}
    assert github.pulls == [] and github.active_tokens == 0


def test_held_a_base_branch_that_keeps_moving_gives_no_push(
    api: TestClient, pipeline: Pipeline, repo: c.Repo, release: c.Release, github: HookedGitHub, world: World
) -> None:
    decide(api, release.changes[0])
    world.hooks["verify"] = lambda: github.commit_files("main", {"new.py": os.urandom(4)})
    detail = run(api, pipeline, repo, release)
    assert detail["error"]["code"] == "base_branch_moved"
    assert world.calls.count("snapshot") == 2 and our_branches(github) == []


def test_held_a_name_that_moved_to_another_repository_gets_nothing(
    api: TestClient, pipeline: Pipeline, repo: c.Repo, release: c.Release, github: HookedGitHub, world: World
) -> None:
    decide(api, release.changes[0])
    world.hooks["compose"] = lambda: setattr(github, "repo_id", 999)
    assert run(api, pipeline, repo, release)["error"]["code"] == "delivery_failed"
    assert not set(github.log) & set(WRITES) and github.active_tokens == 0


@pytest.mark.parametrize("route", ["get_repo", "create_blob", "create_ref", "create_pull"])
def test_held_token_and_key_reach_no_error_database_artifact_or_log(
    api: TestClient,
    db: Database,
    pipeline: Pipeline,
    settings: Settings,
    repo: c.Repo,
    release: c.Release,
    github: HookedGitHub,
    capfd: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    route: str,
) -> None:
    """GitHub repeats our credentials in its answer. The JWT and the token have known shapes."""
    caplog.set_level(logging.DEBUG)
    jwt: list[str] = []

    def echo() -> None:
        jwt.append(github.requests[-1].headers["authorization"].removeprefix("Bearer "))
        text = f"bad {TOKEN} and Bearer {jwt[0]}"
        github.replies[route] = httpx2.Response(422, json={"message": text, "errors": [{"message": text}]})

    github.after["mint_token"] = echo
    decide(api, release.changes[0])
    detail = run(api, pipeline, repo, release)
    assert detail["error"]["code"] == "delivery_failed" and "redacted" in detail["error"]["message"]
    key_line = settings.github_private_key_file.read_text().splitlines()[1]
    needles = [TOKEN, TOKEN.rsplit(".", 1)[1], jwt[0], jwt[0].rsplit(".", 1)[1], key_line]
    shown = json.dumps([detail, api.get("/api/status").json(), api.get("/api/repos").json()])
    db._all("PRAGMA wal_checkpoint(TRUNCATE)")
    stored = b"".join(path.read_bytes() for path in _files(settings.data_dir))
    printed = "".join(capfd.readouterr()) + caplog.text
    for needle in needles:
        assert needle not in shown and needle.encode() not in stored and needle not in printed


def _files(folder: Path) -> list[Path]:
    return [path for path in folder.rglob("*") if path.is_file()]
