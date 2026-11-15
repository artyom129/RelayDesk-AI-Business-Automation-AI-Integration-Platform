import re

from .base import OUTAGES, Connector, ConnectorResult

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")


class EmailConnector(Connector):
    name = "email"

    def execute(self, action: str, payload: dict) -> ConnectorResult:
        target = str(payload.get("email") or "").strip()
        if not EMAIL.match(target):
            return ConnectorResult(False, payload, f"No valid recipient: {target or 'empty'}")
        if self.name in OUTAGES:
            return ConnectorResult(False, payload, "Mail provider timed out", retryable=True)
        data = dict(payload)
        data["email_status"] = "queued"
        data["email_template"] = action
        return ConnectorResult(True, data, f"'{action}' queued for {target}")
