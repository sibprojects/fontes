from urllib.parse import quote


class HealthCheckFailed(RuntimeError):
    """A failed dependency check; `kind` is the short label /health may show (never the message)."""

    def __init__(self, message: str, kind: str) -> None:
        super().__init__(message)
        self.kind = kind


def scrub(message: str, secret: str | None) -> str:
    """Remove a secret (e.g. a password from a connection URL) from an error message.

    Also removes its percent-encoded forms, since URLs carry the encoded password.
    """
    if secret:
        for form in sorted({secret, quote(secret, safe=""), quote(secret)}, key=len, reverse=True):
            if form:
                message = message.replace(form, "***")
    return message
