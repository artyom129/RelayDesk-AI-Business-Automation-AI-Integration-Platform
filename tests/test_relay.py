import json
import subprocess
import sys

import pytest

from app.connectors.ai import AIConnector, budget_points
from app.connectors.base import OUTAGES, ConnectorResult, stable_id
from app.connectors.registry import CONNECTORS
from app.models import Contact, DeadLetter, StepRun
from app.services.contact_service import upsert_contact
from app.services.insights import relay_line, totals
from app.services.workflow_engine import execute_workflow, replay_dead_letter

LEAD = {"name": "Maya Thompson", "email": "maya@northstar.com", "company": "Northstar",
        "message": "urgent CRM automation", "budget": 7500, "source": "website"}


# ---------- connectors ----------

def test_ai_matches_whole_words_only():
    capital = AIConnector().execute("qualify", {"message": "capital markets, rapid growth", "budget": 0})
    api = AIConnector().execute("qualify", {"message": "need an API", "budget": 0})
    assert capital.data["ai_score"] == 35 and capital.data["ai_signals"] == []
    assert api.data["ai_score"] == 50 and api.data["ai_signals"] == ["api"]


@pytest.mark.parametrize("budget,points", [("abc", 0), (None, 0), (float("nan"), 0), (-500, 0), (250, 1), (10**9, 30)])
def test_budget_never_crashes_scoring(budget, points):
    assert budget_points(budget) == points


def test_crm_ids_are_stable_across_processes():
    code = "from app.connectors.base import stable_id; print(stable_id('crm', 'maya@northstar.com', 5))"
    outputs = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.strip() for _ in range(3)}
    assert outputs == {stable_id("crm", "maya@northstar.com", 5)}


def test_email_connector_rejects_bad_recipients_without_retrying():
    result = CONNECTORS["email"].execute("welcome", {"email": "not-an-email"})
    assert not result.ok and not result.retryable


# ---------- engine ----------

def test_full_line_succeeds_and_creates_a_contact(db, workflow):
    run = execute_workflow(db, workflow, LEAD)
    assert run.status == "success"
    steps = db.query(StepRun).filter_by(run_id=run.id).order_by(StepRun.position).all()
    assert [s.status for s in steps] == ["success"] * 6 and all(s.attempts == 1 for s in steps)
    assert db.query(Contact).one().score == json.loads(run.output_json)["ai_score"]


def test_bad_input_fails_once_not_three_times(db, workflow):
    run = execute_workflow(db, workflow, {**LEAD, "email": ""})
    failed = db.query(StepRun).filter_by(run_id=run.id, status="failed").one()
    assert run.status == "failed" and failed.connector == "crm" and failed.attempts == 1


def test_provider_outage_retries_three_times_then_dead_letters(db, workflow):
    OUTAGES.add("email")
    run = execute_workflow(db, workflow, LEAD)
    failed = db.query(StepRun).filter_by(run_id=run.id, status="failed").one()
    letter = db.query(DeadLetter).one()
    assert failed.connector == "email" and failed.attempts == 3
    assert letter.position == 4 and json.loads(letter.payload_json)["crm_record_id"]


def test_replay_continues_from_the_failed_step(db, workflow):
    OUTAGES.add("email")
    first = execute_workflow(db, workflow, LEAD)
    OUTAGES.discard("email")
    letter = db.query(DeadLetter).one()
    replay = replay_dead_letter(db, letter, workflow)

    assert replay.status == "success" and replay.resumed_from == first.id
    replay_steps = [s.step_key for s in db.query(StepRun).filter_by(run_id=replay.id).order_by(StepRun.position)]
    assert replay_steps == ["welcome_email", "admin_alert"]  # CRM and Sheets are not repeated
    assert letter.replayed and letter.replay_run_id == replay.id


def test_a_crashing_connector_is_caught_per_step(db, workflow, monkeypatch):
    def boom(action, payload):
        raise RuntimeError("socket closed")

    monkeypatch.setattr(CONNECTORS["sheets"], "execute", boom)
    run = execute_workflow(db, workflow, LEAD)
    failed = db.query(StepRun).filter_by(run_id=run.id, status="failed").one()
    assert run.status == "failed" and failed.connector == "sheets" and "socket closed" in failed.detail
    assert db.query(DeadLetter).one().step_key == "sheet_log"


