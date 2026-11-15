import json
import logging
import time
from typing import Callable

from sqlalchemy.orm import Session

from ..connectors.base import ConnectorResult
from ..connectors.registry import CONNECTORS
from ..models import DeadLetter, Run, StepRun, Workflow, utcnow
from .audit import audit
from .contact_service import upsert_contact

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
# Pause before the 2nd and 3rd attempt. The old loop retried instantly with
# the same input, which never helps a provider that is down for a second.
RETRY_DELAYS = (0.2, 0.6)


def steps_of(workflow: Workflow) -> list[dict]:
    return json.loads(workflow.definition_json).get("steps", [])


def _attempt(connector, action: str, payload: dict) -> ConnectorResult:
    try:
        return connector.execute(action, payload)
    except Exception as error:  # a crashing connector is treated like a provider error
        log.exception("Connector %s crashed", connector.name)
        return ConnectorResult(False, payload, f"{type(error).__name__}: {error}", retryable=True)


def execute_workflow(
    db: Session,
    workflow: Workflow,
    payload: dict,
    *,
    trigger: str = "webhook",
    idempotency_key: str | None = None,
    start_at: int = 0,
    resumed_from: int | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Run:
    """Run the workflow's steps in order, from step number `start_at` (0-based)."""
    run = Run(
        workflow_id=workflow.id,
        input_json=json.dumps(payload),
        status="running",
        trigger=trigger,
        idempotency_key=idempotency_key,
        resumed_from=resumed_from,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    audit(db, "workflow_started", "run", run.id, workflow.name if not resumed_from else f"{workflow.name}, replay of run #{resumed_from}")

    current = dict(payload)
    try:
        for position, step in enumerate(steps_of(workflow)):
            if position < start_at:
                continue
            step_key = step.get("key") or f"step_{position + 1}"
            connector_name = step.get("connector", "transform")
            connector = CONNECTORS.get(connector_name)
            if connector is None:
                raise RuntimeError(f"{step_key}: unknown connector '{connector_name}'")

            started = time.perf_counter()
            result = ConnectorResult(False, current, "not run")
            attempts = 0
            for attempts in range(1, MAX_ATTEMPTS + 1):
                result = _attempt(connector, step.get("action", "execute"), current)
                if result.ok or not result.retryable:
                    break
                if attempts < MAX_ATTEMPTS:
                    sleep(RETRY_DELAYS[min(attempts - 1, len(RETRY_DELAYS) - 1)])

            db.add(StepRun(
                run_id=run.id,
                position=position,
                step_key=step_key,
                connector=connector_name,
                status="success" if result.ok else "failed",
                attempts=attempts,
                duration_ms=int((time.perf_counter() - started) * 1000),
                detail=result.detail,
            ))
            db.commit()

            if not result.ok:
                db.add(DeadLetter(
                    run_id=run.id,
                    position=position,
                    step_key=step_key,
                    payload_json=json.dumps(current),
                    reason=result.detail,
                ))
                db.commit()
                raise RuntimeError(f"{step_key}: {result.detail}")
            current = result.data

        contact = upsert_contact(db, current)
        if contact:
            current["contact_id"] = contact.id
        run.status = "success"
        run.output_json = json.dumps(current)
        run.finished_at = utcnow()
        db.commit()
        audit(db, "workflow_completed", "run", run.id, f"{workflow.name} completed")
    except Exception as error:
        db.rollback()
        run.status = "failed"
        run.error = str(error)
        run.output_json = json.dumps(current)
        run.finished_at = utcnow()
        db.commit()
        audit(db, "workflow_failed", "run", run.id, str(error))
    return run


def replay_dead_letter(db: Session, letter: DeadLetter, workflow: Workflow, **kwargs) -> Run:
    """Continue the original run from the step that failed, with the data it had then."""
    run = execute_workflow(
        db,
        workflow,
        json.loads(letter.payload_json),
        trigger="replay",
        start_at=letter.position,
        resumed_from=letter.run_id,
        **kwargs,
    )
    letter.replayed = True
    letter.replay_run_id = run.id
    db.commit()
    audit(db, "dead_letter_replayed", "dead_letter", letter.id, f"Replayed as run #{run.id}: {run.status}")
    return run
