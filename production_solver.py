"""Timer-aware production wrapper for legacy and historical Boreen solving."""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import date
from pathlib import Path

import archive_database
import archive_retrieval
from ai_solver import generate_candidates

HISTORICAL_THRESHOLD = 0.18
MODEL = "gpt-6-luna"
OUTPUT_TOKENS = 1100
INPUT_TOKENS = 2500
MIN_REQUEST_SECONDS = 8.0
SUBMISSION_MARGIN_SECONDS = 3.0


def archive_is_fresh(region: str, cutoff_date: str, max_age_days: int = 7) -> bool:
    """Return whether the archive has dated successful data from the recent past."""
    path = archive_database.DB_PATH
    if not Path(path).is_file():
        return False
    try:
        with archive_database.connect() as connection:
            row = connection.execute(
                """SELECT MAX(j.game_date) FROM archive_journeys j
                   WHERE j.region=? AND j.scrape_status='success' AND j.game_date < ?""",
                (region, cutoff_date),
            ).fetchone()
        if not row or not row[0]:
            return False
        return (date.fromisoformat(cutoff_date) - date.fromisoformat(row[0])).days <= max_age_days
    except Exception:
        return False


def solve_question(question: str, rule: str, region: str, *, remaining_seconds: float,
                   category: str | None = None, active_journey: int | None = None,
                   cutoff_date: str | None = None) -> dict:
    """Generate candidates within the question deadline and retain diagnostic metadata."""
    run_id = str(uuid.uuid4())
    cutoff_date = cutoff_date or date.today().isoformat()
    mode = os.getenv("BOREEN_SOLVER_MODE", "historical").strip().casefold()
    if mode not in {"historical", "legacy"}:
        mode = "legacy"
    historical = mode == "historical"
    meta = {
        "run_id": run_id, "mode": mode, "solver_version": "historical-e-v1" if historical else "legacy-v1",
        "model": MODEL, "prompt_version": "improved-prompt-v1-retrieval-0.18-structured" if historical else "original-prompt-v1",
        "reasoning_effort": "low", "retrieval_used": False, "retrieval_confidence": 0.0,
        "evidence": [], "provenance": [], "retrieval_seconds": 0.0, "ai_seconds": 0.0,
        "input_tokens": None, "output_tokens": None, "estimated_cost_usd": 0.0,
        "error": None, "fallback_behavior": "none", "candidates": [],
    }
    evidence_text = ""
    evidence_supplied = False
    if historical:
        try:
            if not archive_is_fresh(region, cutoff_date):
                meta["fallback_behavior"] = "archive_missing_or_outdated_no_evidence"
            else:
                retrieved = archive_retrieval.retrieve_experimental(
                    question, rule, region, category, cutoff_date,
                    (region, active_journey) if active_journey is not None else None,
                    confidence_threshold=HISTORICAL_THRESHOLD,
                )
                meta["retrieval_seconds"] = float(retrieved.get("retrieval_seconds", 0.0))
                meta["retrieval_confidence"] = float(retrieved.get("confidence", 0.0))
                meta["evidence"] = retrieved.get("high_scoring_candidates", [])
                meta["provenance"] = retrieved.get("question_matches", [])
                evidence_supplied = not retrieved.get("abstained", True) and bool(meta["evidence"])
                if evidence_supplied:
                    evidence_text = archive_retrieval.evidence_text(retrieved)
                    meta["retrieval_used"] = True
                else:
                    meta["fallback_behavior"] = "retrieval_abstained_no_evidence"
        except Exception as exc:
            meta["error"] = f"retrieval: {type(exc).__name__}: {exc}"
            meta["fallback_behavior"] = "retrieval_failed_no_evidence"

    def request(extra: str, structured: bool) -> dict:
        remaining = remaining_seconds - meta["retrieval_seconds"] - meta["ai_seconds"]
        if remaining < MIN_REQUEST_SECONDS:
            raise TimeoutError("insufficient question time for a safe API request")
        timeout = max(1.0, remaining - SUBMISSION_MARGIN_SECONDS)
        started = time.monotonic()
        try:
            response = generate_candidates(
                question, rule, region=region, count=3, reasoning_effort="low",
                additional_evidence=extra, experimental_prompt=historical,
                return_metadata=True, model=MODEL, max_output_tokens=OUTPUT_TOKENS if historical else 500,
                structured_output=structured, max_input_tokens=INPUT_TOKENS if historical else None,
                api_max_retries=0, api_timeout_seconds=timeout,
            )
        finally:
            meta["ai_seconds"] += time.monotonic() - started
        meta["input_tokens"] = (meta["input_tokens"] or 0) + (response.get("input_tokens") or 0)
        meta["output_tokens"] = (meta["output_tokens"] or 0) + (response.get("output_tokens") or 0)
        meta["candidates"] = response["candidates"]
        meta["estimated_cost_usd"] += (response.get("input_tokens") or 0) * 0.10 / 1_000_000 + (response.get("output_tokens") or 0) * 0.50 / 1_000_000
        return response

    try:
        response = request(evidence_text, historical)
        return {**meta, "candidates": response["candidates"]}
    except Exception as exc:
        meta["error"] = (meta["error"] + "; " if meta["error"] else "") + f"generation: {type(exc).__name__}: {exc}"
        remaining_after_failure = remaining_seconds - meta["retrieval_seconds"] - meta["ai_seconds"]
        if historical and evidence_supplied and remaining_after_failure >= MIN_REQUEST_SECONDS:
            try:
                meta["fallback_behavior"] = "retried_once_without_historical_evidence"
                response = request("", True)
                return {**meta, "retrieval_used": True, "candidates": response["candidates"]}
            except Exception as fallback_exc:
                meta["error"] += f"; fallback: {type(fallback_exc).__name__}: {fallback_exc}"
        elif remaining_after_failure < MIN_REQUEST_SECONDS:
            meta["fallback_behavior"] = "no_retry_insufficient_time"
        return meta

