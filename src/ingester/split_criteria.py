import re
import sys

from fetch_trials import fetch_trial_by_id, fetch_trials

# match "[qualifier] inclusion/exclusion criteria"
SECTION_HEADER = re.compile(r"(?:key|general)?\s*(inclusion|exclusion)\s+criteria:?", re.IGNORECASE)

# match a bullet marker at start of a line: "* ", "- ", "• ", "1. ", "1) "
BULLET = re.compile(r"^(\*|-|•|\d+[.)])\s+")

# find a new numbered item embedded mid-line, e.g. "...msec; 7. Female patients..."
# FROM trial NCT06234137
EMBEDDED_ITEM = re.compile(r";\s*(\d+)\.\s+")

# CT.gov stores criteria text in markdown
# we want plain character back (w/o escaped chars): \> -> >, \- -> -, \. -> . etc.
ESCAPED_CHAR = re.compile(r"\\([\\`*_{}\[\]()#+\-.!<>^=~|])")


def unescape(text):
    return ESCAPED_CHAR.sub(r"\1", text)


def split_criteria(eligibility_text):
    """Turn one trial's raw eligibilityCriteria text into a list of
    {"section": "inclusion" | "exclusion", "text": "..."} dicts, one per criterion.

    - only an unindented bullet starts a new criterion (indented/nested bullet or
    any non-bullet line merges into prev criterion's text) so a nested sub-list
    like "tumour sites: [a, b, c]" stays as one criterion not 4 separate ones
    - a header only counts if the phrase is the very start of a line's content
    (bullet marker stripped first if present) - "* no exclusion criteria" or
    "...meets any exclusion criteria or...inclusion criteria" don't count, since
    real text comes before the phrase there; "* INCLUSION CRITERIA:" does count,
    since nothing comes before it (header written as its own bullet)
    """
    criteria = []
    section = "unspecified"

    for raw_line in eligibility_text.split("\n"):
        indent = len(raw_line) - len(raw_line.lstrip())  # measure before stripping
        line = raw_line.strip()
        if not line:
            continue
        line = unescape(line)

        bullet_match = BULLET.match(line)
        content = line[bullet_match.end():].strip() if bullet_match else line

        header_match = SECTION_HEADER.match(content)  # anchored: must start at position 0
        if header_match:
            section = header_match.group(1).lower()
            content = content[header_match.end():].strip()
            if not content:
                continue
            # what's left might itself start with a bullet, e.g. "• ages <18..."
            bullet_match = BULLET.match(content)
            content = content[bullet_match.end():].strip() if bullet_match else content

        if bullet_match and indent == 0:
            # a new, top-level criterion
            criteria.append({"section": section, "text": content})
        elif criteria and criteria[-1]["section"] == section:
            # an indented (nested) bullet, or a wrapped continuation line --
            # but it might have more than one real criterion crammed into it
            # with no line breaks at all (e.g. "...msec; 7. female patients...")
            pieces = EMBEDDED_ITEM.split(content)
            criteria[-1]["text"] += " " + pieces[0]  # first piece is a real continuation
            for i in range(2, len(pieces), 2):  # pieces[1], pieces[3]... are the item numbers
                criteria.append({"section": section, "text": pieces[i]})

    return criteria


if __name__ == "__main__":
    if len(sys.argv) > 1:
        trial = fetch_trial_by_id(sys.argv[1])
    else:
        trials = fetch_trials("breast cancer", ["RECRUITING", "NOT_YET_RECRUITING"], max_results=5)
        trial = trials[0]

    nct_id = trial["protocolSection"]["identificationModule"]["nctId"]
    eligibility_text = trial["protocolSection"]["eligibilityModule"]["eligibilityCriteria"]

    criteria = split_criteria(eligibility_text)

    # count how many criteria have section == "inclusion" (and same for "exclusion")
    n_inclusion = sum(1 for c in criteria if c["section"] == "inclusion")
    n_exclusion = sum(1 for c in criteria if c["section"] == "exclusion")

    print(f"{nct_id}: split into {len(criteria)} criteria "
          f"({n_inclusion} inclusion, {n_exclusion} exclusion)\n")
    for c in criteria:
        print(f"[{c['section']}] {c['text']}")
