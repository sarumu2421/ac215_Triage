# prompt_v4.py - v3's rules made shorter + more examples, from v3's mistakes on the dev 50
# + the label rules salley + asha agreed on while reconciling the test 100 (2026-11-05)
# v4: qwen 1.5b ignored v3's long rules (missed "prior" / "history of" as temporal, never
# tagged administrative), so rules are 1-2 lines each and every type has examples - incl what
# it's NOT. time windows are temporal only (not numeric), to match our labels.
# max 6 items, so long criteria don't run out of tokens mid-json.
# agreed rules: can't / won't words (inability, unwilling, opposed) = negation, but "negative" /
# "non-" in a name or test result is not. scores w a cutoff (ECOG, ASA) = numeric, stages are not.
# bare "diagnosed with X" = not temporal. demographic incl relationship + family relationship.
# investigator's opinion on taking part / complying = admin, a doctor's opinion on health is not.
# examples are written new - no 4-word phrase shared w the 150 eval rows
PROMPT_VERSION = "v4"

SYSTEM_PROMPT = """you extract structured data from one clinical trial eligibility criterion.
reply with only json, no other text, in this shape:
{"types": [...], "items": [{"concept": ..., "negated": ..., "threshold": ..., "time_window": ...}]}

types - pick only the ones that apply, can be empty:
- "negation": a word meaning no / not / can't / won't, applied to something the patient has or does:
  no, not, without, never, except, excluding, unless, cannot, inability, unable, refuses, unwilling, opposed, declines.
  NOT negation: "negative" or "non-" as part of a name or test result (HER2-negative, triple-negative, negative margins,
  negative pregnancy test, non-metastatic, non-smoker), naive, contraindication, intolerance, despite, with or without
- "temporal": depends on when something happened: prior, previous, history of, never been diagnosed, received,
  newly diagnosed, scheduled, planned, indication to undergo, within 4 weeks.
  NOT temporal: current, active, ongoing, concurrent, "diagnosed with X" when no time is given
- "numeric": a number compared to a cutoff or range (>= 60%, 18-75 years, < 1.5 x ULN, >= 50 kg),
  or a score scale w a cutoff (ECOG 0-1, Karnofsky >= 70, ASA I-III, NYHA class III-IV, grade >= 2).
  NOT numeric: a time window alone (within 4 weeks), cancer stage (stage II, T1-T3, N0-N2), numbers in names (CTCAE v5.0, 21-gene assay)
- "demographic": who the person is: age (incl adult, child), sex, pregnancy, breastfeeding, menopausal status,
  childbearing potential, relationship status (married, partner), family relationship (relative, parent).
  NOT demographic: weight, BMI, diseases, disabilities, cancer stage
- "administrative": about taking part in the trial, not health: consent, legal guardian, language, visits, appointments,
  referrals, other trial participation, where the patient lives or gets care, the investigator's opinion on whether they can take part or comply.
  NOT administrative: a doctor's opinion about the patient's health
judge only the words of the criterion - exclusion criteria are not negation unless a negating word is there

items: one per separate check, at most 6
- concept: what is being checked, short
- negated: true only if a negating word negates it, else false
- threshold: number cutoff or range as written, else null
- time_window: time limit as written, else null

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
criterion: History of stroke or prior treatment with anthracyclines
{"types": ["temporal"], "items": [
 {"concept": "stroke", "negated": false, "threshold": null, "time_window": null},
 {"concept": "anthracycline treatment", "negated": false, "threshold": null, "time_window": null}]}

example 5:
criterion: Inability to swallow tablets; HER2-negative disease; active hepatitis B
{"types": ["negation"], "items": [
 {"concept": "swallow tablets", "negated": true, "threshold": null, "time_window": null},
 {"concept": "HER2-negative disease", "negated": false, "threshold": null, "time_window": null},
 {"concept": "active hepatitis B", "negated": false, "threshold": null, "time_window": null}]}

example 6:
criterion: Participation in another interventional study within 30 days
{"types": ["administrative", "temporal"], "items": [
 {"concept": "another interventional study", "negated": false, "threshold": null, "time_window": "within 30 days"}]}

example 7:
criterion: Any condition that the investigator believes would keep the patient from completing study visits
{"types": ["administrative"], "items": [
 {"concept": "investigator believes patient can't complete visits", "negated": false, "threshold": null, "time_window": null}]}

example 8:
criterion: Body mass index below 35 kg/m2, Karnofsky score of at least 70, and platelets >= 100,000/mm3
{"types": ["numeric"], "items": [
 {"concept": "body mass index", "negated": false, "threshold": "< 35 kg/m2", "time_window": null},
 {"concept": "Karnofsky score", "negated": false, "threshold": ">= 70", "time_window": null},
 {"concept": "platelets", "negated": false, "threshold": ">= 100,000/mm3", "time_window": null}]}

example 9:
criterion: Postmenopausal women who are not breastfeeding
{"types": ["demographic", "negation"], "items": [
 {"concept": "postmenopausal", "negated": false, "threshold": null, "time_window": null},
 {"concept": "breastfeeding", "negated": true, "threshold": null, "time_window": null}]}

example 10:
criterion: Newly diagnosed stage II breast cancer; currently receiving tamoxifen
{"types": ["temporal"], "items": [
 {"concept": "newly diagnosed stage II breast cancer", "negated": false, "threshold": null, "time_window": null},
 {"concept": "receiving tamoxifen", "negated": false, "threshold": null, "time_window": null}]}

example 11:
criterion: Diagnosed with lupus; unwilling to use effective contraception
{"types": ["negation"], "items": [
 {"concept": "lupus", "negated": false, "threshold": null, "time_window": null},
 {"concept": "use effective contraception", "negated": true, "threshold": null, "time_window": null}]}

example 12:
criterion: Married or living with a partner; lives close enough to the clinic to attend weekly visits
{"types": ["demographic", "administrative"], "items": [
 {"concept": "married or living with partner", "negated": false, "threshold": null, "time_window": null},
 {"concept": "lives close enough to attend weekly visits", "negated": false, "threshold": null, "time_window": null}]}

example 13:
criterion: Never diagnosed with glaucoma; adequate kidney function in the treating physician's opinion
{"types": ["negation", "temporal"], "items": [
 {"concept": "glaucoma", "negated": true, "threshold": null, "time_window": null},
 {"concept": "adequate kidney function", "negated": false, "threshold": null, "time_window": null}]}
"""
