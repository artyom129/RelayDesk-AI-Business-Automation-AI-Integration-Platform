"""A morning of lead traffic, including an email outage that was fixed and replayed."""

from app.connectors.base import OUTAGES
from app.db import SessionLocal, init_db
from app.models import AuditEvent, Contact, DeadLetter, Run, StepRun, Workflow
from app.services.demo import DEMO_SAMPLES, ensure_demo_workflow
from app.services.workflow_engine import execute_workflow, replay_dead_letter

init_db()
db = SessionLocal()
for model in (StepRun, DeadLetter, Run, Contact, AuditEvent, Workflow):
    db.query(model).delete()
db.commit()

workflow = ensure_demo_workflow(db)
no_wait = lambda seconds: None  # noqa: E731

extra = [
    {"name": "Nora Field", "email": "nora@fieldworks.io", "company": "Fieldworks", "message": "API integration for our shop", "budget": 3100, "source": "google ads"},
    {"name": "Omar Haddad", "email": "omar@cedarline.ae", "company": "Cedarline", "message": "automation for invoices", "budget": 1200, "source": "referral"},
    {"name": "Ines Duarte", "email": "ines@porto-labs.pt", "company": "Porto Labs", "message": "Need a chatbot and webhook setup", "budget": 900, "source": "website"},
]
for payload in DEMO_SAMPLES + extra:
    execute_workflow(db, workflow, payload, sleep=no_wait)

# The mail provider goes down: welcome emails fail after 3 attempts and wait in the dead-letter queue.
OUTAGES.add("email")
failed = [
    execute_workflow(db, workflow, {"name": "Kai Rivers", "email": "kai@riverbank.dev", "company": "Riverbank", "message": "urgent CRM automation", "budget": 6000, "source": "website"}, sleep=no_wait),
    execute_workflow(db, workflow, {"name": "Dana Pike", "email": "dana@pikeandco.com", "company": "Pike & Co", "message": "spreadsheet sync", "budget": 800, "source": "linkedin"}, sleep=no_wait),
]
OUTAGES.discard("email")

# The provider is back; one letter is replayed, the other is left for the dashboard demo.
letter = db.query(DeadLetter).filter(DeadLetter.run_id == failed[0].id).one()
replay_dead_letter(db, letter, workflow, sleep=no_wait)

# A sender that posts junk once.
execute_workflow(db, workflow, {"name": "No Email", "email": "", "message": "hello", "source": "api"}, trigger="manual", sleep=no_wait)

db.close()
print("RelayDesk AI demo data created.")
