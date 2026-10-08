import re

from fetch_trials import fetch_trial_by_id
from split_criteria import split_criteria

# multi-label: criterion can match >1 category
# keyword lists, not exhaustive - starting point, expect to refine w testing
PATTERNS = {
    "negation": [
        # (?!\s+limited to) - "not" doesn't count right before "limited to", that's
        # boilerplate ("including but not limited to"), not a real negation
        r"\bno\b", r"\bnot\b(?!\s+limited\s+to)", r"\bwithout\b", r"\bnone\b",
        r"\bexcept\b", r"\bexcluding\b", r"n't\b",
    ],
    "temporal": [
        # no generic "N years/months" pattern here - too many false positives on
        # age ("18-65 years of age"). real durations already have a cue word like
        # within/before/after/since/last, which are each matched on their own below
        r"\bwithin\b", r"\bprior to\b", r"\bbefore\b", r"\bafter\b", r"\bsince\b",
        r"\bhistory of\b", r"\bprevious(ly)?\b", r"\blast\s+\d",
    ],
    "numeric": [
        r"[<>=≤≥]", r"\d+(\.\d+)?\s*(%|mg|ml|kg|years?|weeks?|months?)",
        r"\bage[ds]?\b",
    ],
    "demographic": [
        r"\b(fe)?male\b", r"\bwomen\b", r"\bmen\b", r"\bpregnant\b", r"\bmenopaus",
        r"\byears?\s+(of\s+age|old)\b",
    ],
}
COMPILED = {tag: [re.compile(p, re.IGNORECASE) for p in pats] for tag, pats in PATTERNS.items()}


def classify(text):
    return [tag for tag, pats in COMPILED.items() if any(p.search(text) for p in pats)]


if __name__ == "__main__":
    import sys

    nct_id = sys.argv[1] if len(sys.argv) > 1 else "NCT06958224"
    trial = fetch_trial_by_id(nct_id)
    text = trial["protocolSection"]["eligibilityModule"]["eligibilityCriteria"]

    for c in split_criteria(text):
        tags = classify(c["text"])
        print(f"[{c['section']}] {tags}: {c['text']}")
