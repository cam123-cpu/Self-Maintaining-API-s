"""GitHub App signing. Only `publish` may do this, and each token covers one repository and one purpose."""

import hashlib
import hmac
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import jwt

from sma.contracts import Repo
from sma.errors import DeliveryError, PublishDisabled
from sma.publish.github import GitHub

READ: Final = {"contents": "read"}
WRITE: Final = {"contents": "write", "pull_requests": "write"}

_BAD_KEY = "the GitHub App private key could not be read or used"


@dataclass(frozen=True)
class App:
    app_id: str
    installation_id: str
    key_file: Path = field(repr=False)

    def sign(self) -> str:
        """A signed statement of who we are, valid for nine minutes."""
        now = int(time.time())
        claims = {"iss": self.app_id, "iat": now - 60, "exp": now + 540}
        try:
            return jwt.encode(claims, self.key_file.read_bytes(), algorithm="RS256")
        except (OSError, ValueError, TypeError, jwt.PyJWTError):
            # The cause may quote the key, so it is not chained.
            raise PublishDisabled(_BAD_KEY) from None

    def seal(self, text: str) -> str:
        """Proof that we wrote `text`. Only a holder of the app's key can make it, and it tells nothing about
        the key."""
        try:
            key = b"".join(self.key_file.read_bytes().split())  # the same after a change of line ends
        except OSError:
            raise PublishDisabled(_BAD_KEY) from None
        own_key = hmac.digest(key, b"sma commit seal 1", hashlib.sha256)
        return hmac.new(own_key, text.encode(), hashlib.sha256).hexdigest()


@contextmanager
def token_for(github: GitHub, app: App, repo: Repo, permissions: dict[str, str]) -> Iterator[str]:
    """A token for exactly this repository, revoked when the work is done or has failed."""
    reply = github.call(
        "mint_token",
        app.sign(),
        {"installation": app.installation_id},
        {"repository_ids": [repo.numeric_id], "permissions": permissions},
    )
    token = reply.get("token") if isinstance(reply, dict) else None
    if not isinstance(token, str) or not token:
        raise DeliveryError("GitHub gave no installation token")
    try:
        granted = {name: level for name, level in reply.get("permissions", {}).items() if name != "metadata"}
        if granted != permissions:
            raise DeliveryError("GitHub gave a token with other permissions than we asked for")
        yield token
    finally:
        try:
            github.call("revoke_token", token)
        except DeliveryError:
            pass  # it expires within the hour; failing here would hide the real result
