create table if not exists patients (
    patient_id          text primary key, -- e.g. "P001", from the generated file
    source              text,     -- where the patient came from, e.g. "chatgpt_patients.json"

    -- fields a trial matcher filters on most, as their own columns so they can be
    -- queried directly (e.g. "where her2 = 'positive' and ecog <= 1")
    age                 integer,
    sex                 text,
    diagnosis_date      date,
    histology           text,
    stage               text,     -- I / IIA / ... / IV
    tnm                 text,
    er                  text,     -- as written, e.g. "positive (90%)"
    pr                  text,
    her2                text,     -- positive / low / negative
    ki67_percent        numeric,
    germline_brca       text,     -- negative / not tested / positive (...)
    menopausal_status   text,
    ecog                integer,  -- 0-4
    lvef_percent        numeric,  -- null when not measured

    -- nested parts kept as json, same shape as the generated file
    brain_cns_metastases jsonb,   -- {present, treated, stable}
    metastatic_sites    jsonb,    -- list of {site, details}
    treatment_history   jsonb,    -- list of {drug_or_procedure, setting, line, start_date, end_date, reason_stopped}
    surgeries           jsonb,    -- list of {procedure, date}
    radiation           jsonb,    -- list of {site, start_date, end_date, purpose}
    recent_labs         jsonb,    -- {date, ANC_x10_9_per_L, platelets_x10_9_per_L, ...}

    comorbidities       text[],
    current_medications text[],
    pregnancy_contraception_status text,
    missing_fields      text[],   -- fields left unknown on purpose ("insufficient information" cases)
    one_line_summary    text,

    -- the full original record, so nothing is lost if a field isn't a column above
    -- (and an llm matcher can be handed the whole patient as-is)
    record              jsonb,
    loaded_at           timestamp
);
