# embed_criteria.py - first step of the RAG pipeline: embed each inclusion criterion w gemini,
# saved to the criterion_embeddings table (pgvector) for top-k search later
# (patient -> most relevant criteria). also embeds one "profile" per trial (title + conditions
# + brief summary) into trial_embeddings, for the api's 2nd search (patient -> trials)
# reads criteria already loaded by load_db.py / main.py, so run one of those first
# runs on vertex ai (google cloud's "agent platform"), billed to the gcp project: logs in w
# the service account key in GOOGLE_APPLICATION_CREDENTIALS (needs the "Agent Platform User" role)
# run: python embed_criteria.py               -> every criterion not embedded yet
#      python embed_criteria.py NCT06234137   -> just that trial
# both parts skip what's already embedded, so a rerun only does new / changed criteria + trials
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from google import genai
from google.genai import errors, types
from load_db import apply_schema, get_connection

MODEL = "gemini-embedding-2"
# 768 = one of gemini's recommended sizes (768/1536/3072) - smaller to store + search, and
# pgvector can only index vectors up to 2000 dims. changing it also means changing
# vector(768) in embeddings_schema.sql (and re-embedding everything)
DIMENSIONS = 768
# vertex region to call; env var so it can be changed w/o code changes
LOCATION = os.environ.get("VERTEX_LOCATION", "global")
# which criteria get embedded (criteria.section): inclusion only for now
SECTIONS = ["inclusion"]
SAVE_EVERY = 50  # commit to the db every 50 criteria, so a crash keeps finished work
MAX_RETRIES = 5  # per text, on rate-limit (429) errors only
# embed calls at once - vertex only takes one text per request, so this is where the speed
# comes from. too many -> more 429s (each retried in embed_text)
MAX_PARALLEL = 8


def document_text(text, title=None):
    # gemini-embedding-2 has no task_type setting - the task goes in the text itself.
    # stored documents use "title: ... | text: ..." (no title -> "none"); the patient
    # query later should use "task: search result | query: ..." so the two match up
    return f"title: {title or 'none'} | text: {text}"


def profile_text(trial):
    # what a trial profile embedding is made of (the title goes in document_text's title slot).
    # None -> nothing worth embedding beyond the title
    parts = []
    if trial.get("conditions"):
        parts.append("conditions: " + ", ".join(trial["conditions"]))
    if trial.get("brief_summary"):
        parts.append(" ".join(trial["brief_summary"].split()))  # collapse ct.gov's line breaks
    return "\n".join(parts) or None


def criteria_to_embed(conn, nct_id=None):
    # same idea as llm_parse.criteria_to_parse: criteria (in SECTIONS) w no embedding yet
    # for this model, or whose text changed since they were embedded. everything else is skipped
    query = """
        select c.criterion_id, c.text from criteria c
        left join criterion_embeddings e on e.criterion_id = c.criterion_id and e.model = %s
        where (e.criterion_id is null or e.text <> c.text) and c.section = any(%s)
    """
    params = [MODEL, SECTIONS]
    if nct_id:
        query += " and c.nct_id = %s"
        params.append(nct_id)
    return conn.execute(query + " order by c.nct_id, c.position", params).fetchall()


def trials_to_embed(conn, nct_id=None):
    # trials w no profile embedding yet, or whose title / conditions / summary changed since.
    # only trials w inclusion criteria - the api can't judge a trial w/o them
    query = """
        select t.nct_id, t.brief_title, t.conditions, t.brief_summary, e.text as embedded
        from trials t
        left join trial_embeddings e on e.nct_id = t.nct_id and e.model = %s
        where exists (select 1 from criteria c where c.nct_id = t.nct_id and c.section = any(%s))
    """
    params = [MODEL, SECTIONS]
    if nct_id:
        query += " and t.nct_id = %s"
        params.append(nct_id)
    todo = []
    for t in conn.execute(query + " order by t.nct_id", params).fetchall():
        body = profile_text(t)
        if body is None:
            continue
        text = document_text(body, t["brief_title"])
        if t["embedded"] != text:
            todo.append({"nct_id": t["nct_id"], "text": text})
    return todo


def batches(rows):
    # chunks of SAVE_EVERY rows - each chunk is embedded, then saved in one commit
    for i in range(0, len(rows), SAVE_EVERY):
        yield rows[i:i + SAVE_EVERY]


def retry_delay(error):
    # seconds gemini asks us to wait (RetryInfo "retryDelay": "52s"), else 60
    for detail in (error.details or {}).get("error", {}).get("details", []):
        if detail.get("@type", "").endswith("RetryInfo"):
            return float(detail.get("retryDelay", "60s").rstrip("s")) + 1
    return 60


