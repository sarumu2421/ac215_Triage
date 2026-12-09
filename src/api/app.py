import logging
import os

import google.auth
import google.auth.transport.requests
import psycopg
from auth import current_user
from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from matches_api import router as matches_router
from matching_api import router as matching_router
from patients_api import router as patients_router
from retrieval_api import router as retrieval_router
from trials_api import router as trials_router

# our own loggers (e.g. triage.matching's step-by-step progress) print at INFO.
# uvicorn's loggers don't propagate to the root logger, so its lines aren't doubled
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per gemini http call - too noisy
logging.getLogger("google_genai").setLevel(logging.WARNING)  # "AFC is enabled..." on every call

app = FastAPI()
# every route in these routers needs a signed-in user (auth.py); only / and /health below are open
# (the load balancer + compose healthchecks call /health w/o a token)
signed_in = [Depends(current_user)]
app.include_router(trials_router, dependencies=signed_in)
app.include_router(patients_router, dependencies=signed_in)
app.include_router(retrieval_router, dependencies=signed_in)
app.include_router(matching_router, dependencies=signed_in)
app.include_router(matches_router, dependencies=signed_in)


@app.get('/')
def read_root():
    return {"message": "triage API placeholder"}


def check_database():
    """Connect to Postgres (through the cloud-postgres proxy) and run SELECT 1."""
    with psycopg.connect(
        host=os.environ.get("DB_HOST", "cloud-postgres"),
        port=os.environ.get("DB_PORT", "5432"),
        user=os.environ.get("DB_USER", "postgres"),
        password=os.environ.get("DB_PASSWORD", ""),
        dbname=os.environ.get("DB_NAME", "trials"),
        connect_timeout=5,
    ) as conn:
        conn.execute("SELECT 1")
    return {"status": "ok"}


def check_gcp():
    """Load the service account key and fetch a token to prove it works."""
    credentials, project = google.auth.default(
        scopes=["https://www.googleapis.com/auth/cloud-platform"]
    )
    credentials.refresh(google.auth.transport.requests.Request())
    expected = os.environ.get("GCP_PROJECT")
    if expected and project != expected:
        raise RuntimeError(f"key is for project '{project}' but GCP_PROJECT is '{expected}'")
    return {"status": "ok", "project": project}


@app.get('/health')
def health():
    results = {}
    for name, check in [("database", check_database), ("gcp", check_gcp)]:
        try:
            results[name] = check()
        # any error = that check failed -> report it in /health instead of crashing
        except Exception as e:  # noqa: BLE001
            results[name] = {"status": "error", "error": f"{type(e).__name__}: {e}"}

    all_ok = all(r["status"] == "ok" for r in results.values())
    # the deployed build: its commit tag on GKE (APP_VERSION, set by deploy/__main__.py), "dev" elsewhere
    results["version"] = os.environ.get("APP_VERSION", "dev")
    return JSONResponse(results, status_code=200 if all_ok else 503)
