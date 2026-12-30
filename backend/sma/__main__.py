"""Command line: python -m sma doctor | demo | serve | repo | detect | run | eval

Registering a repository, allowing publishing and running fixture tests are possible only here, so a web page
can never add a path or widen permissions.
"""

import argparse
import importlib.util
import os
import re
import subprocess
import sys
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from sma import __version__
from sma.api.status import find_tools, model_status, publish_status
from sma.api.views import change_title
from sma.config import ConfigError, Settings, load_settings, set_settings
from sma.contracts import Approval, Delivery, Release, Repo, RunSummary, decide_outcome
from sma.db import Database, DiskStore, NotFound, ProcessLock, RunActive, now
from sma.errors import RunCancelled, SmaError
from sma.interfaces import set_artifact_store
from sma.pipeline import Pipeline, Worker, load_state, safe_patch

ACTOR = "cli"
PACKAGES = ("detect", "safety", "scan", "fix", "llm", "verify", "publish")


class CommandError(Exception):
    """Shown as one line, with exit code 1."""


@dataclass(frozen=True)
class App:
    settings: Settings
    db: Database
    pipeline: Pipeline


@dataclass(frozen=True)
class Demo:
    provider: str
    from_version: str
    to_version: str
    repos: tuple[str, ...]  # folders in fixtures/repos
    files: tuple[str, str] | None = None  # in fixtures/specs, when the catalog's own files need the network


DEMOS = {
    "acmepay": Demo("acmepay", "2026-01-15", "2026-10-01", ("snack-shop-py", "snack-shop-ts")),
    "github": Demo(
        "github",
        "2022-11-28",
        "2026-03-10",
        ("triage-bot-py",),
        ("github/2022-11-28.excerpt.json", "github/2026-03-10.excerpt.json"),
    ),
}


def say(text: str = "") -> None:
    """Print text that may come from outside, without the control characters a terminal would obey."""
    print("".join(char for char in text if char in "\n\t" or unicodedata.category(char) not in ("Cc", "Cf")))


@contextmanager
def open_app(settings: Settings, *, jobs: bool) -> Iterator[App]:
    """`jobs`: this command runs detections or runs, so no other process may do so at the same time."""
    set_settings(settings)
    set_artifact_store(DiskStore(settings.data_dir / "artifacts"))
    lock = ProcessLock(settings.data_dir / "jobs.lock")
    try:
        if jobs and not lock.acquire():
            raise CommandError("Another sma process is running jobs. Use its dashboard, or stop it first")
        db = Database(settings.data_dir / "sma.db")
        try:
            yield App(settings, db, Pipeline(db, settings))
        finally:
            db.close()
    finally:
        lock.release()
        set_artifact_store(None)
        set_settings(None)


# --- doctor ---


def doctor(settings: Settings) -> int:
    """Exit code 1 only when something the offline demo needs is missing."""
    problems = 0

    def line(ok: bool | None, name: str, detail: str) -> None:
        nonlocal problems
        problems += ok is False
        mark = {True: "ok", False: "MISSING", None: "off"}[ok]
        say(f"{mark:8} {name:16} {detail}")

    say(f"sma {__version__}")
    for tool in find_tools(settings.root):
        wanted = tool.name != "oasdiff"
        ready = tool.available and tool.detail is None
        state = True if ready else False if wanted else None
        line(state, tool.name, " ".join(filter(None, (tool.version, tool.detail))))
    missing = [name for name in PACKAGES if not _has_package(name)]
    line(not missing, "packages", f"missing: {', '.join(missing)}" if missing else "all present")
    try:
        with open_app(settings, jobs=False) as app:
            switch = app.db.kill_switch().engaged
        line(True, "storage", str(settings.data_dir))
        line(None if switch else True, "kill switch", "ON: nothing will run" if switch else "not engaged")
    except (OSError, RuntimeError) as error:
        line(False, "storage", str(error))
    built = (settings.frontend_dist / "index.html").is_file()
    line(built or None, "dashboard", "built" if built else "not built: run `npm run build` in frontend/")
    model = model_status(settings)
    line(model.available or None, "model", f"{model.model_id}. {model.detail}")
    publish = publish_status(settings)
    line(publish.mode == "github" or None, "GitHub", publish.detail)
    tests = settings.test_execution == "fixtures"
    line(tests or None, "test execution", "our own fixtures only" if tests else "tests are not run")
    return 1 if problems else 0


def _has_package(name: str) -> bool:
    spec = importlib.util.find_spec(f"sma.{name}")
    return spec is not None and spec.origin is not None  # an empty folder has no origin


# --- detect ---


