import hmac
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Form, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from .connectors.base import OUTAGES
from .connectors.registry import CONNECTORS
from .db import SessionLocal, init_db
from .models import AuditEvent, Contact, DeadLetter, Run, StepRun, Workflow
from .schemas import ManualRunRequest, WebhookPayload
from .services.audit import audit
from .services.demo import DEMO_SAMPLES, ensure_demo_workflow
from .services.insights import LABELS, relay_line, totals
from .services.workflow_engine import execute_workflow, replay_dead_letter

BASE = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE / "templates"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    db = SessionLocal()
    try:
        ensure_demo_workflow(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title="RelayDesk AI",
    version="1.1.0",
    description="Runs incoming leads through AI scoring, CRM, Sheets, email and chat, with retries and a dead-letter queue.",
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=str(BASE / "app" / "static")), name="static")


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def require_secret(provided: str | None) -> None:
    """If RELAYDESK_WEBHOOK_SECRET is set, the webhook must send it in X-RelayDesk-Secret."""
    expected = os.environ.get("RELAYDESK_WEBHOOK_SECRET", "")
    if expected and not hmac.compare_digest(provided or "", expected):
        raise HTTPException(401, "Missing or wrong X-RelayDesk-Secret header")


def run_summary(run: Run) -> dict:
    return {
        "run_id": run.id,
        "status": run.status,
        "trigger": run.trigger,
        "output": json.loads(run.output_json or "{}"),
        "error": run.error,
    }


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404 and not request.url.path.startswith(("/api/", "/webhooks/", "/docs", "/openapi")):
        return templates.TemplateResponse(request, "not_found.html", {}, status_code=404)
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))


@app.get("/health")
def health(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        return JSONResponse({"status": "degraded", "database": "unavailable"}, status_code=503)
    return {"status": "ok", "database": "ok", "connectors_down": sorted(OUTAGES)}


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db)):
    workflow = ensure_demo_workflow(db)
    runs = db.scalars(select(Run).order_by(Run.id.desc()).limit(14)).all()
    traces: dict[int, dict[int, StepRun]] = {}
    for step in db.scalars(select(StepRun).where(StepRun.run_id.in_([run.id for run in runs]))).all():
        traces.setdefault(step.run_id, {})[step.position] = step
    failed_at = {run_id: step for run_id, steps in traces.items() for step in steps.values() if step.status == "failed"}
    return templates.TemplateResponse(request, "dashboard.html", {
        "workflow": workflow,
        "line": relay_line(db, workflow),
        "totals": totals(db),
        "runs": runs,
        "traces": traces,
        "inputs": {run.id: json.loads(run.input_json or "{}") for run in runs},
        "failed_at": failed_at,
        "samples": DEMO_SAMPLES,
        "labels": LABELS,
        "dead_letters": db.scalars(select(DeadLetter).where(DeadLetter.replayed.is_(False)).order_by(DeadLetter.id.desc())).all(),
        "contacts": db.scalars(select(Contact).order_by(Contact.updated_at.desc()).limit(8)).all(),
        "contacts_total": db.scalar(select(func.count()).select_from(Contact)) or 0,
        "events": db.scalars(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(10)).all(),
        "connectors": [name for name in CONNECTORS if name != "transform" and name != "ai"],
        "outages": OUTAGES,
    })


@app.get("/runs/{run_id}", response_class=HTMLResponse)
def run_page(request: Request, run_id: int, db: Session = Depends(get_db)):
    run = db.get(Run, run_id)
    if not run:
        raise HTTPException(404, "Run not found")
    workflow = db.get(Workflow, run.workflow_id)
    steps = {step.position: step for step in db.scalars(select(StepRun).where(StepRun.run_id == run_id)).all()}
    letter = db.scalar(select(DeadLetter).where(DeadLetter.run_id == run_id))
    definition = json.loads(workflow.definition_json)["steps"] if workflow else []
    trace = [{"step": step, "result": steps.get(position), "label": LABELS.get(step.get("connector"), step.get("key"))}
             for position, step in enumerate(definition)]
    return templates.TemplateResponse(request, "run.html", {
        "run": run,
        "workflow": workflow,
        "trace": trace,
        # A replay starts at the step that failed; earlier steps belong to the original run.
        "start_at": min(steps) if run.resumed_from and steps else 0,
        "letter": letter,
        "replays": db.scalars(select(Run).where(Run.resumed_from == run_id)).all(),
        "input": json.loads(run.input_json or "{}"),
        # tojson escapes "&" as & for script safety; autoescaping already covers a <pre>.
        "input_text": json.dumps(json.loads(run.input_json or "{}"), indent=2, ensure_ascii=False),
        "output_text": json.dumps(json.loads(run.output_json or "{}"), indent=2, ensure_ascii=False),
    })


@app.post("/webhooks/lead")
def lead_webhook(
    payload: WebhookPayload,
    db: Session = Depends(get_db),
    x_relaydesk_secret: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, max_length=120),
):
    require_secret(x_relaydesk_secret)
    # A sender that retries a delivery must not trigger a second welcome email.
    if idempotency_key:
        existing = db.scalar(select(Run).where(Run.idempotency_key == idempotency_key))
        if existing:
            return {**run_summary(existing), "duplicate_delivery": True}
    workflow = ensure_demo_workflow(db)
    if not workflow.enabled:
        raise HTTPException(409, "The lead workflow is paused")
    try:
        run = execute_workflow(db, workflow, payload.model_dump(), idempotency_key=idempotency_key)
    except IntegrityError:  # the same key arrived twice at the same moment
        db.rollback()
        existing = db.scalar(select(Run).where(Run.idempotency_key == idempotency_key))
        return {**run_summary(existing), "duplicate_delivery": True}
    return run_summary(run)


