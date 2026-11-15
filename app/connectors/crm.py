from .base import OUTAGES, Connector, ConnectorResult, stable_id


class CRMConnector(Connector):
    name = "crm"

    def execute(self, action: str, payload: dict) -> ConnectorResult:
        if self.name in OUTAGES:
            return ConnectorResult(False, payload, "CRM API did not respond (503)", retryable=True)
        email = str(payload.get("email", "")).strip().lower()
        if not email:
            return ConnectorResult(False, payload, "CRM rejected a contact without email")
        data = dict(payload)
        data["crm_action"] = action
        data["crm_record_id"] = stable_id("crm", email, 5)
        return ConnectorResult(True, data, f"Contact {data['crm_record_id']} upserted")
