from collections.abc import Iterator
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from sma import contracts as c
from sma.api import create_app
from sma.api.app import MEDIA_TYPES
from sma.pipeline import Pipeline, Worker
from tests.core.conftest import FAKE_KEY, approve
from tests.core.fakes import make_edit, make_release

BASE = "http://127.0.0.1:8000"
CLIENT = {"X-SMA-Client": "test"}
TOOLS = (c.ToolStatus(name="node", available=True, version="26.0.0"),)


class IdleWorker(Worker):
    """Runs nothing by itself; the tests call the pipeline when they want a job done."""

    def __init__(self, pipeline: Pipeline) -> None:
        super().__init__(pipeline)
        self.woken = 0

    def start(self) -> None: ...

    def wake(self) -> None:
        self.woken += 1


@pytest.fixture
def worker(pipeline) -> IdleWorker:
    return IdleWorker(pipeline)


@pytest.fixture
def api(db, settings, worker) -> Iterator[TestClient]:
    app = create_app(db, settings, worker, TOOLS)
    with TestClient(app, base_url=BASE, headers=CLIENT, raise_server_exceptions=False) as client:
        yield client


def error_code(response) -> str:
    return c.ErrorResponse.model_validate(response.json()).error.code


# --- who may call ---


@pytest.mark.parametrize(
    "host", ["evil.example", "127.0.0.1:9", "127.0.0.1", "localhost.evil.example:8000", ""]
)
@pytest.mark.parametrize("path", ["/", "/api/status"])
def test_wrong_host_is_refused(api, host, path) -> None:
    response = api.get(path, headers={"Host": host})
    assert (response.status_code, error_code(response)) == (403, "forbidden_host")


