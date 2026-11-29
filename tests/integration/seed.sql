-- seed.sql - fake data for the ci integration tests (docker-compose.ci.yml runs it after
-- tests/smoke/seed.sql). 2 more trials, w what the ingester jobs would have added:
--   NCT00000002 - fits patient P002: 2 inclusion criteria (embedded + 1 qwen-tagged), 1 exclusion
--   NCT00000003 - age 18-40 only, qwen-tagged demographic -> the api's age filter drops it for P002 (54)
-- every embedding = '[1,0,0,...]' (768 numbers), the vector fake_gemini.py returns for any patient,
-- so both trials are "similar" and only the filter decides

insert into trials (nct_id, brief_title, overall_status, phase, conditions, brief_summary) values
    ('NCT00000002', 'HER2 Integration Trial', 'RECRUITING', '{PHASE2}',
     '{"HER2-positive Breast Cancer"}', 'fake trial for the integration tests'),
    ('NCT00000003', 'Young Adults Integration Trial', 'RECRUITING', '{PHASE2}',
     '{"Breast Cancer"}', 'fake trial only for ages 18-40');

insert into criteria (criterion_id, nct_id, section, position, text) values
    ('NCT00000002-inclusion-0', 'NCT00000002', 'inclusion', 0, 'HER2-positive metastatic breast cancer'),
    ('NCT00000002-inclusion-1', 'NCT00000002', 'inclusion', 1, 'ECOG performance status 0-1'),
    ('NCT00000002-exclusion-2', 'NCT00000002', 'exclusion', 2, 'Active untreated brain metastases'),
    ('NCT00000003-inclusion-0', 'NCT00000003', 'inclusion', 0, 'Age 18 to 40 years');

-- qwen tags (ingester llm_parse.py). model + prompt version = the api's TAG_MODEL / TAG_VERSION defaults
insert into llm_criteria (criterion_id, model, prompt_version, text, types, items, valid_json) values
    ('NCT00000002-inclusion-0', 'Qwen/Qwen2.5-1.5B-Instruct+lora_n1500', 'v4',
     'HER2-positive metastatic breast cancer', '{}',
     '[{"concept": "HER2-positive breast cancer", "negated": false}]', true),
    ('NCT00000003-inclusion-0', 'Qwen/Qwen2.5-1.5B-Instruct+lora_n1500', 'v4',
     'Age 18 to 40 years', '{demographic}',
     '[{"concept": "age", "negated": false, "threshold": "18-40 years"}]', true);

-- embeddings (ingester embed_criteria.py): inclusion criteria + trial profiles
insert into criterion_embeddings (criterion_id, model, text, embedding)
select c.criterion_id, 'gemini-embedding-2', c.text, ('[1' || repeat(',0', 767) || ']')::vector
from criteria c where c.nct_id in ('NCT00000002', 'NCT00000003') and c.section = 'inclusion';

insert into trial_embeddings (nct_id, model, text, embedding)
select t.nct_id, 'gemini-embedding-2', t.brief_title, ('[1' || repeat(',0', 767) || ']')::vector
from trials t where t.nct_id in ('NCT00000002', 'NCT00000003');

-- a fuller patient than smoke's P001 (same json shape as the frontend sends). has every field
-- the frontend form requires (age, sex, stage, ER, PR, HER2), so tests/e2e can submit it as is
insert into patients (patient_id, source, age, record) values
    ('P002', 'integration-seed', 54,
     '{"patient_id": "P002", "age": 54, "sex": "female", "stage": "IV", "ER": "positive (90%)",
       "PR": "negative", "HER2": "positive", "ECOG_performance_status": 1,
       "comorbidities": ["hypertension"]}');
