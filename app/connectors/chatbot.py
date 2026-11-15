from .base import OUTAGES, Connector, ConnectorResult


class ChatbotConnector(Connector):
    name = "chatbot"

    def execute(self, action: str, payload: dict) -> ConnectorResult:
        if self.name in OUTAGES:
            return ConnectorResult(False, payload, "Chat API rate limited (429)", retryable=True)
        data = dict(payload)
        data["chatbot_action"] = action
        data["notification_status"] = "sent"
        priority = payload.get("ai_priority", "normal")
        return ConnectorResult(True, data, f"Team pinged about a {priority} priority lead")
