"""Rules about path names. Pure text checks: nothing here touches the disk.

A path that is harmless on Linux can name another file on Windows (`a.py:stream`, `GIT~1`, `nul.py`), so
every rule applies on every system.
"""

import re
import unicodedata

from sma.contracts import SkipCode

MAX_PATH = 1024
MAX_FOLDERS = 64

_SHORT_NAME = re.compile(r"~[0-9]")
_DEVICE = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|clock\$|(?:com|lpt)[0-9\u00b9\u00b2\u00b3])", re.I)
_WINDOWS_ILLEGAL = set('<>"|?*')

VCS_DIRS = frozenset({".git", ".hg", ".svn", ".jj", ".bzr"})
VENDORED_DIRS = frozenset(
    {
        "node_modules",
        "bower_components",
        "jspm_packages",
        "vendor",
        "site-packages",
        "venv",
        ".venv",
        ".tox",
        ".nox",
        ".yarn",
        ".pnpm-store",
        ".eggs",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".next",
        ".nuxt",
    }
)

_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".kdbx", ".ppk", ".asc", ".gpg")
_SECRET_NAMES = frozenset(
    {
        ".npmrc",
        ".pypirc",
        ".netrc",
        "_netrc",
        ".git-credentials",
        ".dockercfg",
        ".dockerconfigjson",
        ".htpasswd",
        ".pgpass",
        ".s3cfg",
        ".boto",
        "credentials",
        "credentials.json",
        "secrets.json",
        "secrets.yml",
        "secrets.yaml",
        "terraform.tfstate",
    }
)
_SECRET_PREFIXES = ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "service-account", "service_account")

PYTHON_SUFFIXES = (".py", ".pyi")
SCRIPT_SUFFIXES = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")

_TEST_DIRS = frozenset(
    {"test", "tests", "testing", "__tests__", "__mocks__", "spec", "specs", "e2e", "cypress", "playwright"}
)
_TEST_FILE = re.compile(
    r"(?:test_.*|.*_test|tests?|conftest)\.pyi?|(?:.*[._-])?(?:test|spec)\.[cm]?[jt]sx?|test-.*\.[cm]?[jt]sx?",
    re.I,
)
_BUILD_DIRS = frozenset({"ci", "buildscripts", "build_scripts"})
_BUILD_FILE = re.compile(
    r"(?:setup|noxfile|toxfile|fabfile|tasks|dodo|sitecustomize|usercustomize|versioneer|hatch_build)\.py"
    r"|(?:gulpfile|gruntfile|jakefile|webpack|rollup|karma|jest|vitest|babel|metro)(?:\..*)?\.[cm]?[jt]sx?"
    r"|.*\.(?:config|setup|conf)\.[cm]?[jt]sx?",
    re.I,
)
_LOCKFILES = frozenset(
    {
        "package-lock.json",
        "npm-shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "uv.lock",
        "pipfile.lock",
        "bun.lock",
        "bun.lockb",
    }
)
_MANIFESTS = frozenset(
    {"package.json", "pyproject.toml", "setup.cfg", "pipfile", "tsconfig.json", "jsconfig.json", "deno.json"}
)


def fold(path: str) -> str:
    """Two paths with the same fold are one file on Windows or macOS."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", path).casefold())


def path_problem(path: str) -> str | None:
    """Why this path may not be used, or None if it names the same single file on every system."""
    if not path or len(path) > MAX_PATH:
        return "the path is empty or too long"
    if path.count("/") > MAX_FOLDERS:
        return "the path goes through too many folders"
    if any(unicodedata.category(char) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") for char in path):
        return "the path holds a control or invisible character"
    if "\\" in path or ":" in path:
        return "the path holds a backslash or a colon"
    if _WINDOWS_ILLEGAL & set(path):
        return "the path holds a character that Windows does not allow"
    for part in path.split("/"):
        if part in ("", ".", ".."):
            return "the path is absolute, climbs or is not normalized"
        if part != part.rstrip(". ") or part != part.lstrip(" "):
            return "a path part starts with a space or ends with a dot or a space"
        if _SHORT_NAME.search(part):
            return "the path looks like a Windows short name"
        if _DEVICE.fullmatch(part.split(".")[0].rstrip(" ")):
            return "the path names a Windows device"
    return None


def omission(path: str) -> tuple[SkipCode, str] | None:
    """Files that are left out of a snapshot on purpose, judged by name alone."""
    parts = [fold(part) for part in path.split("/")]
    if VCS_DIRS & set(parts):
        return "vcs_dir", "Version control data is never read"
    if VENDORED_DIRS & set(parts):
        return "vendored", "Installed or generated files are not the repository's own code"
    name = parts[-1]
    if is_secret_name(name) or any(part.startswith(".env") for part in parts):
        return "secret_file", "The name suggests that the file holds credentials"
    return None


def is_secret_name(name: str) -> bool:
    """`name` is folded. Source files such as `service_account.py` are code, so the prefixes skip them."""
    if name in _SECRET_NAMES or name.endswith(_SECRET_SUFFIXES):
        return True
    return name.startswith(_SECRET_PREFIXES) and not name.endswith(PYTHON_SUFFIXES + SCRIPT_SUFFIXES)


def edit_refusal(path: str) -> str | None:
    """Why no edit may ever touch this file, or None. Used by the gate and again just before a push."""
    problem = path_problem(path)
    if problem is not None:
        return problem
    *folders, name = [fold(part) for part in path.split("/")]
    if any(part.startswith(".") for part in (*folders, name)):
        return "dotfiles, CI and agent settings are never edited"
    if omission(path) is not None:
        return "the file is left out of every snapshot"
    if name in _LOCKFILES or name in _MANIFESTS:
        return "manifests and lockfiles are never edited"
    if not name.endswith(PYTHON_SUFFIXES + SCRIPT_SUFFIXES):
        return "only Python, TypeScript and JavaScript source files are edited"
    if _TEST_DIRS & set(folders) or _TEST_FILE.fullmatch(name):
        return "tests are never edited"
    if _BUILD_DIRS & set(folders) or _BUILD_FILE.fullmatch(name):
        return "CI and build configuration is never edited"
    return None
