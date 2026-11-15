from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..models import DeadLetter, Run, StepRun, Workflow
from .workflow_engine import steps_of

LABELS = {
    "transform": "Normalize",
    "ai": "AI qualify",
    "crm": "CRM upsert",
    "sheets": "Sheets log",
    "email": "Welcome email",
    "chatbot": "Team alert",
}


def relay_line(db: Session, workflow: Workflow, last_runs: int = 50) -> list[dict]:
    """Per step of the workflow: how the last runs went through it."""
    run_ids = select(Run.id).where(Run.workflow_id == workflow.id).order_by(Run.id.desc()).limit(last_runs).scalar_subquery()
    # sum() over a comparison is typed as Boolean by SQLAlchemy, which turns 2 into True.
    # case() keeps the counts as integers.
    count_if = lambda condition: func.sum(case((condition, 1), else_=0))  # noqa: E731
    rows = db.execute(
        select(
            StepRun.position,
            count_if(StepRun.status == "success"),
            count_if(StepRun.status == "failed"),
            count_if(StepRun.attempts > 1),
            func.avg(StepRun.duration_ms),
        )
        .where(StepRun.run_id.in_(run_ids))
        .group_by(StepRun.position)
    ).all()
    by_position = {row[0]: row for row in rows}

    line = []
    for position, step in enumerate(steps_of(workflow)):
        _, passed, failed, retried, avg_ms = by_position.get(position, (position, 0, 0, 0, 0))
        line.append({
            "position": position,
            "key": step.get("key"),
            "connector": step.get("connector"),
            "label": LABELS.get(step.get("connector"), step.get("key")),
            "passed": int(passed or 0),
            "failed": int(failed or 0),
            "retried": int(retried or 0),
            "avg_ms": round(float(avg_ms or 0)),
        })
    return line


def totals(db: Session) -> dict:
    count = lambda *where: db.scalar(select(func.count()).select_from(Run).where(*where)) or 0  # noqa: E731
    runs = count()
    success = count(Run.status == "success")
    return {
        "runs": runs,
        "success": success,
        "failed": count(Run.status == "failed"),
        "replayed": count(Run.trigger == "replay"),
        "success_rate": round(100 * success / runs, 1) if runs else 0,
        "dead_letters": db.scalar(select(func.count()).select_from(DeadLetter).where(DeadLetter.replayed.is_(False))) or 0,
    }
