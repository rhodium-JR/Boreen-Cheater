"""OpenAI-powered candidate generation for Boreen."""

import json
import math
import os
import re

from dotenv import load_dotenv
from openai import OpenAI


class InputTokenBudgetExceeded(RuntimeError):
    """Raised before sending a request whose conservative input estimate is too high."""


def conservative_input_token_estimate(text: str) -> int:
    """Estimate request input tokens without downloading a model tokenizer.

    Word/punctuation splitting intentionally overcounts ordinary BPE pieces;
    a 0.75 calibration factor is followed by 64 tokens of framing/schema
    headroom. Local saved usage showed the uncalibrated split to be about 2x
    actual input. This is a conservative preflight guard, not billing usage.
    """
    pieces = re.findall(r"[A-Za-z0-9]+|[^\sA-Za-z0-9]", text)
    base = sum(max(1, math.ceil(len(piece.encode("utf-8")) / 3.5)) for piece in pieces)
    return math.ceil(base * 0.75) + 64


def get_client(max_retries: int | None = None, timeout: float | None = None) -> OpenAI:
    """Create an OpenAI client using the local environment key."""
    # Load private settings from the local .env file.
    load_dotenv()

    # Read the API key without exposing it.
    api_key = os.getenv("OPENAI_API_KEY")

    # Stop clearly when the key is missing.
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is missing. Add it to your .env file.")

    # Return an authenticated OpenAI client.
    options = {"api_key": api_key}
    if max_retries is not None:
        options["max_retries"] = max_retries
    if timeout is not None:
        options["timeout"] = timeout
    return OpenAI(**options)


