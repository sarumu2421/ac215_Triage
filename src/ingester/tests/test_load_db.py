import os
import sys
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

pgserver = pytest.importorskip("pgserver")  # throwaway local postgres, no docker needed

import load_db
from fetch_trials import fetch_trial_by_id

NCT_ID = "NCT06234137"

# these tests make one REAL call to clinicaltrials.gov (fetch_trial_by_id in the
# trial fixture below) - need internet access


@pytest.fixture
def conn(tmp_path):
    srv = pgserver.get_server(str(tmp_path / "pgdata"), cleanup_mode="stop")
    u = urlparse(srv.get_uri())
    os.environ["DB_HOST"] = parse_qs(u.query)["host"][0]
    os.environ["DB_USER"] = "postgres"
    os.environ["DB_NAME"] = "postgres"
    os.environ["DB_PORT"] = "5432"

    with load_db.get_connection() as c:
        load_db.apply_schema(c)
        yield c


@pytest.fixture(scope="module")
def trial():
    # load_trial takes already-fetched trial json, so fetch once and share it
    # across both tests (scope="module")
    return fetch_trial_by_id(NCT_ID)


def test_load_and_reload_is_idempotent(conn, trial):
    n1 = load_db.load_trial(conn, trial)
    n2 = load_db.load_trial(conn, trial)
    assert n1 == n2 > 0  # same count both times, and not an empty/broken load

    n_trials = conn.execute("select count(*) from trials").fetchone()["count"]
    n_criteria = conn.execute(
        "select count(*) from criteria where nct_id = %s", (NCT_ID,)
    ).fetchone()["count"]
    assert n_trials == 1  # not duplicated
    assert n_criteria == n1  # not duplicated


def test_tier_survives_reload(conn, trial):
    load_db.load_trial(conn, trial)
    # simulate a teammate's patient-matching code setting a real tier
    conn.execute(
        "update trials set eligibility_tier = %s where nct_id = %s",
        ("likely_eligible", NCT_ID),
    )

    load_db.load_trial(conn, trial)  # simulate a routine re-fetch

    tier = conn.execute(
        "select eligibility_tier from trials where nct_id = %s", (NCT_ID,)
    ).fetchone()["eligibility_tier"]
    assert tier == "likely_eligible"  # NOT wiped back to null


def test_phase_is_saved(conn, trial):
    load_db.load_trial(conn, trial)
    expected = trial["protocolSection"].get("designModule", {}).get("phases")
    phase = conn.execute(
        "select phase from trials where nct_id = %s", (NCT_ID,)
    ).fetchone()["phase"]
    assert phase == expected  # list like ["PHASE2"], or None for observational


def test_observational_trial_without_phase_loads(conn, trial):
    # observational studies have no "phases" in designModule - should save null, not crash
    no_phase = {"protocolSection": {**trial["protocolSection"], "designModule": {}}}
    load_db.load_trial(conn, no_phase)
    phase = conn.execute(
        "select phase from trials where nct_id = %s", (NCT_ID,)
    ).fetchone()["phase"]
    assert phase is None


def test_schema_adds_phase_to_old_trials_table(conn):
    # a database set up before phase existed (e.g. cloud sql) already has a trials
    # table, so "create table if not exists" skips it - the alter table line in
    # schema.sql has to add the column
    conn.execute("alter table trials drop column phase")
    load_db.apply_schema(conn)
    cols = [r["column_name"] for r in conn.execute(
        "select column_name from information_schema.columns where table_name = 'trials'"
    ).fetchall()]
    assert "phase" in cols


def test_summary_conditions_and_snapshot_id_saved(conn, trial):
    load_db.load_trial(conn, trial, snapshot_id="ctgov-2026-10-17")
    row = conn.execute(
        "select brief_summary, conditions, snapshot_id from trials where nct_id = %s", (NCT_ID,)
    ).fetchone()
    assert row["brief_summary"] == trial["protocolSection"]["descriptionModule"]["briefSummary"]
    assert row["conditions"] == trial["protocolSection"]["conditionsModule"]["conditions"]
    assert row["snapshot_id"] == "ctgov-2026-10-17"


def test_snapshot_id_defaults_to_null(conn, trial):
    # load_db.py NCT... (and anything else calling load_trial w/o a snapshot) still works,
    # and the row says it wasn't loaded from a versioned snapshot
    load_db.load_trial(conn, trial)
    row = conn.execute("select snapshot_id from trials where nct_id = %s", (NCT_ID,)).fetchone()
    assert row["snapshot_id"] is None


def test_schema_adds_versioning_columns_to_old_trials_table(conn):
    # same idea as the phase test: an older db (e.g. cloud sql) gets the new columns + table
    for col in ("brief_summary", "conditions", "snapshot_id"):
        conn.execute(f"alter table trials drop column {col}")
    conn.execute("drop table snapshots")
    load_db.apply_schema(conn)
    cols = [r["column_name"] for r in conn.execute(
        "select column_name from information_schema.columns where table_name = 'trials'"
    ).fetchall()]
    assert {"brief_summary", "conditions", "snapshot_id"} <= set(cols)
    assert conn.execute("select count(*) from snapshots").fetchone()["count"] == 0


def test_get_connection_retries_then_gives_up(monkeypatch):
    # a dropped connection (like the proxy handshake reset on vertex) gets retried;
    # if it keeps failing, the error still comes through. no real db or waiting needed
    import psycopg

    calls = []

    def flaky_connect(**kwargs):
        calls.append(1)
        if len(calls) < 2:
            raise psycopg.OperationalError("server closed the connection unexpectedly")
        return "connection"

    monkeypatch.setattr(load_db.time, "sleep", lambda s: None)
    monkeypatch.setattr(load_db.psycopg, "connect", flaky_connect)
    assert load_db.get_connection() == "connection"  # failed once, worked on try 2
    assert len(calls) == 2

    def always_fails(**kwargs):
        raise psycopg.OperationalError("down")

    monkeypatch.setattr(load_db.psycopg, "connect", always_fails)
    with pytest.raises(psycopg.OperationalError):
        load_db.get_connection()
