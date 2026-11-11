# rag_filters.py - demographic pre-filter for the RAG search, from the qwen criterion tags
# (llm_criteria, from ingester/llm_parse.py): trials whose age or pregnancy criteria the
# patient clearly fails are left out of the vector search entirely.
# the rule: only act on what's certain. a missing patient value, a criterion the tags
# don't cover, or a threshold that doesn't parse -> the trial / criterion stays in. a wrongly
# removed trial can never be found again by the later steps, a wrongly kept one just gets
# judged by gemini.
# no sex or menopause filter: tags say what a criterion mentions, not how it's conditioned -
# "male subjects must agree to use contraception" tags as male sex, "negative pregnancy test in
# premenopausal patients" as premenopausal. on the validation set (2026-11-10) those rules
# wrongly removed 7 expected trials; age + pregnancy removed none
import os
import re

# which tagging run to read: the fine-tuned qwen 1.5b w the v4 prompt (see ingester/llm_parse.py)
TAG_MODEL = os.environ.get("TAG_MODEL", "Qwen/Qwen2.5-1.5B-Instruct+lora_n1500")
TAG_VERSION = os.environ.get("TAG_VERSION", "v4")

AGE_CONCEPT = re.compile(r"\bage\b|\baged\b")
PREGNANCY = re.compile(r"pregnan", re.IGNORECASE)
# items that can sit in a plain age criterion ("Women aged 18-75", "Adults >= 18 years")
AGE_ONLY_CONCEPT = re.compile(r"^(age|aged|adults?|female|female sex|females|women|woman|"
                              r"female (patients?|participants?|subjects?))$")
# age as one option or a sub-condition, not a requirement: "... at least 55 years OR ...",
# "18-45 (only for the fertility cohort)", "if over 70" -> not a filter
CONDITIONAL = re.compile(r"\bor\b|\bonly\b|\bif\b|\bunless\b|\bexcept\b|defined|cohort|group|\barm\b|"
                         r"\bpart\b|risk factor|following", re.IGNORECASE)
# "or" inside an age phrase isn't an alternative: "18 years or older", "65 or above"
AGE_PHRASE_OR = re.compile(r"\bor (older|over|above|greater|more|younger|under|less|below)\b", re.IGNORECASE)


# ---------- patient ----------

def patient_facts(p):
    # the patient values the filter checks; None = unknown -> no filtering on it
    age = p.get("age")
    preg = (p.get("pregnancy_contraception_status") or "").lower()
    return {
        "age": age if isinstance(age, (int, float)) and not isinstance(age, bool) else None,
        "pregnant": bool(re.search(r"\bpregnant\b", preg))
                    and not re.search(r"\bnot pregnant|non-?pregnant|negative", preg),
    }


# ---------- criteria ----------

# word forms -> symbols, longest first ("greater than or equal to" before "greater than")
WORD_OPS = [("greater than or equal to", ">="), ("less than or equal to", "<="),
            ("no older than", "<="), ("not older than", "<="), ("no younger than", ">="),
            ("not younger than", ">="), ("greater than", ">"), ("less than", "<"),
            ("above", ">"), ("below", "<")]


def parse_age_range(threshold):
    # "18-75 years" -> (18, 75), ">= 18" -> (18, 200), "under 65" -> (0, 65), else None.
    # bounds count as inclusive, so "> 18" lets an 18-year-old through - lenient on purpose
    if not threshold:
        return None
    s = threshold.lower().replace("≥", ">=").replace("≤", "<=").replace("–", "-").replace("—", "-")
    for words, op in WORD_OPS:
        s = s.replace(words, op)
    if re.search(r"month|week|day", s):
        return None
    m = re.search(r"(\d{1,3})\s*(?:years?)?\s*(?:-|to|and)\s*(\d{1,3})", s)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        return (lo, hi) if lo <= hi <= 120 else None
    lo = re.search(r"(?:>=|>|at least|older than|over|minimum of)\s*(\d{1,3})", s) or \
        re.search(r"(\d{1,3})\s*(?:years?)?\s*(?:old\s*)?(?:or older|or over|and older|and over|or above|\+)", s)
    hi = re.search(r"(?:<=|<|at most|younger than|under|up to|maximum of)\s*(\d{1,3})", s) or \
        re.search(r"(\d{1,3})\s*(?:years?)?\s*(?:old\s*)?(?:or younger|or less|and younger|or under)", s)
    if not lo and not hi:
        return None
    lo, hi = int(lo.group(1)) if lo else 0, int(hi.group(1)) if hi else 200
    return (lo, hi) if lo <= hi and lo <= 120 else None


