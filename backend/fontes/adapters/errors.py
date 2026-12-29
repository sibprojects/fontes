from urllib.parse import quote


def scrub(message: str, secret: str | None) -> str:
    """Remove a secret (e.g. a password from a connection URL) from an error message.

    Also removes its percent-encoded forms, since URLs carry the encoded password.
    """
    if secret:
        for form in (secret, quote(secret, safe=""), quote(secret)):
            if form:
                message = message.replace(form, "***")
    return message
