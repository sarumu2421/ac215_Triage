import json
import os
import sys
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import generate_validation_patients as gen
import load_patients
import pytest

POOL = [f"NCT{i:08d}" for i in range(gen.N_TRIALS)]


def read_json(path):
    with open(path) as f:
        return json.load(f)


def data_rows(path):
    # tab-separated rows of the matches file, skipping the # comment lines
    with open(path) as f:
        return [line.split("\t") for line in f if not line.startswith("#")]


def plan_json(n_none=gen.N_NO_MATCH, n=gen.N_PATIENTS):
    # n patients: the first n_none match nothing, the rest 1-3 trials from the pool
    return {"patients": [{"targets": [] if i < n_none else POOL[i % 30:i % 30 + 1 + i % 3],
                          "sketch": f"patient {i}"} for i in range(n)]}


# ---------- plan validation ----------

def test_validate_plan_assigns_ids_in_order():
    plan = gen.validate_plan(plan_json(), set(POOL))
    assert [p["patient_id"] for p in plan[:2]] == ["V001", "V002"]
    assert plan[-1]["patient_id"] == "V050"
    assert plan[0]["targets"] == []  # the no-match patient
    assert all(1 <= len(p["targets"]) <= 3 for p in plan[1:])


def test_validate_plan_dedupes_targets():
    plan = plan_json()
    plan["patients"][1]["targets"] = [POOL[0], POOL[0]]
    assert gen.validate_plan(plan, set(POOL))[1]["targets"] == [POOL[0]]


@pytest.mark.parametrize("bad", [
    plan_json(n=49),                                    # wrong number of patients
    plan_json(n_none=2),                                # too many no-match patients
    plan_json(n_none=0),                                # no no-match patient
    {"patients": [{"targets": ["NCT99999999"]}] * 50},  # trial not in the pool
    {"nope": []},
])
def test_validate_plan_rejects(bad):
    with pytest.raises(ValueError):
        gen.validate_plan(bad, set(POOL))


def test_validate_plan_rejects_too_many_targets():
    plan = plan_json()
    plan["patients"][1]["targets"] = POOL[:4]
    with pytest.raises(ValueError):
        gen.validate_plan(plan, set(POOL))


# ---------- check ----------

def test_check_mismatches():
    verdicts = {
        "A": {"verdict": "eligible"},        # target, ok
        "B": {"verdict": "uncertain"},       # target, not confirmed -> mismatch
        "C": {"verdict": "not_eligible"},    # other, ok
        "D": {"verdict": "eligible", "reason": "meets all"},  # other but eligible -> mismatch
        # E missing -> mismatch
    }
    out = gen.check_mismatches({"A", "B"}, {"A", "B", "C", "D", "E"}, verdicts)
    assert set(out) == {"B", "D", "E"}
    assert out["D"] == {"expected": "not_eligible", "got": "eligible", "reason": "meets all"}
    assert out["E"]["got"] == "missing"


def test_matches_text():
    results = [
        {"patient": {"patient_id": "V001", "one_line_summary": "no fit"}, "targets": [], "verified": True},
        {"patient": {"patient_id": "V002", "one_line_summary": "HER2+"}, "targets": ["NCT1", "NCT2"],
         "verified": False},
    ]
    rows = [line for line in gen.matches_text(results, [{"nct_id": "NCT1"}, {"nct_id": "NCT2"}]).splitlines()
            if not line.startswith("#")]
    assert rows == ["V001\tnone\tyes\tno fit", "V002\tNCT1,NCT2\tno\tHER2+"]


# ---------- database: trial pool + full run ----------

pgserver = pytest.importorskip("pgserver")  # throwaway local postgres, no docker needed


@pytest.fixture
def conn(tmp_path):
    srv = pgserver.get_server(str(tmp_path / "pgdata"), cleanup_mode="stop")
    u = urlparse(srv.get_uri())
    os.environ["DB_HOST"] = parse_qs(u.query)["host"][0]
    os.environ["DB_USER"] = "postgres"
    os.environ["DB_NAME"] = "postgres"
    os.environ["DB_PORT"] = "5432"

    with load_patients.get_connection() as c:
        # just the columns fetch_trials reads (the real tables come from ingester/schema.sql;
        # the embedding column itself isn't read, so no pgvector needed)
        c.execute("""
            create table trials (nct_id text primary key, brief_title text, conditions text[],
                                 phase text[]);
            create table criteria (criterion_id text primary key, nct_id text, section text,
                                   position integer, text text);
            create table criterion_embeddings (criterion_id text, model text, text text);
        """)
        for i in range(37):
            nct = f"NCT{i:08d}"
            # 35/36: observational (no phase) / device (NA) -> never picked
            phase = None if i == 35 else ["NA"] if i == 36 else ["PHASE2"]
            c.execute("insert into trials values (%s, %s, %s, %s)", (nct, f"trial {i}", ["Breast Cancer"], phase))
            c.execute("insert into criteria values (%s, %s, 'inclusion', 0, 'age >= 18')", (f"{nct}-i-0", nct))
            c.execute("insert into criteria values (%s, %s, 'exclusion', 1, 'pregnant')", (f"{nct}-e-1", nct))
            if i < 32 or i > 34:  # trials 32-34 aren't embedded -> never picked
                c.execute("insert into criterion_embeddings values (%s, %s, 'age >= 18')",
                          (f"{nct}-i-0", gen.EMBED_MODEL))
        # embedded, but the text changed since -> stale, so not picked either
        c.execute("update criteria set text = 'age >= 21' where criterion_id = 'NCT00000031-i-0'")
        c.commit()
        yield c


