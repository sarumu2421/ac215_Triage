# test_integration.py - integration tests: the real containers working together (docker-compose.ci.yml):
# frontend -> api -> postgres (pgvector, real schemas + seed.sql), w fake_gemini.py in place of
# vertex ai. unit tests (src/*/tests) check one service's functions; these check the services +
# the data the ingester jobs leave behind (criteria, qwen tags, embeddings) fit together
# run (app already up, see docker-compose.ci.yml): uvx pytest tests/integration
import json
import os
import urllib.error
import urllib.request

API = os.environ.get("API_URL", "http://localhost:8000")
FRONTEND = os.environ.get("FRONTEND_URL", "http://localhost:3000")


def call(url, body=None):
    # GET, or POST w a json body -> (status, json)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:  # 4xx / 5xx -> still return the error body
        return e.code, json.loads(e.read())


def test_trial_detail_has_its_criteria():
    status, trial = call(f"{API}/trials/NCT00000002")
    assert status == 200
    assert [c["section"] for c in trial["criteria"]] == ["inclusion", "inclusion", "exclusion"]
    # the fine-tuned qwen tags (seed.sql) show up, same model as matching uses
    assert trial["criteria"][0]["llm_items"][0]["concept"] == "HER2-positive breast cancer"


def test_unknown_trial_is_404():
    status, _ = call(f"{API}/trials/NCT99999999")
    assert status == 404


def test_retrieval_uses_embeddings_and_age_filter():
    # api embeds the patient (fake gemini) -> pgvector search over the seeded embeddings.
    # NCT00000003 (ages 18-40) is dropped by the qwen-tag age filter before the search
    status, r = call(f"{API}/patients/P002/criteria")
    assert status == 200
    assert {c["nct_id"] for c in r["criteria"]} == {"NCT00000002"}
    assert "NCT00000003" in r["filters"]["excluded_trials"]


def test_match_stored_patient_end_to_end():
    # all 5 matching steps: retrieve -> rerank -> inclusion check -> pick best -> confirm
    status, r = call(f"{API}/patients/P002/match")
    assert status == 200
    assert r["match"]["nct_id"] == "NCT00000002"
    assert r["match"]["decision"] == "confirmed"
    # the exclusion criterion came from the db + was checked in step 5
    assert [c["criterion_id"] for c in r["match"]["exclusion_criteria"]] == ["NCT00000002-exclusion-2"]
    assert [t["nct_id"] for t in r["trials"]] == ["NCT00000002"]


def test_unknown_patient_is_404():
    status, _ = call(f"{API}/patients/P999/match")
    assert status == 404


def test_frontend_match_goes_through_to_the_api():
    # what the browser does on "Find Candidate Trials": POST the form's patient to the frontend,
    # vite forwards /api/... to the api container
    patient = {"patient_id": "NEW1", "age": 50, "sex": "female", "HER2": "positive"}
    status, r = call(f"{FRONTEND}/api/patients/match", patient)
    assert status == 200
    assert r["patient_id"] == "NEW1"
    assert r["match"]["nct_id"] == "NCT00000002"
