import os
import sys
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402

pgserver = pytest.importorskip("pgserver")  # throwaway local postgres, no docker needed

import load_db  # noqa: E402

NCT_ID = "NCT06234137"

# these tests make a REAL call to clinicaltrials.gov (via load_trial -> fetch_trial_by_id)
# - need internet access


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


def test_load_and_reload_is_idempotent(conn):
    n1 = load_db.load_trial(conn, NCT_ID)
    n2 = load_db.load_trial(conn, NCT_ID)
    assert n1 == n2 > 0  # same count both times, and not an empty/broken load

    n_trials = conn.execute("select count(*) from trials").fetchone()["count"]
    n_criteria = conn.execute(
        "select count(*) from criteria where nct_id = %s", (NCT_ID,)
    ).fetchone()["count"]
    assert n_trials == 1  # not duplicated
    assert n_criteria == n1  # not duplicated


def test_tier_survives_reload(conn):
    load_db.load_trial(conn, NCT_ID)
    # simulate a teammate's patient-matching code setting a real tier
    conn.execute(
        "update trials set eligibility_tier = %s where nct_id = %s",
        ("likely_eligible", NCT_ID),
    )

    load_db.load_trial(conn, NCT_ID)  # simulate a routine re-fetch

    tier = conn.execute(
        "select eligibility_tier from trials where nct_id = %s", (NCT_ID,)
    ).fetchone()["eligibility_tier"]
    assert tier == "likely_eligible"  # NOT wiped back to null
