-- seed.sql - tiny fake data for the ci smoke test db (docker-compose.ci.yml): 1 trial w 1
-- criterion, 1 patient. runs after the schema files, so the tables already exist
insert into trials (nct_id, brief_title, overall_status) values
    ('NCT00000001', 'Smoke Test Trial', 'RECRUITING');
insert into criteria (criterion_id, nct_id, section, position, text) values
    ('NCT00000001-inclusion-0', 'NCT00000001', 'inclusion', 0, 'Age 18 years or older');
insert into patients (patient_id, source, age, record) values
    ('P001', 'smoke-seed', 54, '{"patient_id": "P001", "age": 54}');