def detect(
    app: App,
    provider: str,
    from_version: str,
    to_version: str,
    sources: tuple[Path, Path] | None = None,
    changelog: Path | None = None,
) -> Release:
    detection = app.db.create_detection(provider, from_version, to_version, "running")
    app.db.audit(ACTOR, "detect", detection.id, provider)
    app.pipeline.detect(detection.id, sources, changelog)
    done = app.db.detection(detection.id)
    if done.release_id is None:
        raise CommandError(f"Detection failed: {done.error.message if done.error else 'unknown'}")
    return app.db.release(done.release_id)[0]


_PROOFS = {
    "wheel_metadata": "as its METADATA says",
    "npm_package_json": "as its package.json says",
    "openapi_info": "as the file itself says",
    "catalog_hash": "the exact file in our catalog",
}


def show_release(release: Release) -> None:
    say(f"{release.id}  {release.package} {release.from_version} -> {release.to_version}")
    for age, identity in (("old", release.from_identity), ("new", release.to_identity)):
        proof = _PROOFS[identity.method]
        say(f"  {age} file: {identity.name} {identity.version}, {proof}, SHA-256 {identity.sha256[:16]}")
    for change in release.changes:
        how = "codemod" if change.transform else "stated" if change.replacement else "report"
        say(f"  {change.contract_effect:12} {how:8} {change_title(change)}")
    for note in release.crosscheck_notes:
        say(f"  note: {note}")


# --- repo ---


def add_repo(app: App, args: argparse.Namespace) -> Repo:
    slug = re.sub(r"[^a-z0-9_-]+", "-", args.name.lower()).strip("-_")[:60]
    if not slug:
        raise CommandError("The name needs at least one letter or digit")
    repo_id = f"repo_{slug}"
    try:
        old = app.db.repo(repo_id)
    except NotFound:
        old = None
    if old is not None and not args.update:
        raise CommandError(f"{repo_id} already exists. Add --update to change it")
    if (args.path is None) == (args.github is None):
        raise CommandError("Give either --path or --github")
    fields: dict[str, object] = {
        "id": repo_id,
        "name": args.name,
        "base_branch": args.branch,
        "allow_model": args.allow_model,
        "allow_unverified_draft": args.allow_unverified_draft,
        "allow_publish": args.allow_publish,
    }
    if args.path is not None:
        root = Path(args.path).resolve()
        if not root.is_dir():
            raise CommandError("--path is not a folder")
        fixtures = (app.settings.root / "fixtures" / "repos").resolve()
        local_id = old.numeric_id if old is not None and old.numeric_id < 0 else app.db.next_local_id()
        source = "fixture" if root.parent == fixtures else "local"
        fields |= {"source": source, "root": str(root), "numeric_id": local_id}
    else:
        if args.github_id is None:
            raise CommandError("--github needs --github-id, the repository's number on GitHub")
        fields |= {"source": "github", "full_name": args.github, "numeric_id": args.github_id}
    try:
        repo = Repo.model_validate(fields)
    except ValueError as error:
        raise CommandError(f"These settings do not fit together: {_first_problem(error)}") from None
    app.db.save_repo(repo, ACTOR)
    return repo


def _first_problem(error: ValueError) -> str:
    errors = getattr(error, "errors", None)
    return str(errors(include_input=False)[0]["msg"]) if callable(errors) else str(error)


def show_repo(repo: Repo) -> None:
    flags = {
        "model": repo.allow_model,
        "untested drafts": repo.allow_unverified_draft,
        "publish": repo.allow_publish,
    }
    allowed = ", ".join(name for name, on in flags.items() if on) or "nothing extra"
    say(f"{repo.id}  {repo.source}  {repo.full_name or repo.root}  allows: {allowed}")


# --- run ---


def run(app: App, repo_id: str, release_id: str) -> RunSummary:
    try:
        run_id = app.db.create_run(repo_id, release_id, ACTOR, "running").summary.id
    except NotFound as error:
        raise CommandError(f"There is no {error}") from None
    except RunActive:
        raise CommandError(
            "This repository has an unfinished run for this release. `python -m sma serve` will resume it"
        ) from None
    app.pipeline.execute(run_id)
    show_run(app, run_id)
    return app.db.run(run_id).summary


