import hashlib
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ConnectorResult:
    ok: bool
    data: dict[str, Any] = field(default_factory=dict)
    detail: str = ""
    # Only a temporary failure (timeout, provider down, rate limit) is worth
    # retrying. Bad input fails the same way every time.
    retryable: bool = False


class Connector:
    name = "base"

    def execute(self, action: str, payload: dict) -> ConnectorResult:
        raise NotImplementedError


def stable_id(prefix: str, value: str, digits: int = 6) -> str:
    """Same input, same id, in every process.

    Python's hash() is salted per process, so the old ids changed after every
    restart and the same email got a different CRM record id each time.
    """
    number = int(hashlib.sha256(value.encode("utf-8")).hexdigest(), 16) % 10**digits
    return f"{prefix}_{number:0{digits}d}"


# Connectors listed here behave as if their provider is down. The dashboard
# toggles it to show retries, the dead-letter queue and replay.
OUTAGES: set[str] = set()
