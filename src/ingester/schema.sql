create table if not exists trials (
    nct_id            text primary key,
    brief_title       text,
    overall_status    text,
    eligibility_text  text, -- raw text, kept for reference/debugging
    fetched_at        timestamp,

    -- placeholder: likely_eligible / needs_review / likely_excluded / null
    -- known simplification - a tier really depends on (patient, trial), not just
    -- the trial alone (same trial can differ per patient) - once patient matching
    -- exists, this should move to its own (patient_id, nct_id, tier) table
    eligibility_tier  text
);

-- added after trials table already existed - "create table if not exists" skips
-- tables that exist, so a new column needs its own statement to reach old databases
-- (e.g. cloud sql). "if not exists" keeps it safe to run every time
alter table trials add column if not exists phase text[]; -- e.g. {PHASE1,PHASE2}, null for observational

create table if not exists criteria (
    -- deterministic id (nct_id-section-position), not auto-increment - re-running
    -- the pipeline on the same trial regenerates the exact same ids, so an upsert
    -- overwrites in place instead of creating duplicate rows
    criterion_id  text primary key,
    nct_id        text references trials(nct_id),
    section       text, -- inclusion / exclusion / unspecified
    position      integer, -- order within the trial, for display
    text          text,
    tags          text[] -- straight from classify()
);

create table if not exists llm_criteria (
    -- one row per (criterion, model, prompt version) - lets qwen 1.5b, 7b, and the
    -- fine-tuned model sit side by side for the same criterion. separate table (not
    -- columns on criteria) since load_db.py deletes + reinserts criteria on every
    -- reload, which would wipe llm results that are slow to recompute.
    -- no foreign key on purpose: it would block that delete. instead we store the
    -- text the llm saw, so a changed criterion can be detected and re-run
    criterion_id    text,
    model           text,     -- e.g. "Qwen/Qwen2.5-1.5B-Instruct"
    prompt_version  text,     -- bump when the prompt changes
    text            text,     -- criterion text the llm actually saw
    types           text[],   -- negation/temporal/numeric/demographic/administrative
    items           jsonb,    -- list of {concept, negated, threshold, time_window}
    raw_output      text,     -- exactly what the model said, for debugging
    valid_json      boolean,  -- did it follow the format? (a metric itself)
    created_at      timestamp,
    primary key (criterion_id, model, prompt_version)
);
