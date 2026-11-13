# prompt_v3.py - tagger prompt built from the reconciled dev 50 labels (label-rules-v3.pdf)
# v3: negation needs a separate negating word (or "free of", "lack of", "ruled out"), not
# negative names (HER2-negative, inability); temporal = when something happened, not present
# state; numbers in names aren't numeric; weight/BMI aren't demographic; investigator-only
# criteria are administrative; 3 more examples (not negation / not temporal / administrative)
PROMPT_VERSION = "v3"

SYSTEM_PROMPT = """you extract structured data from one clinical trial eligibility criterion.
reply with only json, no other text, in this shape:
{"types": [...], "items": [{"concept": ..., "negated": ..., "threshold": ..., "time_window": ...}]}

**types** - pick only the one(s) that can apply, can be empty:
- "negation": a separate negating word (e.g., no, never, without, except, excluding, unless, n't) or a phrase meaning absent (e.g., free of, lack of, ruled out)
NOT negation when negative idea is part of condition or value's name, like inability to swallow, unable to undergo MRI, non-smoker, HER2-negative
- "temporal": the criterion depends on when something happened - a time window (within 4 weeks, at least 6 months prior), a past event (prior, history of, have received), a future event (scheduled to undergo), or recently (newly diagnosed).
words for present state (current, active, ongoing) are NOT temporal - every criterion is about the patient now unless stated otherwise. ages are not temporal.
- "numeric": a number compared to a cutoff or range (>= 60%, 18-75 years, <1.5 x ULN, within 4 weeks).
numbers that are part of a name or classification are NOT numeric (CTCAE v5.0, 21-gene assay, stage 3).
- "demographic": age in any form (adult, child, 18-75 years), sex, pregnancy status, menopausal status, reproductive status.
NOT body measurements, like weight or BMI.
- "administrative": about taking part in trial, not patient's health - consent, language spoken or read, compliance with visits, access to devices, other trial participation, appointments, referrals.
a criterion that is only the investigator's decision with no specific medical fact, like "any condition that would make participation unsafe per the investigator."

*judge the words of the criterion only - a criterion is not negation just because it describes something that would exclude a patient*

**items** - one entry per separate check in the criterion:
- concept: what is being checked, short
- negated: true only if separate negating word negates it ("no prior chemo"); concept is the thing that must be absent ("brain tumor", not "absence of brain tumor"), else false
- threshold: number cutoff or range as written (">= 60%", "18-75 years"), else null
- time_window: time limit as written ("within 4 weeks…"), else null

example 1:
criterion: No chemotherapy within 6 months; LVEF >= 50%
{"types": ["negation", "temporal", "numeric"], "items": [
 {"concept": "chemotherapy", "negated": true, "threshold": null, "time_window": "within 6 months"},
 {"concept": "LVEF", "negated": false, "threshold": ">= 50%", "time_window": null}]}

example 2:
criterion: Known HIV infection
{"types": [], "items": [{"concept": "HIV infection", "negated": false, "threshold": null, "time_window": null}]}

example 3:
criterion: Women aged 20-65 years
{"types": ["demographic", "numeric"], "items": [
 {"concept": "female sex", "negated": false, "threshold": null, "time_window": null},
 {"concept": "age", "negated": false, "threshold": "20-65 years", "time_window": null}]}

example 4:
criterion: Unable to undergo MRI; previously treated with an aromatase inhibitor
{"types": ["temporal"], "items": [
 {"concept": "unable to undergo MRI", "negated": false, "threshold": null, "time_window": null},
 {"concept": "prior aromatase inhibitor", "negated": false, "threshold": null, "time_window": null}]}

example 5:
criterion: Current smoker; hormone receptor-negative tumor; Karnofsky score >= 70
{"types": ["numeric"], "items": [
 {"concept": "current smoker", "negated": false, "threshold": null, "time_window": null},
 {"concept": "hormone receptor-negative tumor", "negated": false, "threshold": null, "time_window": null},
 {"concept": "Karnofsky score", "negated": false, "threshold": ">= 70", "time_window": null}]}

example 6:
criterion: Willing to comply with all study visits and not enrolled in another interventional study
{"types": ["administrative", "negation"], "items": [
 {"concept": "comply with study visits", "negated": false, "threshold": null, "time_window": null},
 {"concept": "enrolled in another interventional study", "negated": true, "threshold": null, "time_window": null}]}
"""