def embed_text(client, text, formatted=False):
    # one text per call: on vertex, gemini-embedding-2 only accepts one input per request.
    # formatted: text is already in document_text's format (trial profiles)
    for attempt in range(MAX_RETRIES + 1):
        try:
            result = client.models.embed_content(
                model=MODEL,
                contents=text if formatted else document_text(text),
                config=types.EmbedContentConfig(output_dimensionality=DIMENSIONS),
            )
            break
        except errors.ClientError as e:
            # 429 = per-minute quota -> wait as long as gemini says, then retry
            if e.code != 429 or attempt == MAX_RETRIES:
                raise
            wait = retry_delay(e)
            print(f"rate limited, waiting {wait:.0f}s")
            time.sleep(wait)
    vector = result.embeddings[0].values
    if len(result.embeddings) != 1 or len(vector) != DIMENSIONS:
        raise RuntimeError(f"expected 1 embedding of size {DIMENSIONS}, "
                           f"got {[len(e.values) for e in result.embeddings]}")
    return vector


def to_pgvector(values):
    # pgvector reads vectors as text like "[0.1,0.2,...]" - avoids needing the pgvector
    # python package just to write them
    return "[" + ",".join(str(v) for v in values) + "]"


def save_embeddings(conn, rows, vectors):
    now = datetime.now(UTC)
    for row, vector in zip(rows, vectors):
        conn.execute(
            """
            insert into criterion_embeddings (criterion_id, model, text, embedding, created_at)
            values (%s, %s, %s, %s::vector, %s)
            on conflict (criterion_id, model) do update set
                text = excluded.text, embedding = excluded.embedding,
                created_at = excluded.created_at
            """,
            (row["criterion_id"], MODEL, row["text"], to_pgvector(vector), now),
        )
    conn.commit()  # save each batch right away, so a crash keeps finished work


def save_trial_embeddings(conn, rows, vectors):
    now = datetime.now(UTC)
    for row, vector in zip(rows, vectors):
        conn.execute(
            """
            insert into trial_embeddings (nct_id, model, text, embedding, created_at)
            values (%s, %s, %s, %s::vector, %s)
            on conflict (nct_id, model) do update set
                text = excluded.text, embedding = excluded.embedding,
                created_at = excluded.created_at
            """,
            (row["nct_id"], MODEL, row["text"], to_pgvector(vector), now),
        )
    conn.commit()


def embed_trials(conn, client, nct_id=None):
    # same batching + parallel calls as embed_all, for the trial profiles
    todo = trials_to_embed(conn, nct_id)
    done = 0
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL) as pool:
        for batch in batches(todo):
            vectors = list(pool.map(lambda r: embed_text(client, r["text"], formatted=True), batch))
            save_trial_embeddings(conn, batch, vectors)
            done += len(batch)
            print(f"embedded {done}/{len(todo)} trial profiles")
    return done


def embed_all(conn, client, nct_id=None):
    todo = criteria_to_embed(conn, nct_id)
    done = 0
    # each batch's calls run in parallel; map keeps the order, so vectors line up w rows.
    # db writes stay on this thread
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL) as pool:
        for batch in batches(todo):
            vectors = list(pool.map(lambda r: embed_text(client, r["text"]), batch))
            save_embeddings(conn, batch, vectors)
            done += len(batch)
            print(f"embedded {done}/{len(todo)}")
    return done


if __name__ == "__main__":
    nct_id = sys.argv[1] if len(sys.argv) > 1 else None  # None -> all loaded trials

    with get_connection() as conn:
        apply_schema(conn, "embeddings_schema.sql")
        conn.commit()  # keep the table even if embedding fails below

        if not criteria_to_embed(conn, nct_id) and not trials_to_embed(conn, nct_id):
            # also hit if the trial was never loaded (run load_db.py / main.py first)
            print(f"nothing to embed for {nct_id or 'all loaded trials'} (already embedded, or not loaded yet)")
            sys.exit(0)

        # vertex ai, authenticated w the service account key (GOOGLE_APPLICATION_CREDENTIALS)
        client = genai.Client(vertexai=True, project=os.environ["GCP_PROJECT"], location=LOCATION)
        n = embed_all(conn, client, nct_id)
        n_trials = embed_trials(conn, client, nct_id)

    print(f"done: embedded {n} criteria + {n_trials} trial profiles w {MODEL} "
          f"({DIMENSIONS} dims, vertex {LOCATION})")
