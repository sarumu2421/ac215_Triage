ChatGPT 5.6 Terra

I'm building a clinical trial matching tool for breast cancer and need fully synthetic
(fictional) patients to test it. Generate patients as a JSON array, 10 per reply. When I
say "next", continue with the next 10, numbering patient_id from where you stopped
(P001–P100). Do not repeat patients.

Each patient must have these fields:
- patient_id
- age, sex
- diagnosis_date (YYYY-MM-DD, between 2018 and 2026)
- histology (e.g., invasive ductal carcinoma, invasive lobular carcinoma)
- stage (I–IV) and TNM
- ER, PR, HER2 status (HER2 as positive / low / negative), Ki-67 %
- germline BRCA1/2 status (positive / negative / not tested)
- metastatic_sites (list, empty if none), including whether brain/CNS metastases are present and whether treated/stable
- menopausal_status
- ECOG performance status (0–4)
- treatment_history: list of {drug_or_procedure, setting (neoadjuvant/adjuvant/metastatic), line, start_date, end_date, reason_stopped (completed/progression/toxicity)}
- surgeries and radiation with dates
- recent_labs with date (within last 30 days): ANC, platelets, hemoglobin, creatinine or creatinine clearance, total bilirubin, AST, ALT
- LVEF % (if relevant, e.g., HER2+ patients)
- comorbidities (e.g., diabetes, heart failure, hepatitis B/C, HIV, prior other cancer with year)
- current_medications
- pregnancy/contraception status (if premenopausal)
- missing_fields: list any field you deliberately left unknown
- one_line_summary

Across all 100 patients, use this mix:
- Subtype: ~50% HR+/HER2−, ~25% HER2+, ~25% triple-negative
- Stage: ~40% early stage (I–III), ~60% metastatic
- Treatment: some treatment-naive, some after 1 line, some after 2+ lines (including prior CDK4/6 inhibitors, trastuzumab/pertuzumab, T-DXd, chemotherapy, immunotherapy)
- About 20% edge cases that commonly decide trial eligibility: active or treated brain metastases, ECOG 2–3, labs just outside typical cutoffs, recent surgery or chemo within the last 2–4 weeks, other cancer within 5 years, uncontrolled infection, pregnancy, age under 18 or over 80
- About 10% with some fields missing, to test "insufficient information"

Keep every patient clinically consistent (dates in logical order, treatments that match the subtype and stage, plausible lab values). Use today's date as 2026-10-14. Return only the JSON array.