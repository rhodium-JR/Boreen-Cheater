"""Conservative matching modes for comparing gameplay with archive answers."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

from archive_scraper import normalise_answer


def _key(value: str) -> str:
    value = unicodedata.normalize("NFKC", value or "").casefold()
    value = re.sub(r"\([^)]*\)|\[[^]]*\]", " ", value)
    value = re.sub(r"[^\w\s]", " ", value, flags=re.UNICODE)
    value = re.sub(r"\b(a|an|the)\b", " ", value)
    return " ".join(value.split())


def _singular_key(value: str) -> str:
    """Handle only plain English terminal s/es plurals, avoiding common traps."""
    words = _key(value).split()
    if not words:
        return ""
    last = words[-1]
    if len(last) > 4 and last.endswith("ies"):
        words[-1] = last[:-3] + "y"
    elif len(last) > 4 and last.endswith(("ches", "shes", "xes", "zes")):
        words[-1] = last[:-2]
    elif len(last) > 3 and last.endswith("s") and not last.endswith(("ss", "us", "is")):
        words[-1] = last[:-1]
    return " ".join(words)


def match_answer(answer: str, accepted: dict[str, int], mode: str = "strict") -> dict:
    """Match one candidate; approximate mode is diagnostic and never awards.

    ``accepted`` maps the archive's existing NFKC/casefold key to score.
    Validated rules cover punctuation, articles, bracketed clarifiers and
    conservative English plural variants. Ambiguous text remains unmatched.
    """
    strict = normalise_answer(answer)
    if strict in accepted:
        return {"score": accepted[strict], "matched": strict, "mode": "strict"}
    if mode == "strict":
        return {"score": 0, "matched": None, "mode": "strict"}
    if mode == "validated":
        key = _key(answer)
        for candidate, score in accepted.items():
            if key == _key(candidate) or _singular_key(key) == _singular_key(candidate):
                return {"score": score, "matched": candidate, "mode": "validated"}
        return {"score": 0, "matched": None, "mode": "validated"}
    if mode == "diagnostic":
        key = _key(answer)
        closest = max(accepted, key=lambda candidate: SequenceMatcher(None, key, _key(candidate)).ratio(), default=None)
        similarity = SequenceMatcher(None, key, _key(closest)).ratio() if closest else 0.0
        return {"score": 0, "matched": closest if similarity >= 0.65 else None,
                "similarity": similarity, "mode": "diagnostic"}
    raise ValueError(f"Unknown matching mode: {mode}")
