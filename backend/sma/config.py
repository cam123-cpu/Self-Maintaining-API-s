"""Settings from environment variables. Only llm, publish, pipeline, api and __main__ may read this module.

A bad value is an error at startup, never a silent default. Secrets are kept out of `repr`.
"""

import ipaddress
import os
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal, get_args

ROOT = Path(__file__).resolve().parents[2]

Effort = Literal["low", "medium", "high", "xhigh", "max"]


class ConfigError(ValueError):
    """An environment variable has a value we do not accept. The message never holds the value of a secret."""


@dataclass(frozen=True)
class Settings:
    root: Path = ROOT
    data_dir: Path = ROOT / ".sma"
    host: str = "127.0.0.1"
    port: int = 8000
    offline: bool = False
    test_execution: Literal["off", "fixtures"] = "off"
    publish: Literal["dry_run", "github"] = "dry_run"

    anthropic_api_key: str | None = field(default=None, repr=False)
    model_id: str = "claude-opus-5-6"
    model_effort: Effort = "medium"
    run_budget_micro_usd: int = 1_000_000

    github_app_id: str | None = None
    github_installation_id: str | None = None
    github_private_key_file: Path | None = field(default=None, repr=False)
    github_allowlist: frozenset[str] = frozenset()  # "owner/name", lower case

    @property
    def has_model(self) -> bool:
        return self.anthropic_api_key is not None

    @property
    def has_github_credentials(self) -> bool:
        return None not in (self.github_app_id, self.github_installation_id, self.github_private_key_file)

    @property
    def spec_cache(self) -> Path:
        """Provider files fetched from the catalog's addresses."""
        return self.data_dir / "specs"

    @property
    def frontend_dist(self) -> Path:
        return self.root / "frontend" / "dist"

    def with_tests(self) -> "Settings":
        """Used by `--run-fixture-tests`: allows the tests of our own fixtures for this process."""
        return replace(self, test_execution="fixtures")


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    source = os.environ if env is None else env

    def text(name: str) -> str | None:
        return source.get(name, "").strip() or None

    root = Path(text("SMA_ROOT") or ROOT).resolve()
    key_file = text("SMA_GITHUB_PRIVATE_KEY_FILE")
    return Settings(
        root=root,
        data_dir=Path(text("SMA_DATA_DIR") or root / ".sma").resolve(),
        host=_host(text("SMA_HOST") or "127.0.0.1"),
        port=_number("SMA_PORT", text("SMA_PORT") or "8000", 1, 65535),
        offline=_flag("SMA_OFFLINE", text("SMA_OFFLINE")),
        test_execution=_choice(
            "SMA_TEST_EXECUTION", text("SMA_TEST_EXECUTION") or "off", ("off", "fixtures")
        ),
        publish=_choice("SMA_PUBLISH", text("SMA_PUBLISH") or "dry_run", ("dry_run", "github")),
        anthropic_api_key=text("ANTHROPIC_API_KEY"),
        model_effort=_choice("SMA_MODEL_EFFORT", text("SMA_MODEL_EFFORT") or "medium", get_args(Effort)),
        model_id=text("SMA_MODEL_ID") or "claude-opus-5-6",
        run_budget_micro_usd=_number(
            "SMA_RUN_BUDGET_MICRO_USD", text("SMA_RUN_BUDGET_MICRO_USD") or "1000000", 0, 1_000_000
        ),
        github_app_id=text("SMA_GITHUB_APP_ID"),
        github_installation_id=text("SMA_GITHUB_INSTALLATION_ID"),
        github_private_key_file=Path(key_file) if key_file else None,
        github_allowlist=frozenset(
            name.strip().lower() for name in (text("SMA_GITHUB_ALLOWLIST") or "").split(",") if name.strip()
        ),
    )


_active: Settings | None = None


def set_settings(settings: Settings | None) -> None:
    """Called once at startup, and by tests."""
    global _active
    _active = settings


def get_settings() -> Settings:
    """The settings of this process. Look them up on each use."""
    return _active if _active is not None else load_settings()


def _choice(name: str, value: str, allowed: tuple[str, ...]) -> Any:
    if value not in allowed:
        raise ConfigError(f"{name} must be one of: {', '.join(allowed)}")
    return value


def _flag(name: str, value: str | None) -> bool:
    if value in (None, "0", "false"):
        return False
    if value in ("1", "true"):
        return True
    raise ConfigError(f"{name} must be 1 or 0")


def _number(name: str, value: str, low: int, high: int) -> int:
    if not value.isdecimal() or not low <= int(value) <= high:
        raise ConfigError(f"{name} must be a whole number from {low} to {high}")
    return int(value)


def _host(value: str) -> str:
    if not is_loopback(value):
        raise ConfigError("SMA_HOST must be a loopback address: this server has no login")
    return value
