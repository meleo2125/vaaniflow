"""Read a credential from the environment. A secret stored with a trailing newline still matches."""

import os


def env_token(name: str) -> str | None:
    """The variable without surrounding whitespace, or None when it is unset or blank."""
    value = (os.getenv(name) or "").strip()
    return value or None