def generate_candidates(
    question: str,
    rule: str,
    region: str = "England",
    count: int = 3,
    reasoning_effort: str = "low",
    additional_evidence: str = "",
    experimental_prompt: bool = False,
    return_metadata: bool = False,
    model: str = "gpt-6-luna",
    max_output_tokens: int = 500,
    structured_output: bool = False,
    max_input_tokens: int | None = None,
    api_max_retries: int | None = None,
    api_timeout_seconds: float | None = None,
    enhanced_pool: bool = False,
) -> list[dict[str, str]] | dict:
    """Generate concise answers, prioritising rarity without sacrificing validity."""
    # Explain the game and regional answer strategy.
    prompt = f"""
You are an expert answer strategist for Boreen, a regional daily trivia game.

Generate exactly {count} distinct answer candidates for this question.

Region: {region}
Question: {question}
Rule: {rule or "No additional rule supplied"}

Your main objective:
Find answers that are very likely to be accepted but that relatively few
players in this region are likely to submit. Prioritise rarity more strongly
than a conventional trivia assistant would, because ordinary correct answers
usually earn only middling scores.

Think broadly before selecting:
- Quickly consider 15-20 different possible answers internally, without lengthy reasoning.
- Deliberately search for the weird, overlooked and low-frequency corners of the category.
- Consider niche characters, minor historical figures, regional names, archaic terms,
  specialist objects, supporting characters, one-hit examples and less-famous variants.
- Explore different subcategories rather than producing three synonyms or famous examples.
- Ask: what is a valid answer that an average player is unlikely to think of?
- Prefer a surprising, specific answer over a broad or canonical one when validity is strong.
- Avoid answers that are obscure only because they are dubious, obscurely phrased or incorrect.
- Do not show the brainstorm or discarded candidates.
- Keep the analysis efficient; do not write lengthy internal evaluations.

Evaluate the possibilities:
- Estimate whether each answer is likely to fit the exact wording and rule.
- Prefer answers with high factual confidence and a credible chance of being
  on a curated trivia answer list.
- Estimate how likely an average player from the specified region is to submit it.
- Strongly favour less obvious answers when their validity remains convincing.
- Avoid answers that are merely obscure, dubious, disputed or technically
  correct but unlikely to appear on a curated list.
- Do not default to the first famous or most familiar examples.
- Avoid giving three answers that are essentially the same idea.

Regional awareness:
- Interpret references, spelling, terminology and cultural knowledge in the
  context of {region}.
- Prefer region-relevant answers where the question calls for them.
- Do not force a regional connection when the question is general.

Answer formatting:
- Keep answers as short as possible: usually one word.
- Use two words only when genuinely needed, such as a full name or established term.
- Give the core answer, not a description.
- Do not add articles, quantities or unnecessary qualifiers.
- For example, use 'Cufflinks', not 'A pair of cufflinks'.
- Use 'Torch', not 'Miniature torch', unless the question requires it.
- Preserve essential parts of proper names and established multi-word terms.
- The answer field must contain only the exact concise answer to type into Boreen.

Ranking:
- Rank the strongest rarity-and-validity balance first.
- Candidate 1 should be the strangest answer that still has strong validity.
- Candidate 2 should explore a different niche or subcategory, not a synonym.
- Candidate 3 should be the safest high-confidence fallback, but still not the obvious default.
- At least two candidates should be genuinely unusual rather than merely moderately uncommon.
- Do not sacrifice answer validity just to maximise obscurity.

Never:
- Invent words, facts, people, places, products or entities.
- Add explanations, evidence, labels, prefixes or category descriptions
  to the answer field.
- Add parentheses, brackets, quotation marks or clarifying text.
- Claim to know Boreen's private accepted-answer list or actual player statistics.
- Treat estimated popularity as measured data.

Return only valid JSON with this exact structure:
{{
  "candidates": [
    {{
      "answer": "Exact concise answer only",
      "reason": "Short reason it fits and why it may be less obvious",
      "popularity": "low, medium, or high",
      "validity_confidence": "low, medium, or high"
    }}
  ]
}}

Popularity is an informed estimate, not measured Boreen data. Keep reasons brief.
Prioritise a fast, decisive answer over exhaustive analysis.
"""

    if enhanced_pool:
        prompt = prompt.replace(
            "Quickly consider 15-20 different possible answers internally, without lengthy reasoning.",
            "Internally consider approximately 20-30 different possible answers, without lengthy reasoning.",
        ).replace(
            "Explore different subcategories rather than producing three synonyms or famous examples.",
            "Explore different interpretations and subcategories; avoid ten closely related variants of one answer.",
        )
        prompt = prompt.replace("""Ranking:
- Rank the strongest rarity-and-validity balance first.
- Candidate 1 should be the strangest answer that still has strong validity.
- Candidate 2 should explore a different niche or subcategory, not a synonym.
- Candidate 3 should be the safest high-confidence fallback, but still not the obvious default.
- At least two candidates should be genuinely unusual rather than merely moderately uncommon.
- Do not sacrifice answer validity just to maximise obscurity.""", """Provisional ranking:
- Rank all ten candidates by the strongest credible balance of validity and low expected popularity.
- Put unexpected but genuinely valid answers ahead of famous, obvious or frequently recalled examples.
- Keep candidates diverse across interpretations and subcategories.
- Do not sacrifice answer validity just to maximise obscurity.""")

    # Optional benchmark-only additions; defaults preserve the original prompt.
    if experimental_prompt:
        prompt += """
Experimental selection guidance:
- First identify the answer type and interpret the acceptance rule literally.
- Prioritise likely acceptance before rarity; use rarity only to break validity ties.
- Consider the question type and its acceptance rule; explore unexpected valid associations.
- For finite answer sets, look beyond the best-known members.
- Keep the three candidates in different valid subcategories when possible.
- Do not infer that a historical answer is accepted in a different context.
- Rank by expected score and acceptance likelihood, keeping answers concise.
"""
    if additional_evidence:
        prompt += "\n" + additional_evidence + "\nTreat historical examples as evidence, not guarantees.\n"

    # Request a JSON-formatted candidate list.
    request = dict(
        model=model,
        input=prompt,
        reasoning={"effort": reasoning_effort},
        max_output_tokens=max_output_tokens,
    )
    if structured_output:
        request["text"] = {"format": {"type": "json_schema", "name": "boreen_candidates",
            "strict": True, "schema": {"type": "object", "additionalProperties": False,
                "properties": {"candidates": {"type": "array",
                    "items": {"type": "object", "additionalProperties": False,
                        "properties": {"answer": {"type": "string"}, "reason": {"type": "string"},
                            "popularity": {"type": "string", "enum": ["low", "medium", "high"]},
                            "validity_confidence": {"type": "string", "enum": ["low", "medium", "high"]}},
                        "required": ["answer", "reason", "popularity", "validity_confidence"]}}},
                "required": ["candidates"]}}}
    if max_input_tokens is not None:
        schema_text = json.dumps(request.get("text", {}), ensure_ascii=False)
        estimated_input_tokens = conservative_input_token_estimate(prompt + "\n" + schema_text)
        if estimated_input_tokens > max_input_tokens:
            raise InputTokenBudgetExceeded(
                f"Conservative input estimate {estimated_input_tokens} exceeds the {max_input_tokens}-token budget; no API request was sent."
            )
    else:
        estimated_input_tokens = None
    client_options = {}
    if api_max_retries is not None:
        client_options["max_retries"] = api_max_retries
    if api_timeout_seconds is not None:
        client_options["timeout"] = api_timeout_seconds
    client = get_client(**client_options)
    response = client.responses.create(**request)

    # Parse the model's structured text response.
    status = getattr(response, "status", None)
    if status and status != "completed":
        details = getattr(response, "incomplete_details", None)
        raise RuntimeError(f"AI response did not complete (status={status}, details={details!r}).")
    refusals = [getattr(item, "refusal", None) for item in (getattr(response, "output", None) or [])]
    if any(refusals):
        raise RuntimeError("AI response was refused.")
    try:
        result = json.loads(response.output_text)
    except json.JSONDecodeError as error:
        raise RuntimeError(
            f"The AI response was not valid JSON (status={status or 'unknown'}, "
            f"output_chars={len(getattr(response, 'output_text', '') or '')}). Please try again."
        ) from error

    # Extract the candidate list.
    candidates = result.get("candidates", [])

    # Validate the number of returned candidates.
    if not isinstance(candidates, list) or len(candidates) != count or any(
        not isinstance(item, dict) or not isinstance(item.get("answer"), str) or not item["answer"].strip()
        or (structured_output and (not isinstance(item.get("reason"), str)
            or item.get("popularity") not in {"low", "medium", "high"}
            or item.get("validity_confidence") not in {"low", "medium", "high"}))
        for item in candidates
    ):
        raise RuntimeError(
            f"Expected {count} candidates with non-empty answer strings but received an invalid candidate list."
        )

    # Return the ranked candidates.
    if return_metadata:
        usage = getattr(response, "usage", None)
        return {"candidates": candidates,
                "input_tokens": getattr(usage, "input_tokens", None),
                "output_tokens": getattr(usage, "output_tokens", None),
                "estimated_input_tokens": estimated_input_tokens}
    return candidates


