import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from classify_criteria import classify  # noqa: E402


def test_age_not_tagged_temporal():
    # bug: the generic "N years/months" pattern matched age ranges too, not
    # just real durations - "18-65 years of age" is an age, not a time window
    tags = classify("18-65 years of age")
    assert "temporal" not in tags
    assert "numeric" in tags
    assert "demographic" in tags


def test_real_duration_still_tagged_temporal():
    # confirms removing the bare "N years" pattern didn't lose real durations -
    # these all still match via within/after/before/last, independent of it
    assert "temporal" in classify("treatment within 6 months")
    assert "temporal" in classify("at least 7 months after the last dose")
    assert "temporal" in classify("surgery within 4 weeks before enrollment")


def test_not_limited_to_is_not_negation():
    # bug: boilerplate "including but not limited to" falsely tagged negation
    tags = classify("including but not limited to the following")
    assert "negation" not in tags


def test_real_negation_still_tagged():
    # confirms the "not limited to" exception doesn't swallow real negations
    assert "negation" in classify("patient has not fully recovered")
    assert "negation" in classify("no active infection")
    assert "negation" in classify("not menopausal")
