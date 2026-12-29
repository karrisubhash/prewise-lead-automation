"""Settings, read from the environment each time so tests can override them."""
import logging
import os
import secrets

log = logging.getLogger("leads")
_generated_token = secrets.token_urlsafe(16)


def get(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def admin_token() -> str:
    """Never open by default: without ADMIN_TOKEN a random one is used and logged."""
    return get("ADMIN_TOKEN") or _generated_token


def followup_delays() -> list[int]:
    """Minutes before each follow-up. The first one is sent immediately."""
    return [int(x) for x in get("FOLLOWUP_DELAYS_MIN", "0,2880,7200").split(",")]
