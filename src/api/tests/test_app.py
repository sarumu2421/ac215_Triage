import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import app
import pytest
from fastapi.testclient import TestClient

# /health w the db + gcp checks faked: only the response shape + status code are tested here
# (the real checks run in tests/smoke)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(app, "check_database", lambda: {"status": "ok"})
    monkeypatch.setattr(app, "check_gcp", lambda: {"status": "ok", "project": "p"})
    return TestClient(app.app)


def test_health_reports_the_deployed_version(client, monkeypatch):
    monkeypatch.setenv("APP_VERSION", "b07f931")
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"database": {"status": "ok"}, "gcp": {"status": "ok", "project": "p"},
                        "version": "b07f931"}


def test_health_version_defaults_to_dev(client, monkeypatch):
    monkeypatch.delenv("APP_VERSION", raising=False)
    assert client.get("/health").json()["version"] == "dev"


def test_failed_check_is_still_503_with_a_version(client, monkeypatch):
    def down():
        raise ConnectionError("db is off")

    monkeypatch.setattr(app, "check_database", down)
    r = client.get("/health")
    assert r.status_code == 503
    assert r.json()["database"] == {"status": "error", "error": "ConnectionError: db is off"}
    assert "version" in r.json()