@pytest.mark.parametrize("host", ["localhost:8000", "[::1]:8000", "127.0.0.1:8000"])
def test_local_hosts_are_accepted(api, host) -> None:
    assert api.get("/api/status", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize(
    "origin", ["https://evil.example", "null", "http://localhost:5173", "https://127.0.0.1:8000"]
)
def test_wrong_origin_is_refused_for_reads_and_writes(api, db, origin) -> None:
    for response in (
        api.get("/api/status", headers={"Origin": origin}),
        api.post("/api/kill-switch", headers={"Origin": origin}, json={"engaged": True}),
    ):
        assert (response.status_code, error_code(response)) == (403, "forbidden_origin")
        assert "access-control-allow-origin" not in response.headers
    assert not db.kill_switch().engaged


def test_cross_site_fetch_is_refused(api) -> None:
    response = api.get("/api/status", headers={"Sec-Fetch-Site": "cross-site"})
    assert error_code(response) == "forbidden_origin"


def test_every_write_needs_the_client_header(db, settings, worker) -> None:
    app = create_app(db, settings, worker, TOOLS)
    writes = 0
    with TestClient(app, base_url=BASE) as client:
        for route in app.routes:
            for method in getattr(route, "methods", None) or ():
                if method in ("GET", "HEAD"):
                    continue
                writes += 1
                response = client.request(method, route.path, json={})
                assert (response.status_code, error_code(response)) == (403, "missing_client_header")
    assert writes >= 6


def test_preflight_gets_no_permission(api) -> None:
    response = api.options(
        "/api/kill-switch",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert response.status_code == 403
    assert not [name for name in response.headers if name.startswith("access-control")]


@pytest.mark.parametrize("path", ["/", "/api/status", "/api/nothing", "/runs/x"])
def test_security_headers_are_on_every_answer(api, path) -> None:
    for headers in ({}, {"Host": "evil.example"}):
        response = api.get(path, headers=headers)
        policy = response.headers["content-security-policy"]
        assert "default-src 'none'" in policy and "frame-ancestors 'none'" in policy
        assert "unsafe" not in policy and "http" not in policy
        assert response.headers["x-content-type-options"] == "nosniff"


def test_large_body_is_refused(api) -> None:
    response = api.post("/api/runs", content=b"[" * 100_000, headers={"Content-Type": "application/json"})
    assert response.status_code == 413


def test_generated_docs_are_off(api) -> None:
    for path in ("/docs", "/redoc", "/openapi.json", "/api/openapi.json"):
        assert "swagger" not in api.get(path).text.lower()
        assert '"paths"' not in api.get(path).text


# --- routes ---


def test_status(api, db) -> None:
    status = c.StatusResponse.model_validate(api.get("/api/status").json())
    assert not status.model.available and status.publish.mode == "dry_run" and status.test_execution == "off"


def test_status_never_shows_the_key(db, settings, worker) -> None:
    app = create_app(db, replace(settings, anthropic_api_key=FAKE_KEY), worker, TOOLS)
    with TestClient(app, base_url=BASE) as client:
        response = client.get("/api/status")
    assert response.json()["model"]["available"] is True
    assert FAKE_KEY not in response.text


def test_github_mode_without_its_switches_is_shown_as_dry_run(db, settings, worker) -> None:
    app = create_app(db, replace(settings, publish="github"), worker, TOOLS)
    with TestClient(app, base_url=BASE) as client:
        publish = client.get("/api/status").json()["publish"]
    assert publish["mode"] == "dry_run" and "credentials" in publish["detail"]


def test_empty_lists(api) -> None:
    assert api.get("/api/releases").json() == {"releases": [], "detections": [], "outdated": []}
    assert api.get("/api/repos").json() == {"repos": []}
    assert api.get("/api/runs").json() == {"runs": []}
    assert api.get("/api/evals").json() == {"latest": None}


@pytest.mark.parametrize(
    "path", ["/api/releases/x", "/api/runs/x", "/api/runs/x/pull-request", "/api/nothing", "/api"]
)
def test_unknown_things_are_404(api, path) -> None:
    response = api.get(path)
    assert (response.status_code, error_code(response)) == (404, "not_found")


def test_releases_and_approval(api, db, release) -> None:
    summary = api.get("/api/releases").json()["releases"][0]
    assert (summary["changes_total"], summary["fixable"], summary["awaiting_decision"]) == (2, 1, 2)
    change = release.changes[0]
    reply = api.post(
        f"/api/changes/{change.id}/decision",
        json={"decision": "approve", "fingerprint": change.fingerprint},
    )
    assert reply.status_code == 200
    view = c.ChangeView.model_validate(reply.json())
    assert view.approval.permits(change) and view.fixability == "codemod"
    detail = c.ReleaseDetail.model_validate(api.get(f"/api/releases/{release.id}").json())
    assert detail.summary.awaiting_decision == 1
    assert detail.changes[0].approval == view.approval
    assert ("dashboard", "approve", change.id, change.fingerprint) in db.audit_entries()


def test_stale_fingerprint_is_409_and_saves_nothing(api, db, release) -> None:
    change = release.changes[0]
    for decision in ("approve", "reject"):
        reply = api.post(
            f"/api/changes/{change.id}/decision", json={"decision": decision, "fingerprint": "0" * 64}
        )
        assert (reply.status_code, error_code(reply)) == (409, "stale_fingerprint")
    assert db.approvals(release) == {}


def test_inferred_replacement_needs_its_own_confirmation(api, db) -> None:
    release = make_release(inferred=True)
    db.save_release(release)
    change = release.changes[0]
    body = {"decision": "approve", "fingerprint": change.fingerprint}
    refused = api.post(f"/api/changes/{change.id}/decision", json=body)
    assert refused.status_code == 422 and db.approvals(release) == {}
    accepted = api.post(f"/api/changes/{change.id}/decision", json=body | {"confirm_replacement": True})
    assert accepted.status_code == 200 and db.approvals(release)[change.id].permits(change)


def test_repo_patch_changes_only_the_two_settings(api, db, repo) -> None:
    reply = api.patch(f"/api/repos/{repo.id}", json={"allow_model": True})
    assert reply.json()["repo"]["allow_model"] is True
    for body in ({"allow_publish": True}, {"root": "C:/"}, {"allow_model": True, "allow_publish": True}, {}):
        reply = api.patch(f"/api/repos/{repo.id}", json=body)
        assert (reply.status_code, error_code(reply)) == (422, "invalid_request")
    assert db.repo(repo.id) == repo.model_copy(update={"allow_model": True})
    assert api.post("/api/repos", json={"root": "C:/"}).status_code == 404


def test_detect_only_queues_a_catalog_name(api, worker) -> None:
    body = {"provider": "acmepay", "from_version": "1", "to_version": "2"}
    reply = api.post("/api/releases/detect", json=body)
    assert (reply.status_code, reply.json()["status"], worker.woken) == (202, "queued", 1)
    assert api.get("/api/releases").json()["detections"][0]["id"] == reply.json()["id"]
    for bad in (
        body | {"provider": "../x"},
        body | {"url": "https://evil.example"},
        body | {"to_version": "1"},
    ):
        assert api.post("/api/releases/detect", json=bad).status_code == 422


def test_validation_error_does_not_repeat_the_value(api) -> None:
    reply = api.post("/api/runs", json={"repo_id": "<script>x</script>", "release_id": "y"})
    assert reply.status_code == 422 and "script" not in reply.text


def test_run_from_start_to_pull_request(api, db, pipeline, repo, release, worker) -> None:
    approve(db, release)
    reply = api.post("/api/runs", json={"repo_id": repo.id, "release_id": release.id})
    run_id = reply.json()["id"]
    assert (reply.status_code, reply.json()["status"], worker.woken) == (202, "queued", 1)
    again = api.post("/api/runs", json={"repo_id": repo.id, "release_id": release.id})
    assert (again.status_code, error_code(again)) == (409, "run_active")
    waiting = c.PullRequestView.model_validate(api.get(f"/api/runs/{run_id}/pull-request").json())
    assert waiting.kind == "none" and waiting.reason == "The run has not started"

    pipeline.execute(run_id)
    detail = c.RunDetail.model_validate(api.get(f"/api/runs/{run_id}").json())
    assert (detail.run.outcome, detail.run.label) == ("pull_request", "verified")
    site = detail.sites[0]
    assert (site.group, site.author) == ("fixed", "codemod")
    assert (site.code_before, site.code_after) == ("a = old_name(1)", "a = new_name(1)")
    view = c.PullRequestView.model_validate(api.get(f"/api/runs/{run_id}/pull-request").json())
    assert view.kind == "pull_request" and view.dry_run and view.patch == detail.patch
    assert api.get("/api/repos").json()["repos"][0]["last_run_id"] == run_id


def test_what_the_snapshot_left_out_is_shown(api, db, pipeline, repo, release, world) -> None:
    left_out = [
        c.SkippedFile(path=path, code=code, detail="d")
        for path, code in ((".git", "vcs_dir"), (".env", "secret_file"), ("vendor", "vendored"))
    ]
    take = world.take_snapshot
    world.take_snapshot = lambda repo, archive=None: take(repo, archive).model_copy(
        update={"skipped": tuple(left_out)}
    )
    pipeline._modules = world.modules()
    run_id = db.create_run(repo.id, release.id, "test").summary.id
    pipeline.execute(run_id)
    detail = c.RunDetail.model_validate(api.get(f"/api/runs/{run_id}").json())
    assert detail.scan_complete is True
    assert [item.path for item in detail.skipped] == [".env", "vendor"]


def test_sites_needing_a_model_are_shown_as_such(api, db, pipeline, repo, release, world) -> None:
    approve(db, release)
    world.files = {"shop.py": "model_name(1)\n"}
    run_id = db.create_run(repo.id, release.id, "test").summary.id
    pipeline.execute(run_id)
    detail = c.RunDetail.model_validate(api.get(f"/api/runs/{run_id}").json())
    assert detail.sites[0].group == "needs_model" and detail.sites[0].code_after is None
    view = c.PullRequestView.model_validate(api.get(f"/api/runs/{run_id}/pull-request").json())
    assert view.kind == "none" and view.body == "- Model use is off"


def test_failed_run_shows_its_error_at_every_route(api, db, pipeline, repo, release, world) -> None:
    def fail():
        raise RuntimeError("private text")

    world.hooks["scan"] = fail
    run_id = db.create_run(repo.id, release.id, "test").summary.id
    pipeline.execute(run_id)
    detail = c.RunDetail.model_validate(api.get(f"/api/runs/{run_id}").json())
    assert detail.error.code == "internal_error" and detail.scan_complete is None
    assert [stage.status for stage in detail.stages][:3] == ["finished", "failed", "pending"]
    assert "private text" not in api.get(f"/api/runs/{run_id}").text
    assert "failed" in api.get(f"/api/runs/{run_id}/pull-request").json()["reason"]


def test_patch_with_a_credential_is_never_shown(api, db, pipeline, repo, release, world) -> None:
    approve(db, release)
    world.codemod = lambda snapshot, site, change: [make_edit(snapshot, site, b"topsecret", "codemod")]
    pipeline._modules = world.modules()
    run_id = db.create_run(repo.id, release.id, "test").summary.id
    pipeline.execute(run_id)
    detail = api.get(f"/api/runs/{run_id}").json()
    assert detail["run"]["outcome"] == "rejected" and detail["patch"] is None
    view = api.get(f"/api/runs/{run_id}/pull-request").json()
    assert view["patch"] is None and "secrets" in view["reason"]


def test_change_titles_say_what_and_where(samples_dir) -> None:
    from sma.api.views import change_title

    def title(name: str) -> str:
        text = (samples_dir / f"change_spec.{name}.json").read_text("utf-8")
        return change_title(c.ChangeSpec.model_validate_json(text))

    assert title("rename_request_field") == (
        "Request field renamed: source in POST /payments, now payment_method"
    )
    assert title("set_version_pin") == "Server or API version changed, now 2026-10-01"


def test_cancel(api, db, repo, release) -> None:
    run_id = db.create_run(repo.id, release.id, "test").summary.id
    assert api.post(f"/api/runs/{run_id}/cancel").json()["status"] == "cancelled"
    assert api.post(f"/api/runs/{run_id}/cancel").json()["status"] == "cancelled"
    assert api.post("/api/runs/run_missing0/cancel").status_code == 404


def test_kill_switch_blocks_new_work(api, repo, release) -> None:
    assert api.post("/api/kill-switch", json={"engaged": True}).json()["engaged"] is True
    run = api.post("/api/runs", json={"repo_id": repo.id, "release_id": release.id})
    detect = api.post(
        "/api/releases/detect", json={"provider": "acmepay", "from_version": "1", "to_version": "2"}
    )
    for reply in (run, detect):
        assert (reply.status_code, error_code(reply)) == (409, "kill_switch_engaged")
    api.post("/api/kill-switch", json={"engaged": False})
    assert api.post("/api/runs", json={"repo_id": repo.id, "release_id": release.id}).status_code == 202


def test_eval_report(api, settings, samples_dir) -> None:
    import json

    folder = settings.root / "evals" / "results"
    folder.mkdir(parents=True)
    sample = json.loads((samples_dir / "eval_response.items.json").read_text("utf-8"))
    (folder / "latest.json").write_text(json.dumps(sample), "utf-8")
    assert api.get("/api/evals").json() == sample
    (folder / "latest.json").write_text("{}", "utf-8")
    reply = api.get("/api/evals")
    assert (reply.status_code, error_code(reply)) == (500, "internal_error")


# --- the built frontend ---


def test_without_a_build_the_page_says_so(api) -> None:
    assert "not built" in api.get("/").text


def test_built_frontend_is_served_and_nothing_else(api, settings) -> None:
    dist = settings.frontend_dist
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<title>app</title>")
    (dist / "assets" / "app.js").write_text("1")
    (settings.root / "frontend" / "secret.txt").write_text("private")
    assert "app" in api.get("/runs/run_1").text
    script = api.get("/assets/app.js")
    assert script.headers["content-type"] == MEDIA_TYPES[".js"]
    for path in (
        "/../secret.txt",
        "/%2e%2e/secret.txt",
        "/..%2fsecret.txt",
        "/..%5csecret.txt",
        "/assets/missing.js",
        "/C:%5cWindows%5cwin.ini",
        "/index.html::$DATA",
    ):
        response = api.get(path)
        assert "private" not in response.text and "fonts" not in response.text
        assert response.status_code == 404, path
    assert error_code(api.get("/api/missing")) == "not_found"
