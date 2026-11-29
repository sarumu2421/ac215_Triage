# test_smoke.py - "build environment" tests: run against the whole app started w docker compose
# (docker-compose.ci.yml in ci), not against one service's code. checks the containers start
# and talk to each other. later e2e / acceptance tests go next to this file
# run (app already up): uvx pytest tests/smoke
import json
import os
import time
import urllib.request

API = os.environ.get("API_URL", "http://localhost:8000")
FRONTEND = os.environ.get("FRONTEND_URL", "http://localhost:3000")


def get(url, retries=10):
    # a just-started container can need a few seconds -> retry before failing
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=10) as r:
                return r.status, r.read().decode()
        except OSError:
            if attempt == retries - 1:
                raise
            time.sleep(2)


def get_json(url):
    status, body = get(url)
    return status, json.loads(body)


def test_api_is_up():
    status, _ = get(f"{API}/")
    assert status == 200


def test_health_db_and_gcp_ok():
    status, body = get_json(f"{API}/health")
    assert status == 200
    assert body["database"]["status"] == "ok" and body["gcp"]["status"] == "ok"


def test_trials_come_from_the_db():
    _, trials = get_json(f"{API}/trials")
    # sorted by nct_id; tests/integration/seed.sql adds NCT00000002-3 after it
    assert trials[0]["nct_id"] == "NCT00000001"
    assert trials[0]["n_criteria"] == 1


def test_patients_come_from_the_db():
    _, patients = get_json(f"{API}/patients")
    assert patients[0]["patient_id"] == "P001"


def test_frontend_serves_the_page():
    status, html = get(FRONTEND)
    assert status == 200 and '<div id="root">' in html


def test_frontend_reaches_the_api():
    # the browser calls /api/... on the frontend; vite forwards it to the api container
    _, trials = get_json(f"{FRONTEND}/api/trials")
    assert trials[0]["nct_id"] == "NCT00000001"
