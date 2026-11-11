-- tables for the RAG pipeline (embed_criteria.py). separate from schema.sql because it
-- needs the pgvector extension: cloud sql and the test postgres (pgserver) have it, but a
-- plain postgres:16 container doesn't - keeping it here means main.py / load_db.py still
-- run against any postgres
create extension if not exists vector;

create table if not exists criterion_embeddings (
    -- one row per (criterion, embedding model), same idea as llm_criteria: separate
    -- table w no foreign key, so load_db.py's delete + reinsert of criteria doesn't wipe
    -- embeddings. text = what was embedded, so a changed criterion gets re-embedded
    criterion_id  text,
    model         text,          -- e.g. "gemini-embedding-2"
    text          text,          -- criterion text that was embedded
    embedding     vector(768),   -- 768 = embed_criteria.DIMENSIONS
    created_at    timestamp,
    primary key (criterion_id, model)
);

-- index for fast top-k nearest-neighbour search by cosine distance (the "<=>" operator),
-- for the patient -> criteria search later. hnsw works on an empty table and stays
-- correct as rows are added
create index if not exists criterion_embeddings_hnsw
    on criterion_embeddings using hnsw (embedding vector_cosine_ops);

create table if not exists trial_embeddings (
    -- one row per (trial, embedding model): the trial's "profile" (title + conditions + brief
    -- summary) as one vector, for a 2nd search next to the criteria one - catches trials whose
    -- purpose fits the patient even when no single criterion looks like the patient.
    -- no foreign key, same as criterion_embeddings. text = what was embedded, so a changed
    -- title / summary gets re-embedded
    nct_id      text,
    model       text,
    text        text,
    embedding   vector(768),
    created_at  timestamp,
    primary key (nct_id, model)
);

create index if not exists trial_embeddings_hnsw
    on trial_embeddings using hnsw (embedding vector_cosine_ops);
