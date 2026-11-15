import json
import os

os.environ["RELAYDESK_DB_URL"] = "sqlite://"  # never touch data/

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.connectors.base import OUTAGES
from app.db import Base, init_db
from app.models import Workflow
from app.services import workflow_engine
from app.services.demo import DEMO_WORKFLOW


@pytest.fixture(autouse=True)
def no_waiting_and_no_outages(monkeypatch):
    monkeypatch.setattr(workflow_engine, "RETRY_DELAYS", (0, 0))
    OUTAGES.clear()
    yield
    OUTAGES.clear()


@pytest.fixture()
def engine():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    init_db(eng)
    yield eng
    Base.metadata.drop_all(eng)


@pytest.fixture()
def db(engine):
    session = sessionmaker(bind=engine, autoflush=False)()
    yield session
    session.close()


@pytest.fixture()
def workflow(db):
    wf = Workflow(name="test", trigger_type="manual", definition_json=json.dumps(DEMO_WORKFLOW))
    db.add(wf)
    db.commit()
    db.refresh(wf)
    return wf


@pytest.fixture()
def client(engine, monkeypatch):
    maker = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr(main, "SessionLocal", maker)

    def override():
        session = maker()
        try:
            yield session
        finally:
            session.close()

    main.app.dependency_overrides[main.get_db] = override
    with TestClient(main.app, follow_redirects=False) as test_client:
        yield test_client
    main.app.dependency_overrides.clear()