def show_run(app: App, run_id: str) -> None:
    record = app.db.run(run_id)
    summary = record.summary
    result = summary.outcome or summary.status
    say(f"{summary.repo_name}: {result.replace('_', ' ')}  ({summary.id})")
    if record.error is not None:
        say(f"  error {record.error.code}: {record.error.message}")
    state = load_state(app.db, record)
    if state.scan is not None and not state.scan.complete:
        say(f"  scan incomplete: {len(state.scan.skipped)} source files or folders could not be read")
    bundle = state.bundle()
    if bundle is None:
        return
    sites = {site.id: site for site in bundle.scan.sites}
    changes = {change.id: change for change in bundle.release.changes}
    authors = {edit.site_id: edit.author for edit in bundle.edits}
    word = "refused" if decide_outcome(bundle) == "rejected" else "fixed"
    for site in bundle.scan.sites:
        if site.id in authors:
            wrote = "codemod" if authors[site.id] == "codemod" else "AI-written"
            say(f"  {word} ({wrote})  {site.path}:{site.line}  {change_title(changes[site.change_id])}")
    for item in bundle.abstentions:
        site = sites[item.site_id]
        say(f"  left alone       {site.path}:{site.line}  {item.code}: {item.detail}")
    if bundle.verification is not None:
        checks = bundle.verification.checks
        counts = {name: sum(check.status == name for check in checks) for name in ("passed", "not_run")}
        others = [f"{check.name} {check.status}" for check in checks if check.status not in counts]
        totals = f"{counts['passed']} checks passed, {counts['not_run']} not run"
        say(f"  label {bundle.verification.label}: {totals}")
        if others:
            say(f"  also: {', '.join(others)}")
    sent = app.db.delivery_of_run(run_id)
    if state.delivered is not None:
        show_delivery(state.delivered.delivery)
    elif sent is not None:  # the run was stopped while it was sending
        show_delivery(sent.delivery)
    folder = app.settings.data_dir / "runs" / run_id
    if folder.is_dir():
        say(f"  files: {folder}")
    elif decide_outcome(bundle) == "patch_only" and safe_patch(bundle) is not None:
        say("  the patch is in the dashboard")


def show_delivery(delivery: Delivery) -> None:
    if delivery.mode == "dry_run":
        say("  dry run: nothing was sent to GitHub")
    else:
        say(f"  GitHub: {delivery.state} {delivery.url or ''} {delivery.detail or ''}".rstrip())


# --- demo ---


def demo(app: App, chosen: Demo) -> int:
    """Our own example repositories, offline. The only place where changes are approved without a person."""
    if app.db.kill_switch().engaged:
        raise CommandError("The kill switch is on. Turn it off in the dashboard first")
    say("1. Compare the two versions of the API")
    specs = app.settings.root / "fixtures" / "specs"
    sources = (specs / chosen.files[0], specs / chosen.files[1]) if chosen.files else None
    release = detect(app, chosen.provider, chosen.from_version, chosen.to_version, sources)
    show_release(release)

    approved = 0
    for change in release.changes:
        approval = Approval(
            change_id=change.id, fingerprint=change.fingerprint, decision="approve", decided_at=now()
        )
        if approval.permits(change):
            app.db.decide(change.id, approval, "demo")
            approved += 1
    say(
        f"\n2. The demo approves {approved} changes for you. In real use a person reads and approves each one"
    )

    say("\n3. Fix the repositories")
    failed = False
    for name in chosen.repos:
        root = app.settings.root / "fixtures" / "repos" / name
        if not root.is_dir():
            raise CommandError(f"The demo repository {name} is missing")
        repo_id = f"repo_{name}"
        try:
            numeric_id = app.db.repo(repo_id).numeric_id
        except NotFound:
            numeric_id = app.db.next_local_id()
        repo = Repo(
            id=repo_id,
            numeric_id=numeric_id,
            name=name,
            source="fixture",
            root=str(root),
            allow_unverified_draft=True,
        )
        app.db.save_repo(repo, "demo")
        failed = run(app, repo.id, release.id).status != "finished" or failed
    if app.settings.test_execution == "off":
        say("\nThe repositories' tests were not run. Add --run-fixture-tests to run them")
    say("See the result with: python -m sma serve")
    return 1 if failed else 0


# --- serve and eval ---


def serve(app: App) -> int:
    import uvicorn

    from sma.api import create_app

    settings = app.settings
    server = create_app(app.db, settings, Worker(app.pipeline), find_tools(settings.root))
    say(f"Dashboard: http://{settings.host}:{settings.port}  (Ctrl+C stops it)")
    uvicorn.run(
        server,
        host=settings.host,
        port=settings.port,
        ws="none",
        proxy_headers=False,
        server_header=False,
        access_log=False,
        log_level="warning",
    )
    return 0


def run_evals(settings: Settings, extra: Sequence[str]) -> int:
    if not (settings.root / "evals" / "__main__.py").is_file():
        raise CommandError("The benchmark harness is not in evals/")
    path = os.pathsep.join([str(settings.root), str(Path(__file__).resolve().parents[1])])
    env = os.environ | {"PYTHONPATH": path, "SMA_TEST_EXECUTION": settings.test_execution}
    return subprocess.run([sys.executable, "-m", "evals", *extra], cwd=settings.root, env=env).returncode


