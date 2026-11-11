import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import embed_criteria
import pytest
from embed_criteria import (
    DIMENSIONS,
    MODEL,
    batches,
    criteria_to_embed,
    document_text,
    embed_all,
    embed_text,
    embed_trials,
    profile_text,
    trials_to_embed,
)


def one_hot(i, dims=DIMENSIONS):
    v = [0.0] * dims
    v[i % dims] = 1.0
    return v


class FakeClient:
    # stands in for genai.Client() - no credentials or network needed. records each call
    # and returns a one-hot vector (1.0 at index len(text)), so different texts point in
    # different directions and nearest-neighbour search has a right answer
    def __init__(self, n_vectors=1, dims=DIMENSIONS):
        self.calls = []
        self.n_vectors, self.dims = n_vectors, dims
        self.models = self

    def embed_content(self, model, contents, config):
        self.calls.append(contents)
        return SimpleNamespace(embeddings=[
            SimpleNamespace(values=one_hot(len(contents), self.dims)) for _ in range(self.n_vectors)
        ])


# --- no database needed ---

def test_document_text_uses_gemini_retrieval_format():
    assert document_text("Known HIV infection") == "title: none | text: Known HIV infection"
    assert document_text("x", "Some Trial") == "title: Some Trial | text: x"


def test_profile_text_conditions_then_summary():
    t = {"conditions": ["TNBC", "Breast Cancer"], "brief_summary": "Tests a drug.\n\n  In women."}
    assert profile_text(t) == "conditions: TNBC, Breast Cancer\nTests a drug. In women."
    assert profile_text({"brief_summary": "Only summary"}) == "Only summary"
    assert profile_text({"conditions": None, "brief_summary": None}) is None


def test_one_call_per_text_in_document_format():
    # vertex only accepts one input per embed_content call
    client = FakeClient()
    vector = embed_text(client, "a")
    assert client.calls == ["title: none | text: a"]
    assert len(vector) == DIMENSIONS


def test_wrong_number_or_size_of_embeddings_raises():
    with pytest.raises(RuntimeError):
        embed_text(FakeClient(n_vectors=2), "a")
    with pytest.raises(RuntimeError):
        embed_text(FakeClient(dims=3072), "a")


def test_batches_of_save_every(monkeypatch):
    monkeypatch.setattr(embed_criteria, "SAVE_EVERY", 3)
    sizes = [len(b) for b in batches([{"text": "x"}] * 7)]
    assert sizes == [3, 3, 1]


# --- with a throwaway postgres (has pgvector) ---

pgserver = pytest.importorskip("pgserver")
import load_db


@pytest.fixture
def conn(tmp_path):
    from urllib.parse import parse_qs, urlparse

    srv = pgserver.get_server(str(tmp_path / "pgdata"), cleanup_mode="stop")
    u = urlparse(srv.get_uri())
    os.environ["DB_HOST"] = parse_qs(u.query)["host"][0]
    os.environ["DB_USER"] = "postgres"
    os.environ["DB_NAME"] = "postgres"
    os.environ["DB_PORT"] = "5432"

    with load_db.get_connection() as c:
        load_db.apply_schema(c)
        load_db.apply_schema(c, "embeddings_schema.sql")
        for nct in ("NCT00000001", "NCT00000002"):
            c.execute("insert into trials (nct_id, brief_title, conditions, brief_summary) "
                      "values (%s, %s, %s, %s)", (nct, f"Trial {nct}", ["Breast Cancer"], f"Summary of {nct}"))
            for i, text in enumerate(["age > 18", "Known HIV infection"]):
                c.execute(
                    "insert into criteria (criterion_id, nct_id, section, position, text) "
                    "values (%s, %s, 'inclusion', %s, %s)",
                    (f"{nct}-inclusion-{i}", nct, i, text),
                )
            # not embedded: only inclusion criteria are (embed_criteria.SECTIONS)
            c.execute(
                "insert into criteria (criterion_id, nct_id, section, position, text) "
                "values (%s, %s, 'exclusion', 2, 'Pregnant or breastfeeding')",
                (f"{nct}-exclusion-2", nct),
            )
        yield c


def test_embeds_everything_then_nothing_on_rerun(conn):
    assert embed_all(conn, FakeClient()) == 4
    rows = conn.execute(
        "select criterion_id, model, vector_dims(embedding) dims from criterion_embeddings"
    ).fetchall()
    assert len(rows) == 4
    assert all(r["model"] == MODEL and r["dims"] == DIMENSIONS for r in rows)

    client = FakeClient()
    assert embed_all(conn, client) == 0  # already embedded -> skipped
    assert client.calls == []


def test_only_one_trial_when_nct_id_given(conn):
    assert embed_all(conn, FakeClient(), "NCT00000002") == 2
    assert len(criteria_to_embed(conn)) == 2  # NCT00000001 still to do


