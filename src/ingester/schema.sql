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