def test_a_flaky_provider_gets_through_on_retry(db, workflow, monkeypatch):
    calls = []
    original = CONNECTORS["chatbot"].execute

    def flaky(action, payload):
        calls.append(1)
        if len(calls) == 1:
            return ConnectorResult(False, payload, "timeout", retryable=True)
        return original(action, payload)

    monkeypatch.setattr(CONNECTORS["chatbot"], "execute", flaky)
    run = execute_workflow(db, workflow, LEAD)
    step = db.query(StepRun).filter_by(run_id=run.id, connector="chatbot").one()
    assert run.status == "success" and step.attempts == 2


def test_repeat_submission_keeps_known_fields(db):
    upsert_contact(db, {"email": "a@b.co", "name": "Ann", "company": "Acme", "ai_score": 80})
    contact = upsert_contact(db, {"email": "A@B.co", "name": "", "company": "  ", "source": ""})
    assert (contact.name, contact.company, contact.score, contact.stage) == ("Ann", "Acme", 80, "qualified")


def test_relay_line_counts_per_step(db, workflow):
    execute_workflow(db, workflow, LEAD)
    OUTAGES.add("email")
    execute_workflow(db, workflow, {**LEAD, "email": "b@northstar.com"})
    line = {unit["connector"]: unit for unit in relay_line(db, workflow)}
    assert line["crm"]["passed"] == 2 and line["email"]["failed"] == 1 and line["email"]["retried"] == 1
    assert line["chatbot"]["passed"] == 1
    assert totals(db)["dead_letters"] == 1


# ---------- API ----------

def test_webhook_validates_input(client):
    assert client.post("/webhooks/lead", json={**LEAD, "email": "nope"}).status_code == 422
    assert client.post("/webhooks/lead", json={**LEAD, "budget": -1}).status_code == 422
    assert client.post("/webhooks/lead", json=LEAD).json()["status"] == "success"


def test_webhook_secret(client, monkeypatch):
    monkeypatch.setenv("RELAYDESK_WEBHOOK_SECRET", "s3cret")
    assert client.post("/webhooks/lead", json=LEAD).status_code == 401
    assert client.post("/webhooks/lead", json=LEAD, headers={"X-RelayDesk-Secret": "wrong"}).status_code == 401
    assert client.post("/webhooks/lead", json=LEAD, headers={"X-RelayDesk-Secret": "s3cret"}).status_code == 200


def test_idempotency_key_stops_double_delivery(client):
    first = client.post("/webhooks/lead", json=LEAD, headers={"Idempotency-Key": "evt_1"}).json()
    again = client.post("/webhooks/lead", json=LEAD, headers={"Idempotency-Key": "evt_1"}).json()
    assert again["run_id"] == first["run_id"] and again["duplicate_delivery"] is True
    assert len(client.get("/api/runs").json()) == 1


def test_paused_workflow_refuses_work(client):
    workflow_id = client.get("/api/workflows").json()[0]["id"]
    client.post(f"/workflows/{workflow_id}/toggle")
    assert client.post("/webhooks/lead", json=LEAD).status_code == 409
    assert client.post(f"/workflows/{workflow_id}/run", json={"payload": LEAD}).status_code == 409


def test_outage_switch_dead_letter_and_replay_over_http(client):
    client.post("/connectors/email/outage")
    failed = client.post("/webhooks/lead", json=LEAD).json()
    assert failed["status"] == "failed" and "welcome_email" in failed["error"]
    letter = client.get("/api/dead-letters").json()[0]
    client.post("/connectors/email/outage")
    replay = client.post(f"/api/dead-letters/{letter['id']}/replay").json()
    assert replay["status"] == "success" and replay["trigger"] == "replay"
    assert client.post(f"/api/dead-letters/{letter['id']}/replay").status_code == 409


def test_pages_render(client):
    run = client.post("/webhooks/lead", json=LEAD).json()
    assert client.get("/").status_code == 200
    page = client.get(f"/runs/{run['run_id']}")
    assert page.status_code == 200 and "Team alert" in page.text
    missing = client.get("/runs/999")
    assert missing.status_code == 404 and "Nothing here" in missing.text
    assert client.get("/api/runs/999").json() == {"detail": "Run not found"}


def test_health_checks_the_database(client):
    assert client.get("/health").json()["database"] == "ok"
