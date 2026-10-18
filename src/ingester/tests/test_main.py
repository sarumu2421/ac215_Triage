import os
import sys
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402

pgserver = pytest.importorskip("pgserver")  # throwaway local postgres, no docker needed

import load_db  # noqa: E402
import main  # noqa: E402

# main.py end to end against a throwaway db, w fake trials instead of CT.gov (no network)


def fake_trial(nct_id):
    return {"protocolSection": {
        "identificationModule": {"nctId": nct_id, "briefTitle": f"trial {nct_id}"},
        "statusModule": {"overallStatus": "RECRUITING"},
        "descriptionModule": {"briefSummary": "tests a drug"},
        "conditionsModule": {"conditions": ["Breast Cancer"]},
        "eligibilityModule": {"eligibilityCriteria": "Inclusion Criteria:\n\n* Age >= 18\n\nExclusion Criteria:\n\n* Pregnant"},
    }}


TRIALS = [fake_trial(f"NCT0000000{i}") for i in range(1, 4)]
MANIFEST = {
    "snapshot_id": "ctgov-2026-10-17", "data_timestamp": "2026-10-17T09:00:05", "api_version": "2.0.5",
    "query": {"condition": "breast cancer"}, "n_trials": 3, "sha256": "abc",
}


@pytest.fixture
def db(tmp_path):
    srv = pgserver.get_server(str(tmp_path / "pgdata"), cleanup_mode="stop")
    u = urlparse(srv.get_uri())
    os.environ["DB_HOST"] = parse_qs(u.query)["host"][0]
    os.environ["DB_USER"] = "postgres"
    os.environ["DB_NAME"] = "postgres"
    os.environ["DB_PORT"] = "5432"
    return srv


def query(sql):
    with load_db.get_connection() as conn:
        return conn.execute(sql).fetchall()


def test_loads_from_snapshot_and_stamps_version(db, monkeypatch):
    monkeypatch.setattr(main, "snapshot_exists", lambda: True)
    monkeypatch.setattr(main, "load_snapshot", lambda: (TRIALS, MANIFEST))
    monkeypatch.setenv("MAX_TRIALS", "2")
    main.main()

    snapshots = query("select snapshot_id, n_trials, sha256 from snapshots")
    assert snapshots == [{"snapshot_id": "ctgov-2026-10-17", "n_trials": 3, "sha256": "abc"}]
    # only MAX_TRIALS trials loaded, each stamped w the version it came from
    rows = query("select nct_id, snapshot_id, brief_summary, conditions from trials order by nct_id")
    assert [r["nct_id"] for r in rows] == ["NCT00000001", "NCT00000002"]
    assert all(r["snapshot_id"] == "ctgov-2026-10-17" for r in rows)
    assert rows[0]["brief_summary"] == "tests a drug"
    assert rows[0]["conditions"] == ["Breast Cancer"]


def test_reloading_same_snapshot_doesnt_duplicate(db, monkeypatch):
    monkeypatch.setattr(main, "snapshot_exists", lambda: True)
    monkeypatch.setattr(main, "load_snapshot", lambda: (TRIALS, MANIFEST))
    main.main()
    main.main()
    assert len(query("select * from snapshots")) == 1
    assert len(query("select * from trials")) == 3


def test_no_snapshot_falls_back_to_live_fetch(db, monkeypatch):
    # no snapshot yet (e.g. before dvc pull) -> old behavior, so the pipeline still runs,
    # but rows say they're not from a versioned snapshot (snapshot_id null)
    monkeypatch.setattr(main, "snapshot_exists", lambda: False)
    monkeypatch.setattr(main, "fetch_trials", lambda *args, **kwargs: TRIALS)
    main.main()
    rows = query("select snapshot_id from trials")
    assert len(rows) == 3 and all(r["snapshot_id"] is None for r in rows)
    assert query("select * from snapshots") == []


def test_max_trials_all_loads_everything(db, monkeypatch):
    monkeypatch.setenv("MAX_TRIALS", "all")
    monkeypatch.setattr(main, "snapshot_exists", lambda: True)
    monkeypatch.setattr(main, "load_snapshot", lambda: (TRIALS, MANIFEST))
    main.main()
    assert len(query("select * from trials")) == 3


def test_max_trials_setting(monkeypatch):
    monkeypatch.delenv("MAX_TRIALS", raising=False)
    assert main.max_trials() == 10  # default: same small load as before
    monkeypatch.setenv("MAX_TRIALS", "ALL")
    assert main.max_trials() is None  # None = no limit
    monkeypatch.setenv("MAX_TRIALS", "250")
    assert main.max_trials() == 250
