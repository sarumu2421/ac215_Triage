import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from rag_filters import (
    criterion_rules,
    excluded_trials,
    parse_age_range,
    patient_facts,
    violation,
)


@pytest.mark.parametrize("threshold, expected", [
    ("18-75 years", (18, 75)),
    ("18 to 80 years old", (18, 80)),
    (">= 18 years", (18, 200)),
    ("≥18 years", (18, 200)),
    ("> 65 years", (65, 200)),
    ("60 years or older", (60, 200)),
    ("60+", (60, 200)),
    ("< 18 years", (0, 18)),
    ("under 65", (0, 65)),
    ("no older than 75", (0, 75)),
    ("greater than or equal to 18 years and less than or equal to 72 years", (18, 72)),
    ("greater than or equal to 18 years old and less than 75 years old", (18, 75)),
    ("6 months", None),     # not years
    ("adults", None),
    (None, None),
    ("75-18", None),        # backwards
])
def test_parse_age_range(threshold, expected):
    assert parse_age_range(threshold) == expected


def age(threshold, concept="age", negated=False):
    return {"concept": concept, "negated": negated, "threshold": threshold, "time_window": None}


# real criteria from the database (2026-11-10)
def test_plain_age_criteria_become_rules():
    assert criterion_rules("inclusion", "Age >= 70 years", [age(">= 70 years")]) == [("age", 70, 200)]
    assert criterion_rules("inclusion", "Women aged 19 to 40 years old",
                           [{"concept": "women"}, age("19 to 40 years")]) == [("age", 19, 40)]
    assert criterion_rules("exclusion", "Men and women aged > 70 years.", [age("> 70 years")]) \
        == [("age_excluded", 70, 200)]


@pytest.mark.parametrize("text, items", [
    # age as one option or a sub-condition -> no rule
    ("Have post-menopausal status, as defined by any of the following: Subjects at least 55 years of age OR ...",
     [{"concept": "post-menopausal status"}, age("at least 55 years")]),
    ("age between18 and 45 years (only for PREFER-FERTILITY)", [age("18 and 45 years")]),
    ("Weight: >= 35 kg (>= 18 years old) or >=40 kg (>= 12 and < 18 years old).",
     [{"concept": "weight", "threshold": ">= 35 kg"}, age(">= 12 and < 18 years")]),
    # other items in the criterion -> not a plain age requirement
    ("Age >= 18 with HER2-positive breast cancer", [age(">= 18"), {"concept": "HER2-positive breast cancer"}]),
    ("Not older than 75", [age("75", negated=True)]),
])
def test_conditional_age_is_not_a_rule(text, items):
    assert criterion_rules("inclusion", text, items) == []


def test_exclusion_covering_all_adults_is_ignored():
    # an inclusion criterion the splitter filed under exclusion - literal reading excludes everyone
    assert criterion_rules("exclusion", "Adults aged 18 years or older", [age("18 years or older")]) == []


def test_pregnancy_rules():
    assert criterion_rules("exclusion", "Pregnant or breastfeeding",
                           [{"concept": "pregnant"}, {"concept": "breastfeeding"}]) == [("not_pregnant",)]
    assert criterion_rules("inclusion", "Not pregnant", [{"concept": "pregnant", "negated": True}]) \
        == [("not_pregnant",)]
    # inclusion "negative pregnancy test" isn't a rule about the patient being pregnant
    assert criterion_rules("inclusion", "Negative pregnancy test", [{"concept": "negative pregnancy test"}]) == []


def test_no_sex_or_menopause_rules():
    # "male subjects must agree to contraception" isn't a male-only trial
    assert criterion_rules("inclusion", "Male subjects must agree to use contraception",
                           [{"concept": "male sex"}, {"concept": "contraception"}]) == []
    assert criterion_rules("inclusion", "Postmenopausal women", [{"concept": "postmenopausal"}]) == []


def test_patient_facts():
    assert patient_facts({"age": 54, "pregnancy_contraception_status": "pregnant at 12 weeks"}) \
        == {"age": 54, "pregnant": True}
    for status in ("not pregnant", "negative pregnancy test", "non-pregnant", None):
        assert not patient_facts({"pregnancy_contraception_status": status})["pregnant"]
    assert patient_facts({"age": "54"})["age"] is None  # only numbers


def test_violation_bounds():
    assert violation(("age", 18, 75), {"age": 75, "pregnant": False}) is None  # inclusive
    assert violation(("age", 18, 75), {"age": 76, "pregnant": False})
    assert violation(("age", 60, 200), {"age": None, "pregnant": False}) is None  # unknown -> keep
    assert violation(("age_excluded", 75, 200), {"age": 75, "pregnant": False}) is None  # "> 75" keeps 75
    assert violation(("age_excluded", 75, 200), {"age": 76, "pregnant": False})


def test_excluded_trials():
    rows = [
        {"nct_id": "A", "section": "inclusion", "text": "Age >= 70 years", "items": [age(">= 70 years")]},
        {"nct_id": "B", "section": "inclusion", "text": "Age 18-75", "items": [age("18-75")]},
        {"nct_id": "C", "section": "exclusion", "text": "Pregnancy", "items": [{"concept": "pregnancy"}]},
    ]
    assert excluded_trials(rows, {"age": 54, "pregnant": False}) == {"A": "age 54 outside required 70"}
    assert set(excluded_trials(rows, {"age": 54, "pregnant": True})) == {"A", "C"}