# --- arguments ---


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="python -m sma", description="Fix code that an API change breaks.")
    top.add_argument("--version", action="version", version=f"sma {__version__}")
    commands = top.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="show what is installed, on and off")

    demo_args = commands.add_parser("demo", help="offline demo on our own example repositories")
    demo_args.add_argument("name", nargs="?", choices=sorted(DEMOS), default="acmepay")
    demo_args.add_argument(
        "--run-fixture-tests", action="store_true", help="also run our fixtures' own tests"
    )

    serve_args = commands.add_parser("serve", help="start the dashboard on this machine only")
    serve_args.add_argument("--port", type=int)
    serve_args.add_argument("--run-fixture-tests", action="store_true")

    repo_commands = commands.add_parser("repo", help="register repositories").add_subparsers(
        dest="repo_command", required=True
    )
    repo_commands.add_parser("list")
    add = repo_commands.add_parser("add")
    add.add_argument("name")
    add.add_argument("--path", help="a local folder; it is read and never changed")
    add.add_argument("--github", metavar="OWNER/NAME")
    add.add_argument("--github-id", type=int, help="the repository's numeric ID on GitHub")
    add.add_argument("--branch", default="main")
    add.add_argument("--allow-model", action="store_true", help="code snippets may be sent to Anthropic")
    add.add_argument("--allow-unverified-draft", action="store_true", help="draft PRs when tests did not run")
    add.add_argument("--allow-publish", action="store_true", help="GitHub mode may open a PR here")
    add.add_argument("--update", action="store_true", help="replace the settings of an existing entry")

    detect_args = commands.add_parser("detect", help="find what changed between two versions")
    detect_args.add_argument("provider")
    detect_args.add_argument("from_version")
    detect_args.add_argument("to_version")
    detect_args.add_argument("--old", type=Path, help="a local spec, wheel or npm tarball")
    detect_args.add_argument("--new", type=Path)
    detect_args.add_argument("--changelog", type=Path, help="saved page to read with the model, alerts only")

    run_args = commands.add_parser("run", help="scan, fix and check one repository")
    run_args.add_argument("repo_id", nargs="?")
    run_args.add_argument("release_id", nargs="?")
    run_args.add_argument("--run-fixture-tests", action="store_true")
    run_args.add_argument("--sync", action="store_true", help="only look up the state of open pull requests")

    eval_args = commands.add_parser(
        "eval", help="run the benchmark; further arguments go to evals/", add_help=False
    )
    eval_args.add_argument("--run-fixture-tests", action="store_true")
    return top


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # An old Windows console cannot show every character; that must not end a run.
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")
    args, extra = parser().parse_known_args(argv)
    if extra and args.command != "eval":
        parser().error(f"unknown arguments: {' '.join(extra)}")
    try:
        settings = load_settings()
        if args.command == "demo":
            settings = replace(settings, offline=True, publish="dry_run")
        return _dispatch(
            args, extra, settings.with_tests() if getattr(args, "run_fixture_tests", False) else settings
        )
    except (CommandError, ConfigError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except SmaError as error:
        print(f"error: {error.code}: {error}", file=sys.stderr)
        return 1


def _dispatch(args: argparse.Namespace, extra: list[str], settings: Settings) -> int:
    if args.command == "doctor":
        return doctor(settings)
    if args.command == "eval":
        return run_evals(settings, extra)
    if args.command == "serve" and args.port is not None:
        if not 1 <= args.port <= 65535:
            raise CommandError("--port must be from 1 to 65535")
        settings = replace(settings, port=args.port)
    with open_app(settings, jobs=args.command != "repo") as app:
        if args.command == "demo":
            return demo(app, DEMOS[args.name])
        if args.command == "serve":
            return serve(app)
        if args.command == "repo":
            for repo in app.db.repos() if args.repo_command == "list" else [add_repo(app, args)]:
                show_repo(repo)
            return 0
        if args.command == "detect":
            if (args.old is None) != (args.new is None):
                raise CommandError("Give both --old and --new, or neither")
            sources = (args.old, args.new) if args.old is not None else None
            show_release(
                detect(app, args.provider, args.from_version, args.to_version, sources, args.changelog)
            )
            return 0
        return _run_command(app, args)


def _run_command(app: App, args: argparse.Namespace) -> int:
    if args.sync:
        try:
            for delivery in app.pipeline.sync_deliveries():
                show_delivery(delivery)
        except RunCancelled as error:
            raise CommandError(str(error)) from None
        return 0
    if args.repo_id is None or args.release_id is None:
        raise CommandError("Give a repository ID and a release ID; see `repo list` and `detect`")
    return 0 if run(app, args.repo_id, args.release_id).status == "finished" else 1


if __name__ == "__main__":
    raise SystemExit(main())