def test_fetch_trials_picks_embedded_trials_deterministically(conn):
    trials = gen.fetch_trials(conn, n=30)
    ids = [t["nct_id"] for t in trials]
    assert len(ids) == 30
    assert not {f"NCT{i:08d}" for i in range(31, 37)} & set(ids)
    assert ids == [t["nct_id"] for t in gen.fetch_trials(conn, n=30)]  # same seed -> same pool
    assert [c["section"] for c in trials[0]["criteria"]] == ["inclusion", "exclusion"]
    assert "EXCLUSION CRITERIA:\n- pregnant" in gen.trial_text(trials[0])


def fake_gemini(prompt, temperature):
    # plan -> plan_json over the real pool; patient -> a minimal record; check -> agree w
    # the targets named in the prompt, except V002's first try (to exercise the retry)
    pool = sorted({l.split()[1].rstrip(":") for l in prompt.splitlines() if l.startswith("TRIAL NCT")})
    if prompt.startswith("I'm building a validation set"):
        return {"patients": [{"targets": [] if i == 0 else [pool[i % len(pool)]], "sketch": "s"}
                             for i in range(gen.N_PATIENTS)]}
    if prompt.startswith("I'm building a clinical trial"):
        pid = prompt.split("Write ONE patient, id ")[1].split(".")[0]
        targets = prompt.split("MATCH exactly these trials: ")[1].split("\n")[0]
        fake_gemini.targets[pid] = [] if targets == "NONE" else targets.split(", ")
        fake_gemini.calls[pid] = fake_gemini.calls.get(pid, 0) + 1
        return {"patient": {"patient_id": "WRONG", "age": 50, "one_line_summary": f"{pid} summary"},
                "match_reasons": {t: "fits" for t in fake_gemini.targets[pid]}, "non_match_reasons": {}}
    pid = json.loads(prompt.split("PATIENT RECORD (json):\n")[1].split("\n")[0])["patient_id"]
    targets = fake_gemini.targets[pid]
    flip = pid == "V002" and fake_gemini.calls[pid] == 1
    return {n: {"verdict": "eligible" if (n in targets) != flip else "not_eligible", "reason": "r"}
            for n in pool}


def test_full_run(conn, tmp_path, monkeypatch):
    fake_gemini.targets, fake_gemini.calls = {}, {}
    monkeypatch.setattr(gen, "generate_json", fake_gemini)
    for name in ("PATIENTS_FILE", "MATCHES_FILE", "REASONS_FILE", "PROGRESS_FILE"):
        monkeypatch.setattr(gen, name, str(tmp_path / name.lower()))

    gen.main(load=True)

    patients = read_json(gen.PATIENTS_FILE)
    assert len(patients) == 50 and patients[0]["patient_id"] == "V001"  # model's id overridden
    assert "targets" not in patients[0]  # answer key stays out of the patient record
    rows = data_rows(gen.MATCHES_FILE)
    assert rows[0][:3] == ["V001", "none", "yes"]
    assert sum(r[1] == "none" for r in rows) == gen.N_NO_MATCH
    reasons = read_json(gen.REASONS_FILE)["patients"]
    assert reasons["V002"]["attempts"] == 2 and reasons["V002"]["verified"]  # retried after mismatch
    n = conn.execute("select count(*) from patients where source = 'patients_file'").fetchone()["count"]
    assert n == 50

    assert not os.path.exists(gen.PROGRESS_FILE)  # cleaned up once the set is done
    with pytest.raises(SystemExit):  # second run refuses to overwrite the set
        gen.main()


def test_resume_after_crash(conn, tmp_path, monkeypatch):
    # crash partway (a 429 that outlasts the retries), then the same command finishes the
    # set w the same plan, without regenerating the patients that were already done
    fake_gemini.targets, fake_gemini.calls = {}, {}
    for name in ("PATIENTS_FILE", "MATCHES_FILE", "REASONS_FILE", "PROGRESS_FILE"):
        monkeypatch.setattr(gen, name, str(tmp_path / name.lower()))
    monkeypatch.setattr(gen, "MAX_PARALLEL", 1)  # deterministic order

    def crashing(prompt, temperature):
        if "Write ONE patient, id V010." in prompt:
            raise RuntimeError("429 RESOURCE_EXHAUSTED")
        return fake_gemini(prompt, temperature)

    monkeypatch.setattr(gen, "generate_json", crashing)
    with pytest.raises(RuntimeError):
        gen.main(load=False)
    progress = read_json(gen.PROGRESS_FILE)
    # V010 lost; the others finished before or while it crashed are saved
    assert "V010" not in progress["results"]
    assert {f"V{i:03d}" for i in range(1, 10)} <= set(progress["results"])

    calls_before = dict(fake_gemini.calls)
    monkeypatch.setattr(gen, "generate_json", fake_gemini)
    gen.main(load=False)
    assert fake_gemini.calls["V001"] == calls_before["V001"]  # not regenerated
    rows = data_rows(gen.MATCHES_FILE)
    assert len(rows) == 50
    assert [r[1] for r in rows] == [",".join(p["targets"]) or "none" for p in progress["plan"]]  # same plan
