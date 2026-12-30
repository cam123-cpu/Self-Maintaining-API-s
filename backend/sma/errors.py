"""Exceptions that may cross a module boundary. Anything else is a bug.

Any exception that reaches the pipeline ends the run as `tool_error`.

`code` is stable and safe to show. `str(error)` must never contain secrets or raw customer code.
Expected "cannot fix this site" results are `contracts.Abstention` values, not exceptions.
"""

from typing import ClassVar


class SmaError(Exception):
    code: ClassVar[str] = "internal_error"


class ArtifactMissing(SmaError):
    """The store has no content for this hash, or the content no longer matches it."""

    code = "artifact_missing"


class ReleaseOutdated(SmaError):
    """A saved release from before artifacts had to prove their identity. Detect it again."""

    code = "release_outdated"


# detect
class DetectError(SmaError):
    """The release cannot be built. A partial diff is never returned."""

    code = "detect_failed"


class UnknownProvider(DetectError):
    code = "unknown_provider"


class InvalidSpec(DetectError):
    code = "invalid_spec"


class ArtifactIdentityError(DetectError):
    """A file does not prove that it is the requested package in the requested version."""

    code = "artifact_identity"


class InputLimitExceeded(DetectError):
    """A byte, depth, alias or time limit was hit."""

    code = "input_limit_exceeded"


class ReferenceRefused(DetectError):
    """The spec holds a remote or `file:` reference."""

    code = "reference_refused"


class FetchError(DetectError):
    code = "fetch_failed"


# safety
class SnapshotError(SmaError):
    """The repository cannot be read safely, for example an unsafe archive."""

    code = "snapshot_failed"


class EditError(SmaError):
    """Edits cannot be applied: unknown path, wrong file hash, span outside the file, or overlap."""

    code = "edit_rejected"


# scan and the Node worker
class ScanError(SmaError):
    code = "scan_failed"


class WorkerError(ScanError):
    """The Node worker is missing, crashed, timed out or sent an invalid reply."""

    code = "worker_failed"


# verify
class RunnerError(SmaError):
    """The harness itself failed. Failing tests are a normal result, not an exception."""

    code = "runner_failed"


class RunnerRefused(RunnerError):
    """This runner may not execute this snapshot (R5)."""

    code = "runner_refused"


# llm
class BudgetExceeded(SmaError):
    """The worst-case cost does not fit in what is left. `llm.propose` turns this into an Abstention."""

    code = "budget_exceeded"


# publish
class ComposeError(SmaError):
    """The bundle does not allow a pull request, or the text cannot be rendered safely."""

    code = "compose_refused"


class SecretFound(ComposeError):
    """A credential pattern was found in outgoing text. The message names the rule, never the value."""

    code = "secret_found"


class DeliveryError(SmaError):
    code = "delivery_failed"


class PublishDisabled(DeliveryError):
    """One of the four switches for GitHub mode is off."""

    code = "publish_disabled"


class RouteRefused(DeliveryError):
    """The GitHub client was asked for a route or ref that is not on its closed list (R1)."""

    code = "route_refused"


class BaseBranchMoved(DeliveryError):
    """Rerun from the snapshot."""

    code = "base_branch_moved"


class RateLimited(DeliveryError):
    code = "rate_limited"

    def __init__(self, message: str, retry_after_s: int) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s


# control
class RunCancelled(SmaError):
    code = "run_cancelled"


class KillSwitchEngaged(RunCancelled):
    code = "kill_switch_engaged"
