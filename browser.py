"""Boreen browser interaction helpers."""

# Selectors inspected manually in Firefox Developer Tools.
START_SELECTOR = ".landing-start"
QUESTION_SELECTOR = "#q-prompt"
RULE_SELECTOR = "#q-rule"
ANSWER_SELECTOR = "#answer"
NEXT_SELECTOR = ".btn-next"
SCORE_SELECTOR = ".km-chip"


def extract_score(score_text: str) -> int:
    """Extract miles from text such as '+75 miles'."""
    cleaned = score_text.lower().replace("miles", "").replace("+", "").strip()
    return int(cleaned)
