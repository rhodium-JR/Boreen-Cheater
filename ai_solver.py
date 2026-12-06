"""OpenAI-powered candidate generation for Boreen."""

import json
import os

from dotenv import load_dotenv
from openai import OpenAI


def get_client() -> OpenAI:
    """Create an OpenAI client using the local environment key."""
    # Load private settings from the local .env file.
    load_dotenv()

    # Read the API key without exposing it.
    api_key = os.getenv("OPENAI_API_KEY")

    # Stop clearly when the key is missing.
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is missing. Add it to your .env file.")

    # Return an authenticated OpenAI client.
    return OpenAI(api_key=api_key)


def generate_candidates(
    question: str,
    rule: str,
    category: str = "",
    count: int = 3,
) -> list[dict[str, str]]:
    """Generate ranked, plausible answers with estimated popularity."""
    # Create the OpenAI client.
    client = get_client()

    # Explain the game and candidate-ranking objective.
    prompt = f"""
You are generating candidate answers for Boreen, a UK daily trivia game.

Generate exactly {count} distinct answer candidates for this question.

Category: {category or "Not supplied"}
Question: {question}
Rule: {rule or "No additional rule supplied"}

Answer formatting (very important):
- Keep answers as short as possible: usually one word.
- Use two words only when genuinely needed, such as a person's or place's full name.
- Give the core answer, not a description of the answer.
- Do not add articles, quantities or unnecessary qualifiers.
- Avoid descriptive modifiers unless they are essential to identify the answer.
- For example, use 'Cufflinks', not 'A pair of cufflinks'.
- Use 'Torch', not 'Miniature torch', unless the question specifically requires it.
- Do not add introductory wording such as 'a type of' or 'the name of'.
- Return the shortest natural form likely to match a trivia answer list.
- Preserve essential parts of proper names and established multi-word terms.

Ranking objective:
- Rank the best candidates first.
- Put the least obvious plausible answer first.
- Prefer specific answers that are likely valid, but keep their wording concise.
- Avoid common, obvious answers unless they are the only credible options.
- Avoid answers that are obscure merely for the sake of obscurity.
- Do not invent words, facts, menu items or entities.
- Avoid synonyms and near-duplicates.
- Consider whether a typical UK player might think of the answer.
- The answer field must contain only the exact short answer to type into Boreen.
- Never add explanations, evidence, labels, prefixes or category descriptions.
- Never add parentheses, brackets, quotation marks or clarifying text.
- For a place question, return only the place name, e.g. 'Colchester'.
- Boreen's accepted-answer list and actual popularity data are unknown.
- Do not claim that any answer is accepted or truly rare.

Return only valid JSON with this exact structure:
{{
  "candidates": [
    {{
      "answer": "Exact concise answer only",
      "reason": "Why it fits the question and rule",
      "popularity": "low, medium, or high",
      "validity_confidence": "low, medium, or high"
    }}
  ]
}}

Popularity is an estimate of how commonly players might submit the answer,
not a measured Boreen statistic. Order candidates from the best balance of rarity and validity
to the safest fallback. Keep each answer and reason very short.
"""

    # Request a JSON-formatted candidate list.
    response = client.responses.create(
        model="gpt-5-mini",
        input=prompt,
    )

    # Parse the model's structured text response.
    try:
        result = json.loads(response.output_text)
    except json.JSONDecodeError as error:
        raise RuntimeError(
            "The AI response was not valid JSON. Please try again."
        ) from error

    # Extract the candidate list.
    candidates = result.get("candidates", [])

    # Validate the number of returned candidates.
    if len(candidates) != count:
        raise RuntimeError(
            f"Expected {count} candidates but received {len(candidates)}."
        )

    # Return the ranked candidates.
    return candidates
