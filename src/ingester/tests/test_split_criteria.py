import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from split_criteria import split_criteria, unescape  # noqa: E402


def test_unescape():
    assert unescape(r"Age \>18 years") == "Age >18 years"
    assert unescape(r"1\. criterion") == "1. criterion"


def test_basic_inclusion_exclusion_split():
    text = """Inclusion Criteria:
* Age > 18
* Confirmed diagnosis

Exclusion Criteria:
* Prior chemotherapy
"""
    result = split_criteria(text)
    assert len(result) == 3
    assert result[0] == {"section": "inclusion", "text": "Age > 18"}
    assert result[2] == {"section": "exclusion", "text": "Prior chemotherapy"}


def test_header_with_no_colon():
    # some real trials write "Inclusion Criteria" standalone, no colon
    text = """Inclusion Criteria
* age > 18

Exclusion Criteria
* prior chemo
"""
    result = split_criteria(text)
    assert len(result) == 2
    assert result[0]["section"] == "inclusion"
    assert result[1]["section"] == "exclusion"


def test_bullet_mentioning_exclusion_criteria_is_not_a_header():
    # bug (NCT06800612): "* no exclusion criteria" is a real bullet whose own
    # TEXT contains the phrase "exclusion criteria" - this used to be wrongly
    # read as a new section header, truncating the bullet down to just "no"
    text = """Inclusion Criteria:
* Age > 18

Exclusion Criteria:
* no exclusion criteria
"""
    result = split_criteria(text)
    assert len(result) == 2
    assert result[1] == {"section": "exclusion", "text": "no exclusion criteria"}


def test_header_written_as_its_own_bullet():
    # bug (NCT01441089): some trials format the header itself as a bullet,
    # e.g. "* INCLUSION CRITERIA:" - this used to be skipped as ordinary bullet
    # content instead of being recognized as a header
    text = """* INCLUSION CRITERIA:
* age > 18

* EXCLUSION CRITERIA:
* prior chemo
"""
    result = split_criteria(text)
    assert len(result) == 2
    assert result[0]["section"] == "inclusion"
    assert result[1]["section"] == "exclusion"


def test_nested_bullets_merge_into_parent():
    # bug (NCT06958224): a nested sub-list used to become separate criteria,
    # losing the "any one of these" relationship to the parent bullet
    text = """Inclusion Criteria:
* tumour sites include the following:

  * site a
  * site b
* age > 18
"""
    result = split_criteria(text)
    assert len(result) == 2
    assert result[0]["text"] == "tumour sites include the following: site a site b"
    assert result[1]["text"] == "age > 18"


def test_embedded_numbered_item_mid_line():
    # bug (NCT06234137): items 6/7/8 were crammed onto one physical line with
    # no newlines - item 6's "(1)...(4)" sub-requirements use PAREN numbering
    # (should stay merged), but "7." and "8." are bare-digit numbering (should
    # become their own new criteria) - distinguishing "; (2) " from "; 7. " is
    # what EMBEDDED_ITEM in split_criteria.py is for
    text = (
        "Inclusion Criteria:\n"
        "6. organ function must meet requirements:\n"
        "(1) first sub-item; (2) second sub-item; "
        "7. a real new criterion; 8. another real new criterion.\n"
    )
    result = split_criteria(text)
    assert len(result) == 3
    assert result[0]["text"] == "organ function must meet requirements: (1) first sub-item; (2) second sub-item"
    assert result[1]["text"] == "a real new criterion"
    assert result[2]["text"] == "another real new criterion."


def test_cross_section_corruption_guard():
    # bug (NCT01441089): a stray non-bullet line right after a section switch
    # (e.g. "-N/A" with no space, which BULLET doesn't recognize since it
    # requires whitespace after the dash) used to get merged into the LAST
    # criterion of the WRONG section instead of being safely dropped
    text = """Inclusion Criteria:
* real inclusion criterion

Exclusion Criteria:
-N/A
"""
    result = split_criteria(text)
    assert len(result) == 1
    assert result[0]["text"] == "real inclusion criterion"
