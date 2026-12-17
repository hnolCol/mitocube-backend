"""
Route-level tests for the public /api/health endpoint.
Uses FastAPI dependency_overrides with a fake database, like test_migrated_routers.py.
"""

import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(SRC_DIR))

import routers.health.health as health_module
from routers.health.health import public_router as health_router


class FakeDB:
    def __init__(self, fail=False):
        self.fail = fail

    def health_check(self):
        if self.fail:
            raise ConnectionError("db unreachable")
        return True


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(health_router)
    monkeypatch.setattr(health_module.Database, "DB", staticmethod(lambda: FakeDB()))
    with TestClient(app) as c:
        yield c


def test_health_ok(client):
    resp = client.get("/api/health/")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert "version" in body
    assert body["database"] == "ok"


def test_health_needs_no_auth(client):
    resp = client.get("/api/health/")
    assert resp.status_code == 200


def test_health_reports_db_outage(client, monkeypatch):
    monkeypatch.setattr(health_module.Database, "DB", staticmethod(lambda: FakeDB(fail=True)))
    resp = client.get("/api/health/")
    assert resp.status_code == 200
    assert resp.json()["database"] == "unreachable"
