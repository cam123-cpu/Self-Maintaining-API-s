"""Stand-in for tests, not the real package. Signatures follow the published stripe 11.6.1, read on 2026-12-28."""

from stripe._invoice import Invoice as Invoice

api_key: str | None = None