@app.post("/workflows/{workflow_id}/run")
def manual_run(workflow_id: int, request: ManualRunRequest, db: Session = Depends(get_db)):
    workflow = db.get(Workflow, workflow_id)
    if not workflow:
        raise HTTPException(404, "Workflow not found")
    if not workflow.enabled:
        raise HTTPException(409, "Workflow is paused")
    return run_summary(execute_workflow(db, workflow, request.payload, trigger="manual"))


@app.post("/workflows/{workflow_id}/toggle")
def toggle_workflow(workflow_id: int, db: Session = Depends(get_db)):
    workflow = db.get(Workflow, workflow_id)
    if not workflow:
        raise HTTPException(404, "Workflow not found")
    workflow.enabled = not workflow.enabled
    db.commit()
    audit(db, "workflow_resumed" if workflow.enabled else "workflow_paused", "workflow", workflow.id, workflow.name)
    return RedirectResponse("/", status_code=303)


@app.post("/connectors/{name}/outage")
def toggle_outage(name: str, db: Session = Depends(get_db)):
    """Demo switch: pretend a provider is down to watch retries and the dead-letter queue."""
    if name not in CONNECTORS:
        raise HTTPException(404, "Unknown connector")
    if name in OUTAGES:
        OUTAGES.discard(name)
        audit(db, "provider_restored", "connector", name, f"{name} is back up")
    else:
        OUTAGES.add(name)
        audit(db, "provider_down", "connector", name, f"{name} marked as down for the demo")
    return RedirectResponse("/", status_code=303)


@app.post("/dead-letters/{letter_id}/replay")
def replay_from_ui(letter_id: int, db: Session = Depends(get_db)):
    run = _replay(db, letter_id)
    return RedirectResponse(f"/runs/{run.id}", status_code=303)


@app.post("/api/dead-letters/{letter_id}/replay")
def replay_api(letter_id: int, db: Session = Depends(get_db)):
    return run_summary(_replay(db, letter_id))


def _replay(db: Session, letter_id: int) -> Run:
    letter = db.get(DeadLetter, letter_id)
    if not letter:
        raise HTTPException(404, "Dead letter not found")
    if letter.replayed:
        raise HTTPException(409, f"Already replayed as run #{letter.replay_run_id}")
    original = db.get(Run, letter.run_id)
    workflow = db.get(Workflow, original.workflow_id) if original else None
    if not workflow:
        raise HTTPException(404, "The workflow of this run no longer exists")
    return replay_dead_letter(db, letter, workflow)


@app.post("/demo/run")
def run_demo(sample: int = Form(0), db: Session = Depends(get_db)):
    workflow = ensure_demo_workflow(db)
    if not workflow.enabled:
        return RedirectResponse("/", status_code=303)
    run = execute_workflow(db, workflow, DEMO_SAMPLES[sample % len(DEMO_SAMPLES)], trigger="demo")
    return RedirectResponse(f"/runs/{run.id}", status_code=303)


@app.get("/api/workflows")
def api_workflows(db: Session = Depends(get_db)):
    return [{
        "id": w.id,
        "name": w.name,
        "trigger_type": w.trigger_type,
        "enabled": w.enabled,
        "definition": json.loads(w.definition_json),
    } for w in db.scalars(select(Workflow).order_by(Workflow.id)).all()]


@app.get("/api/runs")
def api_runs(limit: int = 50, db: Session = Depends(get_db)):
    rows = db.scalars(select(Run).order_by(Run.id.desc()).limit(min(max(limit, 1), 500))).all()
    return [{
        "id": r.id,
        "workflow_id": r.workflow_id,
        "status": r.status,
        "trigger": r.trigger,
        "resumed_from": r.resumed_from,
        "error": r.error,
        "started_at": r.started_at.isoformat(),
        "finished_at": r.finished_at.isoformat() if r.finished_at else None,
    } for r in rows]


@app.get("/api/runs/{run_id}")
def api_run(run_id: int, db: Session = Depends(get_db)):
    run = db.get(Run, run_id)
    if not run:
        raise HTTPException(404, "Run not found")
    steps = db.scalars(select(StepRun).where(StepRun.run_id == run_id).order_by(StepRun.position, StepRun.id)).all()
    return {
        "run": {**run_summary(run), "workflow_id": run.workflow_id, "input": json.loads(run.input_json or "{}"), "resumed_from": run.resumed_from},
        "steps": [{
            "position": s.position,
            "step_key": s.step_key,
            "connector": s.connector,
            "status": s.status,
            "attempts": s.attempts,
            "duration_ms": s.duration_ms,
            "detail": s.detail,
        } for s in steps],
    }


@app.get("/api/dead-letters")
def api_dead_letters(db: Session = Depends(get_db)):
    return [{
        "id": d.id,
        "run_id": d.run_id,
        "step_key": d.step_key,
        "reason": d.reason,
        "replayed": d.replayed,
        "replay_run_id": d.replay_run_id,
    } for d in db.scalars(select(DeadLetter).order_by(DeadLetter.id.desc())).all()]


@app.get("/api/contacts")
def api_contacts(db: Session = Depends(get_db)):
    return [{
        "id": c.id,
        "email": c.email,
        "name": c.name,
        "company": c.company,
        "score": c.score,
        "stage": c.stage,
        "source": c.source,
    } for c in db.scalars(select(Contact).order_by(Contact.updated_at.desc())).all()]