def evaluate_candidate_pool(question: str, rule: str, region: str, candidates: list[dict], *,
                            evaluation_timeout_seconds: float, max_input_tokens: int = 2500,
                            max_output_tokens: int = 500) -> dict:
    """Independently rank three candidates from a generated pool using Structured Outputs."""
    prompt = f"""You are an independent Boreen answer evaluator. Assess each candidate separately.

Region: {region}
Question: {question}
Acceptance rule: {rule or 'No additional rule supplied'}
Candidate pool, in its provisional order (positions are one-based):
{json.dumps(candidates, ensure_ascii=False)}

Reject candidates that do not genuinely satisfy the question and rule. Identify misleading interpretations and factual errors. Estimate which valid answers ordinary players in this region are least likely to recall. Distinguish genuinely obscure answers from answers made unusual only by wording. Prefer rare, credible answers over obvious safe answers. Incorrect submissions carry no scoring penalty if time remains, but the first accepted answer is permanent.

Return exactly three distinct position numbers from the supplied pool, in final submission order. Position one must be the strongest credible opportunity for a very high score; position two must be a different rare possibility; position three should be a more reliable fallback without unnecessarily choosing an obvious answer. Never invent or rewrite candidates. Return only the required JSON object."""
    schema = {"type": "object", "additionalProperties": False,
              "properties": {"selected_positions": {"type": "array", "items": {"type": "integer"},
                              "minItems": 3, "maxItems": 3}},
              "required": ["selected_positions"]}
    output_format = {"type": "json_schema", "name": "boreen_candidate_selection", "strict": True, "schema": schema}
    request = {"model": "gpt-6-luna", "input": prompt, "reasoning": {"effort": "low"},
               "max_output_tokens": max_output_tokens, "text": {"format": output_format}}
    estimated = conservative_input_token_estimate(prompt + json.dumps(request["text"], ensure_ascii=False))
    if estimated > max_input_tokens:
        raise InputTokenBudgetExceeded(
            f"Conservative evaluator input estimate {estimated} exceeds the {max_input_tokens}-token budget; no API request was sent."
        )
    client = get_client(max_retries=0, timeout=evaluation_timeout_seconds)
    response = client.responses.create(**request)
    status = getattr(response, "status", None)
    if status and status != "completed":
        raise RuntimeError(f"Candidate evaluation did not complete (status={status}).")
    if any(getattr(item, "refusal", None) for item in (getattr(response, "output", None) or [])):
        raise RuntimeError("Candidate evaluation was refused.")
    try:
        result = json.loads(response.output_text)
    except (json.JSONDecodeError, TypeError) as error:
        raise RuntimeError("Candidate evaluation did not return valid structured JSON.") from error
    positions = result.get("selected_positions") if isinstance(result, dict) else None
    if (not isinstance(positions, list) or len(positions) != 3
            or any(type(position) is not int or position < 1 or position > len(candidates) for position in positions)
            or len(set(positions)) != 3):
        raise RuntimeError("Candidate evaluation returned invalid or duplicate pool positions.")
    usage = getattr(response, "usage", None)
    return {"selected_positions": positions, "input_tokens": getattr(usage, "input_tokens", None),
            "output_tokens": getattr(usage, "output_tokens", None), "estimated_input_tokens": estimated}
