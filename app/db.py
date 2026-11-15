import os
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    pass


def database_url() -> str:
    """RELAYDESK_DB_URL overrides the default SQLite file (tests use memory)."""
    if os.environ.get("RELAYDESK_DB_URL"):
        return os.environ["RELAYDESK_DB_URL"]
    data = Path(__file__).resolve().parent.parent / "data"
    data.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{data / 'relaydesk.db'}"


engine = create_engine(database_url(), connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

# Columns added after the first release, so older databases keep working.
LATE_COLUMNS = {
    "runs": {"idempotency_key": "VARCHAR(120)", "trigger": "VARCHAR(30) DEFAULT 'webhook'", "resumed_from": "INTEGER"},
    "step_runs": {"duration_ms": "INTEGER DEFAULT 0", "position": "INTEGER DEFAULT 0"},
    "dead_letters": {"replay_run_id": "INTEGER", "position": "INTEGER DEFAULT 0"},
}


def init_db(bind=None) -> None:
    from . import models  # noqa: F401  (registers the tables)

    bind = bind or engine
    Base.metadata.create_all(bind=bind)
    inspector = inspect(bind)
    with bind.begin() as conn:
        for table, columns in LATE_COLUMNS.items():
            existing = {column["name"] for column in inspector.get_columns(table)}
            for name, kind in columns.items():
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {kind}"))
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_runs_idempotency ON runs (idempotency_key)"))
