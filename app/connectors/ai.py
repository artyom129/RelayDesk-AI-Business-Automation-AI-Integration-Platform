import math
import re

from .base import Connector, ConnectorResult

# Whole words only: "capital" is not "api", "rapid" is not "api".
KEYWORDS = {
    "urgent": 20,
    "automation": 15,
    "api": 15,
    "crm": 12,
    "integration": 12,
    "fastapi": 10,
    "webhook": 10,
    "webhooks": 10,
}
BASE = 35
BUDGET_STEP = 250  # one point per $250, up to 30
BUDGET_CAP = 30


def budget_points(raw) -> int:
    try:
        budget = float(raw or 0)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(budget) or budget <= 0:
        return 0
    return min(int(budget / BUDGET_STEP), BUDGET_CAP)


class AIConnector(Connector):
    name = "ai"

    def execute(self, action: str, payload: dict) -> ConnectorResult:
        text = " ".join(str(payload.get(key, "")) for key in ("message", "company", "source")).lower()
        words = set(re.findall(r"[a-z0-9]+", text))
        matched = [word for word in KEYWORDS if word in words]
        score = min(BASE + budget_points(payload.get("budget")) + sum(KEYWORDS[word] for word in matched), 100)
        priority = "high" if score >= 75 else "medium" if score >= 50 else "normal"
        data = dict(payload)
        data["ai_score"] = score
        data["ai_priority"] = priority
        data["ai_signals"] = matched
        data["ai_summary"] = f"{priority.title()} priority, {score}/100" + (f", mentions {', '.join(matched)}" if matched else "")
        return ConnectorResult(True, data, data["ai_summary"])
