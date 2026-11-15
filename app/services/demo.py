import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Workflow

WORKFLOW_NAME = "AI Lead Intake & CRM Sync"

DEMO_WORKFLOW = {
    "steps": [
        {"key": "normalize", "connector": "transform", "action": "normalize_lead"},
        {"key": "qualify", "connector": "ai", "action": "qualify"},
        {"key": "crm_upsert", "connector": "crm", "action": "upsert_contact"},
        {"key": "sheet_log", "connector": "sheets", "action": "append"},
        {"key": "welcome_email", "connector": "email", "action": "lead_welcome"},
        {"key": "admin_alert", "connector": "chatbot", "action": "qualified_lead_alert"},
    ]
}

DEMO_SAMPLES = [
    {"name": "Maya Thompson", "email": "maya@northstar-ops.com", "company": "Northstar Ops",
     "message": "Urgent CRM and API automation with webhooks.", "budget": 7500, "source": "website"},
    {"name": "Leo Martin", "email": "leo@brightlane.co", "company": "BrightLane",
     "message": "Need a webhook workflow and spreadsheet sync.", "budget": 2800, "source": "linkedin"},
    {"name": "Sara Kim", "email": "sara@localstudio.io", "company": "Local Studio",
     "message": "Looking for a small email automation.", "budget": 650, "source": "referral"},
    {"name": "Arman Bekov", "email": "arman@steppe-freight.kz", "company": "Steppe Freight",
     "message": "Our CRM integration keeps breaking, need help this week.", "budget": 4200, "source": "website"},
]


def ensure_demo_workflow(db: Session) -> Workflow:
    workflow = db.scalar(select(Workflow).where(Workflow.name == WORKFLOW_NAME))
    if workflow:
        return workflow
    workflow = Workflow(name=WORKFLOW_NAME, trigger_type="webhook", enabled=True, definition_json=json.dumps(DEMO_WORKFLOW))
    db.add(workflow)
    db.commit()
    db.refresh(workflow)
    return workflow
