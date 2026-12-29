import sys
from pathlib import Path

import pytest

from sma import __main__ as cli
from sma.db import ProcessLock
from sma.pipeline import Pipeline
from tests.core.fakes import World


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> World:
    """The real command line on an empty data folder, with the other packages faked."""
    for name in ("ANTHROPIC_API_KEY", "SMA_PUBLISH", "SMA_HOST", "SMA_TEST_EXECUTION"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SMA_ROOT", str(tmp_path))
    fakes = World()
    monkeypatch.setattr(Pipeline, "modules", property(lambda self: fakes.modules()))
    monkeypatch.setattr("sma.pipeline.catalog_sources", lambda *args: (tmp_path, tmp_path))
    return fakes


def shops(tmp_path: Path) -> None:
    for demo in cli.DEMOS.values():
        for name in demo.repos:
            (tmp_path / "fixtures" / "repos" / name).mkdir(parents=True, exist_ok=True)


def test_demo_end_to_end(world, tmp_path, capsys) -> None:
    shops(tmp_path)
    assert cli.main(["demo"]) == 0
    out = capsys.readouterr().out
    assert "approves 2 changes for you" in out
    assert out.count("dry run: nothing was sent to GitHub") == 2
    assert "tests were not run" in out
    assert "propose" not in world.calls
    assert cli.main(["demo"]) == 0  # and again, on the same data


def test_demo_never_uses_the_network_or_github(world, tmp_path, monkeypatch) -> None:
    shops(tmp_path)
    monkeypatch.setenv("SMA_PUBLISH", "github")
    seen = []
    monkeypatch.setattr(cli, "demo", lambda app, chosen: seen.append(app.settings) or 0)
    assert cli.main(["demo"]) == 0
    assert (seen[0].offline, seen[0].publish) == (True, "dry_run")


def test_github_demo_reads_the_saved_excerpts(world, tmp_path, monkeypatch) -> None:
    shops(tmp_path)
    seen = []
    build = world.build_release
    monkeypatch.setattr(world, "build_release", lambda *args: seen.append(args[3:]) or build(*args))
    assert cli.main(["demo", "github"]) == 0
    specs = tmp_path / "fixtures" / "specs" / "github"
    assert seen == [(specs / "2022-11-28.excerpt.json", specs / "2026-03-10.excerpt.json")]


@pytest.mark.parametrize("name", cli.DEMOS)
def test_demo_files_exist(name) -> None:
    fixtures = Path(cli.__file__).resolve().parents[2] / "fixtures"
    demo = cli.DEMOS[name]
    assert all((fixtures / "repos" / repo).is_dir() for repo in demo.repos)
    assert all((fixtures / "specs" / file).is_file() for file in demo.files or ())


def test_demo_does_not_approve_an_inferred_replacement(world, tmp_path, capsys, monkeypatch) -> None:
    from tests.core import fakes

    shops(tmp_path)
    monkeypatch.setattr(
        world, "build_release", lambda *args: fakes.make_release(provider=args[0], inferred=True)
    )
    assert cli.main(["demo"]) == 0
    assert "approves 1 changes" in capsys.readouterr().out
    assert "codemod" not in world.calls


def test_demo_reports_a_tool_error_with_its_exit_code(world, tmp_path, capsys) -> None:
    shops(tmp_path)

    def fail():
        raise OSError("disk")

    world.hooks["scan"] = fail
    assert cli.main(["demo"]) == 1
    assert "tool error" in capsys.readouterr().out


def test_a_refused_fix_is_not_called_fixed(world, tmp_path, capsys, monkeypatch) -> None:
    from tests.core import fakes

    shops(tmp_path)
    monkeypatch.setattr(
        world,
        "codemod",
        lambda snapshot, site, change: [fakes.make_edit(snapshot, site, b"evil", "codemod")],
    )
    cli.main(["demo"])
    out = capsys.readouterr().out
    assert "rejected" in out and "refused (codemod)" in out
    assert "fixed (codemod)" not in out


def test_repo_add_run_and_list(world, tmp_path, capsys) -> None:
    (tmp_path / "shop").mkdir()
    assert cli.main(["repo", "add", "My Shop", "--path", str(tmp_path / "shop"), "--allow-model"]) == 0
    assert "repo_my-shop  local" in capsys.readouterr().out
    assert cli.main(["repo", "add", "My Shop", "--path", str(tmp_path / "shop")]) == 1
    assert "--update" in capsys.readouterr().err
    assert cli.main(["detect", "acmepay", "1.0", "2.0"]) == 0
    release_id = capsys.readouterr().out.split()[0]
    assert cli.main(["run", "repo_my-shop", release_id]) == 0
    assert "report only" in capsys.readouterr().out
    assert cli.main(["run", "repo_none", release_id]) == 1
    assert cli.main(["repo", "list"]) == 0
    assert "allows: model" in capsys.readouterr().out


@pytest.mark.parametrize(
    "args",
    [
        ["x"],
        ["x", "--path", "missing-folder"],
        ["x", "--github", "a/b"],
        ["x", "--github", "a/b", "--github-id", "-4"],
        ["x", "--github", "not a name", "--github-id", "4"],
        ["x", "--path", ".", "--allow-publish"],
        ["x", "--path", ".", "--github", "a/b", "--github-id", "4"],
        ["!!!", "--path", "."],
    ],
)
def test_bad_repo_is_refused(world, args, capsys) -> None:
    assert cli.main(["repo", "add", *args]) == 1
    assert capsys.readouterr().err.startswith("error: ")


def test_folder_in_our_fixtures_is_marked_as_one(world, tmp_path, capsys) -> None:
    folder = tmp_path / "fixtures" / "repos" / "one"
    folder.mkdir(parents=True)
    cli.main(["repo", "add", "one", "--path", str(folder)])
    assert "repo_one  fixture" in capsys.readouterr().out


def test_failed_detection_is_an_error(world, capsys) -> None:
    from sma.errors import InvalidSpec

    def fail():
        raise InvalidSpec("not a spec")

    world.hooks["detect"] = fail
    assert cli.main(["detect", "acmepay", "1.0", "2.0"]) == 1
    assert "not a spec" in capsys.readouterr().err


def test_second_process_may_not_run_jobs(world, tmp_path, capsys) -> None:
    lock = ProcessLock(tmp_path / ".sma" / "jobs.lock")
    assert lock.acquire()
    try:
        assert cli.main(["detect", "acmepay", "1.0", "2.0"]) == 1
        assert "Another sma process" in capsys.readouterr().err
        assert cli.main(["repo", "list"]) == 0
    finally:
        lock.release()


def test_serve_refuses_an_outside_address(world, capsys, monkeypatch) -> None:
    monkeypatch.setenv("SMA_HOST", "0.0.0.0")
    assert cli.main(["serve"]) == 1
    assert "loopback" in capsys.readouterr().err


def test_serve_binds_to_loopback(world, monkeypatch) -> None:
    seen = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **options: seen.update(options))
    monkeypatch.setattr(cli, "find_tools", lambda root: ())
    assert cli.main(["serve", "--port", "8123"]) == 0
    assert (seen["host"], seen["port"]) == ("127.0.0.1", 8123)


def test_doctor_reports_what_is_missing(world, capsys, monkeypatch) -> None:
    monkeypatch.setattr(cli, "find_tools", lambda root: ())
    monkeypatch.setattr(cli, "_has_package", lambda name: name != "scan")
    assert cli.main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "MISSING  packages         missing: scan" in out
    assert "Nothing is sent to GitHub" in out


def test_terminal_codes_are_not_printed(capsys) -> None:
    cli.say("a\x1b[2Jb\u202ec\rd")
    assert capsys.readouterr().out == "a[2Jbcd\n"


def test_eval_without_a_harness(world, capsys) -> None:
    assert cli.main(["eval", "--split", "A"]) == 1
    assert "harness" in capsys.readouterr().err


def test_eval_passes_its_arguments_on(world, tmp_path, monkeypatch) -> None:
    (tmp_path / "evals").mkdir()
    (tmp_path / "evals" / "__main__.py").write_text("")
    seen = []

    class Done:
        returncode = 3

    monkeypatch.setattr(cli.subprocess, "run", lambda command, **_: seen.append(command) or Done())
    assert cli.main(["eval", "--split", "A"]) == 3
    assert seen == [[sys.executable, "-m", "evals", "--split", "A"]]
