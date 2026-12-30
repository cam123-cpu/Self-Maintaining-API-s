"""The HTTP API of docs/ARCHITECTURE.md section 8, plus the built frontend."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from starlette.exceptions import HTTPException

from sma import __version__
from sma.api import views
from sma.api.evals import latest_report
from sma.api.security import LocalOnly
from sma.api.status import Tools, status_response
from sma.config import Settings
from sma.contracts import (
    Approval,
    ChangeView,
    DecisionRequest,
    Detection,
    DetectRequest,
    ErrorBody,
    ErrorResponse,
    EvalResponse,
    KillSwitchRequest,
    KillSwitchState,
    PullRequestView,
    ReleaseDetail,
    ReleaseListResponse,
    RepoListResponse,
    RepoPatch,
    RepoView,
    RunCreateRequest,
    RunDetail,
    RunListResponse,
    RunSummary,
    StatusResponse,
)
from sma.db import Database, NotFound, QueueFull, RunActive, StaleFingerprint, now
from sma.errors import ReleaseOutdated
from sma.pipeline import Worker

ACTOR = "dashboard"
# Windows can map .js to text/plain in its registry, which `nosniff` would then refuse to run.
MEDIA_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8",
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _error(status: int, code: str, message: str) -> JSONResponse:
    body = ErrorResponse(error=ErrorBody(code=code, message=message))
    return JSONResponse(body.model_dump(mode="json"), status_code=status)


def create_app(db: Database, settings: Settings, worker: Worker, tools: Tools) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        worker.start()
        yield
        worker.stop()

    # No generated docs: they load scripts from another site.
    app = FastAPI(
        title="sma", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.add_middleware(LocalOnly, settings=settings)
    _add_error_handlers(app)
    _add_routes(app, db, settings, worker, tools)
    _add_frontend(app, settings.frontend_dist)
    return app


def _add_error_handlers(app: FastAPI) -> None:
    """For errors we expect. `LocalOnly` answers the others, so that its headers are on them too."""

    @app.exception_handler(ApiError)
    async def api_error(_: Request, error: ApiError) -> JSONResponse:
        return _error(error.status, error.code, error.message)

    @app.exception_handler(NotFound)
    async def not_found(_: Request, error: NotFound) -> JSONResponse:
        return _error(404, "not_found", "There is nothing with this ID")

    @app.exception_handler(ReleaseOutdated)
    async def outdated(_: Request, error: ReleaseOutdated) -> JSONResponse:
        return _error(409, error.code, str(error))

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, error: RequestValidationError) -> JSONResponse:
        # Name the field, not the value: the value came from outside.
        first = error.errors()[0]
        place = ".".join(str(part) for part in first["loc"][1:] if isinstance(part, str | int))[:100]
        return _error(422, "invalid_request", f"{place or 'body'}: {first['msg']}"[:500])

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, error: HTTPException) -> JSONResponse:
        code = "not_found" if error.status_code == 404 else "invalid_request"
        return _error(error.status_code, code, str(error.detail) or "The request was refused")


def _add_routes(app: FastAPI, db: Database, settings: Settings, worker: Worker, tools: Tools) -> None:
    def require_running() -> None:
        if db.kill_switch().engaged:
            raise ApiError(409, "kill_switch_engaged", "The kill switch is on. Turn it off first")

    @app.get("/api/status")
    def status() -> StatusResponse:
        return status_response(db, settings, tools)

    @app.get("/api/releases")
    def releases() -> ReleaseListResponse:
        usable, outdated = db.saved_releases()
        items = [views.release_summary(db, release, created) for release, created in usable]
        return ReleaseListResponse(
            releases=tuple(items),
            detections=tuple(db.detections()),
            outdated=tuple(outdated),
        )

    @app.get("/api/releases/{release_id}")
    def release(release_id: str) -> ReleaseDetail:
        return views.release_detail(db, release_id)

    @app.post("/api/releases/detect", status_code=202)
    def detect(body: DetectRequest) -> Detection:
        require_running()
        try:
            detection = db.create_detection(body.provider, body.from_version, body.to_version)
        except QueueFull:
            raise ApiError(409, "queue_full", "Too many comparisons are waiting. Try again later") from None
        db.audit(ACTOR, "detect", detection.id, body.provider)
        worker.wake()
        return detection

    @app.post("/api/changes/{change_id}/decision")
    def decide(change_id: str, body: DecisionRequest) -> ChangeView:
        release = db.change_release(change_id)
        change = next(item for item in release.changes if item.id == change_id)
        if body.decision == "approve" and body.fingerprint == change.fingerprint:
            if change.basis == "prose" or change.replacement is None:
                raise ApiError(
                    422, "invalid_request", "This change has no replacement that could be approved"
                )
            if change.replacement.basis == "inferred" and not body.confirm_replacement:
                raise ApiError(422, "invalid_request", "Confirm the inferred replacement to approve it")
        approval = Approval(
            change_id=change_id,
            fingerprint=body.fingerprint,
            decision=body.decision,
            replacement_confirmed=body.confirm_replacement and body.decision == "approve",
            decided_at=now(),
        )
        try:
            db.decide(change_id, approval, ACTOR)
        except StaleFingerprint:
            raise ApiError(
                409, "stale_fingerprint", "The change was edited since you opened it. Read it again"
            ) from None
        return views.change_view(change, approval)

    @app.get("/api/repos")
    def repos() -> RepoListResponse:
        return RepoListResponse(repos=tuple(views.repo_view(db, repo.id) for repo in db.repos()))

    @app.patch("/api/repos/{repo_id}")
    def patch_repo(repo_id: str, body: RepoPatch) -> RepoView:
        with db.transaction():
            updates = body.model_dump(exclude_none=True)
            db.save_repo(db.repo(repo_id).model_copy(update=updates), ACTOR)
        return views.repo_view(db, repo_id)

    @app.post("/api/runs", status_code=202)
    def create_run(body: RunCreateRequest) -> RunSummary:
        require_running()
        try:
            record = db.create_run(body.repo_id, body.release_id, ACTOR)
        except RunActive:
            raise ApiError(
                409, "run_active", "This repository already has an active run for this release"
            ) from None
        worker.wake()
        return record.summary

    @app.get("/api/runs")
    def runs() -> RunListResponse:
        return RunListResponse(runs=tuple(record.summary for record in db.runs()))

    @app.get("/api/runs/{run_id}")
    def run(run_id: str) -> RunDetail:
        return views.run_detail(db, run_id)

    @app.post("/api/runs/{run_id}/cancel")
    def cancel(run_id: str) -> RunSummary:
        summary = db.request_cancel(run_id, ACTOR).summary
        worker.wake()
        return summary

    @app.get("/api/runs/{run_id}/pull-request")
    def pull_request(run_id: str) -> PullRequestView:
        return views.pull_request_view(db, db.run(run_id))

    @app.get("/api/evals")
    def evals() -> EvalResponse:
        return EvalResponse(latest=latest_report(settings.root))

    @app.post("/api/kill-switch")
    def kill_switch(body: KillSwitchRequest) -> KillSwitchState:
        state = db.set_kill_switch(body.engaged, ACTOR)
        worker.wake()
        return state

    @app.api_route("/api", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def unknown(path: str = "") -> Response:
        raise ApiError(404, "not_found", "There is no such API route")


def _add_frontend(app: FastAPI, dist: Path) -> None:
    @app.get("/{path:path}")
    def page(path: str) -> Response:
        index = dist / "index.html"
        if not index.is_file():
            return PlainTextResponse(
                "The dashboard is not built. Run `npm run build` in frontend/, or use the API under /api.\n",
                status_code=404 if path else 200,
            )
        wanted = _built_files(dist).get(path)
        if wanted is not None:
            return FileResponse(wanted, media_type=MEDIA_TYPES.get(wanted.suffix, "application/octet-stream"))
        if "." in path.rsplit("/", 1)[-1]:
            raise ApiError(404, "not_found", "There is no such file")
        return FileResponse(index, media_type=MEDIA_TYPES[".html"])  # a route of the single-page app


def _built_files(dist: Path) -> dict[str, Path]:
    """What may be served, by its address. The requested path is only looked up here and never opened: on
    Windows, opening `//host/share` signs in to that host with the user's account."""
    found = {}
    for folder, _, names in os.walk(dist):  # does not follow links to folders
        for name in names:
            file = Path(folder, name)
            if not file.is_symlink():
                found[file.relative_to(dist).as_posix()] = file
    return found
