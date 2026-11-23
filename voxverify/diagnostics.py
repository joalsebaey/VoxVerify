"""Descriptive error tags on raw Arabic word alignments."""
import re
from collections import Counter
from . import profiles

NEGATION = {"لا", "لم", "لن", "ليس", "ليست", "مش", "مو", "ما", "مفيش", "مب", "ماني", "مافي"}
HAMZA = str.maketrans("أإآٱؤئ", "ااااوي")


def counts(rows):
    total = Counter()
    for row in rows:
        if row["state"] != "SUCCEEDED":
            continue
        dialect = row["case"].get("dialect", "")
        words = row["result"].get("raw", {}).get("alignment", [])
        for edit in words:
            if edit["op"] == "equal":
                continue
            a, b = (edit.get(k) or "" for k in ("ref", "hyp"))
            tokens = {profiles.normalize(x, "standard") for x in (a, b)}
            if any(c.isdigit() for c in a+b):
                label = "Numbers"
            elif tokens & NEGATION:
                label = "Negation"
            elif a and b and a != b and a.translate(HAMZA) == b.translate(HAMZA):
                label = "Hamza spelling"
            elif re.search("[a-zA-Z]", a+b):
                label = "Latin-script words"
            elif len(tokens) == 1 or (a and b and profiles.normalize(a, "lenient") == profiles.normalize(b, "lenient")):
                label = "Other spelling"
            elif dialect and dialect.lower() not in ("msa", "unknown", "فصحى", "الفصحى"):
                label = "Other edits in dialect speech"
            else:
                label = "Other edits"
            total[label] += 1
    return dict(total.most_common())