def criterion_rules(section, text, items):
    # one tagged criterion -> the checks it implies, e.g. [("age", 18, 75)]
    rules = []
    # age is enforced only when the criterion is a plain age requirement: every item is age
    # (or "women" / "adults"), and nothing makes it conditional
    plain_age = (not CONDITIONAL.search(AGE_PHRASE_OR.sub("", text)) and
                 all(AGE_ONLY_CONCEPT.match((i.get("concept") or "").strip().lower()) for i in items or []))
    for item in items or []:
        concept = (item.get("concept") or "").strip().lower()
        negated = bool(item.get("negated"))
        if PREGNANCY.search(concept):
            # exclusion "pregnant" or inclusion "not pregnant" -> a pregnant patient is out
            if (section == "exclusion") != negated:
                rules.append(("not_pregnant",))
            continue
        if negated or not plain_age or not AGE_CONCEPT.search(concept):
            continue
        if section == "inclusion":
            age = parse_age_range(item.get("threshold"))
            if age:
                rules.append(("age", *age))
        elif section == "exclusion":
            age = parse_age_range(item.get("threshold"))
            # an exclusion range that covers normal adult ages ("exclusion: age >= 18") is an
            # inclusion criterion filed under the wrong section by the splitter - taken
            # literally it would rule out every adult, so it's ignored
            if age and not (age[0] <= 21 and age[1] >= 100):
                rules.append(("age_excluded", *age))
    return rules


def violation(rule, facts):
    # reason the patient fails this rule, or None (passes, or the value is unknown)
    kind = rule[0]
    if kind == "age" and facts["age"] is not None:
        lo, hi = rule[1], rule[2]
        if not lo <= facts["age"] <= hi:
            return f"age {facts['age']} outside required {lo}-{hi if hi < 200 else ''}".rstrip("-")
    elif kind == "age_excluded" and facts["age"] is not None:
        lo, hi = rule[1], rule[2]
        # strictly inside, the mirror of inclusion's leniency: "> 75" doesn't exclude a 75-year-old
        if lo < facts["age"] < hi:
            return f"age {facts['age']} in an excluded age range"
    elif kind == "not_pregnant" and facts["pregnant"]:
        return "excludes pregnant patients"
    return None


def excluded_trials(rows, facts):
    # rows: tagged demographic criteria {nct_id, section, text, items} -> {nct_id: reason}
    out = {}
    for r in rows:
        if r["nct_id"] in out:
            continue
        for rule in criterion_rules(r["section"], r["text"], r["items"]):
            reason = violation(rule, facts)
            if reason:
                out[r["nct_id"]] = reason
                break
    return out


def demographic_rows(conn):
    # every criterion the tagger marked demographic (age, pregnancy, sex, ...) w its
    # parsed items. l.text = c.text skips tags that are stale (criterion text changed since)
    return conn.execute(
        """
        select c.nct_id, c.section, c.text, l.items from criteria c
        join llm_criteria l on l.criterion_id = c.criterion_id and l.text = c.text
            and l.model = %s and l.prompt_version = %s and l.valid_json
        where l.types && array['demographic']::text[]
        """,
        (TAG_MODEL, TAG_VERSION),
    ).fetchall()
