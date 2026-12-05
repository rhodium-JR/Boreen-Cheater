"""OpenAI-powered Boreen answer generation."""

import os

from dotenv import load_dotenv
from openai import OpenAI


def get_client() -> OpenAI:
    """Create an OpenAI client using the local environment key."""
    load_dotenv()
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is missing. Add it to your .env file.")
    return OpenAI(api_key=api_key)


def suggest_answer(question: str, rule: str, category: str = "") -> str:
    """Return one plausible, less-common answer for a Boreen question."""
    client = get_client()
    prompt = (
        "You are helping with a Boreen general-knowledge word game. "
        "Suggest one plausible, specific answer that obeys the supplied rule. "
        "Prefer a less-obvious answer, but do not invent facts or claim certainty. "
        "Return only the answer text.\n\n"
        f"Category: {category or 'Not supplied'}\n"
        f"Question: {question}\n"
        f"Rule: {rule}"
    )
    response = client.responses.create(
        model="gpt-5-mini",
        input=prompt,
    )
    return response.output_text.strip()
