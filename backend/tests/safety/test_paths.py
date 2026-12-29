import pytest

from sma.safety.paths import edit_refusal, omission, path_problem

TRICKS = [
    "",
    "../x.py",
    "a/../../x.py",
    "/etc/passwd",
    "a//b.py",
    "./a.py",
    "C:/x.py",
    "C:x.py",
    "//server/share/x.py",
    "a\\b.py",
    "a.py:stream",
    "a.py::$DATA",
    "NUL",
    "nul.py",
    "src/CON.txt",
    "aux .py",
    "com1.py",
    "LPT\u00b2.py",
    "conin$",
    "GIT~1/config",
    "PROGRA~1.py",
    "a.py.",
    "a.py ",
    ".git./config",
    " a.py",
    "a\x00.py",
    "a\n.py",
    ".g\u200cit/config",
    "a\u202eyp.py",
    "what?.py",
    "a*.py",
    "x\udcff.py",
    "a/" * 600 + "b.py",
]


@pytest.mark.parametrize("path", TRICKS)
def test_tricky_paths_are_refused(path: str) -> None:
    assert path_problem(path)
    assert edit_refusal(path)


@pytest.mark.parametrize(
    "path", ["app/pay.py", "src/[id].tsx", "caf\u00e9/a.py", "console.py", "a b.py", "x~y.py"]
)
def test_ordinary_paths_are_accepted(path: str) -> None:
    assert path_problem(path) is None
    assert edit_refusal(path) is None


@pytest.mark.parametrize(
    ("path", "code"),
    [
        (".git/config", "vcs_dir"),
        (".GIT/config", "vcs_dir"),
        ("a/.git", "vcs_dir"),
        ("web/node_modules/x/i.js", "vendored"),
        ("Node_Modules/x.js", "vendored"),
        (".env", "secret_file"),
        (".ENV.local", "secret_file"),
        (".env.example", "secret_file"),
        ("deploy/server.PEM", "secret_file"),
        ("id_rsa", "secret_file"),
        (".aws/credentials", "secret_file"),
        ("service-account-prod.json", "secret_file"),
    ],
)
def test_omissions(path: str, code: str) -> None:
    found = omission(path)
    assert found is not None and found[0] == code


@pytest.mark.parametrize(
    "path", ["app/secrets.py", "app/credentials.py", "service_account.py", "environment.py"]
)
def test_source_files_about_secrets_are_still_read(path: str) -> None:
    assert omission(path) is None


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/ci.yml",
        ".github/scripts/run.py",
        ".husky/x.js",
        ".claude/hooks/a.py",
        "CLAUDE.md",
        "package.json",
        "package-lock.json",
        "pyproject.toml",
        "requirements.txt",
        "Dockerfile",
        "tests/test_pay.py",
        "Tests/helpers.py",
        "app/test_pay.py",
        "app/pay_test.py",
        "conftest.py",
        "src/pay.test.ts",
        "src/pay.spec.tsx",
        "src/__tests__/pay.ts",
        "setup.py",
        "noxfile.py",
        "sitecustomize.py",
        "vite.config.ts",
        "jest.setup.js",
        "gulpfile.js",
        "ci/build.py",
        "node_modules/a/index.js",
        "lib/tool.sh",
    ],
)
def test_files_that_are_never_edited(path: str) -> None:
    assert edit_refusal(path)


@pytest.mark.parametrize(
    "path", ["app/attest.py", "app/contest.ts", "src/config.ts", "app/latest.py", "src/tester.js"]
)
def test_names_that_only_look_like_tests_or_config(path: str) -> None:
    assert edit_refusal(path) is None
