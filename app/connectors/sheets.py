from .base import OUTAGES, Connector, ConnectorResult, stable_id


class SheetsConnector(Connector):
    name = "sheets"

    def execute(self, action: str, payload: dict) -> ConnectorResult:
        if self.name in OUTAGES:
            return ConnectorResult(False, payload, "Sheets API quota exceeded (429)", retryable=True)
        data = dict(payload)
        data["sheet_action"] = action
        data["sheet_row"] = int(stable_id("row", str(payload.get("email", "")), 3).split("_")[1]) + 2
        return ConnectorResult(True, data, f"Row {data['sheet_row']} appended to Leads")