def test_reembeds_when_text_changed(conn):
    embed_all(conn, FakeClient())
    # simulate load_db.py reloading a trial whose criterion text changed
    conn.execute("update criteria set text = 'age >= 21' where criterion_id = 'NCT00000001-inclusion-0'")
    assert [r["criterion_id"] for r in criteria_to_embed(conn)] == ["NCT00000001-inclusion-0"]
    embed_all(conn, FakeClient())
    row = conn.execute(
        "select text from criterion_embeddings where criterion_id = 'NCT00000001-inclusion-0'"
    ).fetchone()
    assert row["text"] == "age >= 21"


def test_embeddings_survive_criteria_reload(conn):
    # load_db.py deletes + reinserts a trial's criteria - no foreign key, so embeddings stay
    embed_all(conn, FakeClient())
    conn.execute("delete from criteria where nct_id = 'NCT00000001'")
    n = conn.execute("select count(*) from criterion_embeddings").fetchone()["count"]
    assert n == 4


def test_nearest_neighbour_search_works(conn):
    # the pgvector side the later patient search will use: order by cosine distance
    # (<=>) and the matching criteria come back first
    embed_all(conn, FakeClient())
    query = embed_criteria.to_pgvector(one_hot(len(document_text("Known HIV infection"))))
    top = conn.execute(
        "select c.text, e.embedding <=> %s::vector as distance from criterion_embeddings e "
        "join criteria c using (criterion_id) order by distance limit 2",
        (query,),
    ).fetchall()
    assert [r["text"] for r in top] == ["Known HIV infection"] * 2  # one per trial
    assert top[0]["distance"] == pytest.approx(0.0)


def rate_limit_error(delay="7s"):
    from google.genai import errors
    return errors.ClientError(429, {"error": {
        "code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota exceeded",
        "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}],
    }})


class FlakyClient(FakeClient):
    # fails w the given errors first, then works like FakeClient
    def __init__(self, failures):
        super().__init__()
        self.failures = list(failures)

    def embed_content(self, model, contents, config):
        if self.failures:
            raise self.failures.pop(0)
        return super().embed_content(model, contents, config)


def test_rate_limit_waits_and_retries(monkeypatch):
    waits = []
    monkeypatch.setattr(embed_criteria.time, "sleep", waits.append)
    assert len(embed_text(FlakyClient([rate_limit_error("7s")]), "a")) == DIMENSIONS
    assert waits == [8.0]  # gemini's retryDelay + 1s


def test_other_errors_not_retried(monkeypatch):
    from google.genai import errors
    monkeypatch.setattr(embed_criteria.time, "sleep", lambda s: pytest.fail("should not wait"))
    bad_request = errors.ClientError(400, {"error": {"code": 400, "message": "bad", "status": "INVALID_ARGUMENT"}})
    with pytest.raises(errors.ClientError):
        embed_text(FlakyClient([bad_request]), "a")


def test_only_inclusion_criteria_embedded(conn):
    embed_all(conn, FakeClient())
    sections = conn.execute(
        "select distinct c.section from criterion_embeddings e join criteria c using (criterion_id)"
    ).fetchall()
    assert [r["section"] for r in sections] == ["inclusion"]


# --- trial profiles (trial_embeddings) ---

def test_trial_profiles_embedded_once(conn):
    assert embed_trials(conn, FakeClient()) == 2
    rows = conn.execute("select nct_id, text, vector_dims(embedding) dims from trial_embeddings "
                        "order by nct_id").fetchall()
    assert [r["nct_id"] for r in rows] == ["NCT00000001", "NCT00000002"]
    assert rows[0]["text"] == ("title: Trial NCT00000001 | text: conditions: Breast Cancer\n"
                               "Summary of NCT00000001")
    assert rows[0]["dims"] == DIMENSIONS
    client = FakeClient()
    assert embed_trials(conn, client) == 0 and client.calls == []


def test_trial_reembedded_when_summary_changes(conn):
    embed_trials(conn, FakeClient())
    conn.execute("update trials set brief_summary = 'New summary' where nct_id = 'NCT00000002'")
    assert [r["nct_id"] for r in trials_to_embed(conn)] == ["NCT00000002"]


def test_trials_wo_criteria_or_profile_skipped(conn):
    conn.execute("insert into trials (nct_id, brief_title) values ('NCT00000003', 'No criteria')")
    conn.execute("insert into trials (nct_id, brief_title) values ('NCT00000004', 'No summary')")
    conn.execute("insert into criteria (criterion_id, nct_id, section, position, text) "
                 "values ('NCT00000004-inclusion-0', 'NCT00000004', 'inclusion', 0, 'x')")
    assert {r["nct_id"] for r in trials_to_embed(conn)} == {"NCT00000001", "NCT00000002"}
    assert len(trials_to_embed(conn, "NCT00000001")) == 1
