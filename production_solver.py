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
from ai_solver import evaluate_candidate_pool, generate_candidates
from dotenv import load_dotenv

HISTORICAL_THRESHOLD = 0.18
MODEL = "gpt-6-luna"
OUTPUT_TOKENS = 1100
INPUT_TOKENS = 2500
ENHANCED_OUTPUT_TOKENS = 1800
EVALUATOR_OUTPUT_TOKENS = 500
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
    load_dotenv()
    run_id = str(uuid.uuid4())
    cutoff_date = cutoff_date or date.today().isoformat()
    mode = os.getenv("BOREEN_SOLVER_MODE", "enhanced").strip().casefold()
    if mode not in {"historical", "legacy", "enhanced"}:
        mode = "legacy"
    historical = mode == "historical"
    enhanced = mode == "enhanced"
    try:
        pool_size = max(3, min(20, int(os.getenv("BOREEN_ENHANCED_POOL_SIZE", "10"))))
    except ValueError:
        pool_size = 10
    try:
        evaluation_timeout = max(1.0, min(10.0, float(os.getenv("BOREEN_ENHANCED_EVALUATION_TIMEOUT", "5"))))
    except ValueError:
        evaluation_timeout = 5.0
    meta = {
        "run_id": run_id, "mode": mode,
        "solver_version": "historical-e-v1" if historical else ("enhanced-two-stage-v1" if enhanced else "legacy-v1"),
        "model": MODEL, "prompt_version": "improved-prompt-v1-retrieval-0.18-structured" if historical else "original-prompt-enhanced-pool-v1" if enhanced else "original-prompt-v1",
        "reasoning_effort": "low", "retrieval_used": False, "retrieval_confidence": 0.0,
        "evidence": [], "provenance": [], "retrieval_seconds": 0.0, "ai_seconds": 0.0,
        "input_tokens": None, "output_tokens": None, "estimated_cost_usd": 0.0,
        "error": None, "fallback_behavior": "none", "candidates": [],
        "candidate_pool": [], "original_candidate_order": [], "evaluator_selected_candidates": [],
        "final_submission_order": [], "evaluation_changed_ranking": False,
        "evaluation_status": "not_applicable", "ai_calls": [],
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

    def account_call(name: str, started: float, response: dict | None = None, error: Exception | None = None) -> None:
        elapsed = time.monotonic() - started
        input_tokens = response.get("input_tokens") if response else None
        output_tokens = response.get("output_tokens") if response else None
        cost = (input_tokens or 0) * 0.10 / 1_000_000 + (output_tokens or 0) * 0.50 / 1_000_000
        meta["ai_seconds"] += elapsed
        meta["input_tokens"] = (meta["input_tokens"] or 0) + (input_tokens or 0)
        meta["output_tokens"] = (meta["output_tokens"] or 0) + (output_tokens or 0)
        meta["estimated_cost_usd"] += cost
        meta["ai_calls"].append({"name": name, "duration_seconds": elapsed,
                                  "input_tokens": input_tokens, "output_tokens": output_tokens,
                                  "estimated_cost_usd": cost,
                                  "error": f"{type(error).__name__}: {error}" if error else None})

    def request(extra: str, structured: bool, *, name: str, count: int = 3,
                timeout_cap: float | None = None, pool: bool = False) -> dict:
        remaining = remaining_seconds - meta["retrieval_seconds"] - meta["ai_seconds"]
        if remaining < MIN_REQUEST_SECONDS:
            raise TimeoutError("insufficient question time for a safe API request")
        timeout = max(1.0, remaining - SUBMISSION_MARGIN_SECONDS)
        if timeout_cap is not None:
            timeout = min(timeout, timeout_cap)
        started = time.monotonic()
        response = None
        error = None
        try:
            response = generate_candidates(
                question, rule, region=region, count=count, reasoning_effort="low",
                additional_evidence=extra, experimental_prompt=historical,
                return_metadata=True, model=MODEL,
                max_output_tokens=OUTPUT_TOKENS if historical else ENHANCED_OUTPUT_TOKENS if pool else 500,
                structured_output=structured, max_input_tokens=INPUT_TOKENS if (historical or pool) else None,
                api_max_retries=0, api_timeout_seconds=timeout, enhanced_pool=pool,
            )
        except Exception as exc:
            error = exc
            raise
        finally:
            account_call(name, started, response, error)
        return response

    if enhanced:
        meta["evaluation_status"] = "skipped"
        meta["candidate_pool_size"] = pool_size
        meta["evaluation_timeout_seconds"] = evaluation_timeout
        try:
            response = request("", True, name="candidate_generation", count=pool_size, pool=True,
                               timeout_cap=max(MIN_REQUEST_SECONDS, remaining_seconds - evaluation_timeout - SUBMISSION_MARGIN_SECONDS))
            pool = response["candidates"]
            meta["candidate_pool"] = pool
            meta["original_candidate_order"] = pool
            meta["candidates"] = pool[:3]
            meta["final_submission_order"] = meta["candidates"]
        except Exception as exc:
            meta["error"] = f"generation: {type(exc).__name__}: {exc}"
            meta["fallback_behavior"] = "first_stage_generation_failed"
            return meta

        remaining = remaining_seconds - meta["retrieval_seconds"] - meta["ai_seconds"]
        evaluation_budget = min(evaluation_timeout, remaining - SUBMISSION_MARGIN_SECONDS)
        if evaluation_budget < 1.0:
            meta["evaluation_status"] = "skipped_insufficient_time"
            meta["fallback_behavior"] = "used_first_stage_ranking"
            return meta
        started = time.monotonic()
        response = None
        error = None
        try:
            response = evaluate_candidate_pool(
                question, rule, region, pool, evaluation_timeout_seconds=evaluation_budget,
                max_input_tokens=INPUT_TOKENS, max_output_tokens=EVALUATOR_OUTPUT_TOKENS,
            )
            positions = response["selected_positions"]
            selected = [pool[position - 1] for position in positions]
            meta["evaluator_selected_candidates"] = selected
            meta["candidates"] = selected
            meta["final_submission_order"] = selected
            meta["evaluation_changed_ranking"] = positions != list(range(1, 4))
            meta["evaluation_status"] = "completed"
            meta["fallback_behavior"] = "none"
        except Exception as exc:
            error = exc
            meta["evaluation_status"] = "failed"
            meta["error"] = f"evaluation: {type(exc).__name__}: {exc}"
            meta["fallback_behavior"] = "used_first_stage_ranking"
        finally:
            account_call("candidate_evaluation", started, response, error)
        return meta

    try:
        response = request(evidence_text, historical, name="candidate_generation")
        return {**meta, "candidates": response["candidates"]}
    except Exception as exc:
        meta["error"] = (meta["error"] + "; " if meta["error"] else "") + f"generation: {type(exc).__name__}: {exc}"
        remaining_after_failure = remaining_seconds - meta["retrieval_seconds"] - meta["ai_seconds"]
        if historical and evidence_supplied and remaining_after_failure >= MIN_REQUEST_SECONDS:
            try:
                meta["fallback_behavior"] = "retried_once_without_historical_evidence"
                response = request("", True, name="no_evidence_fallback")
                return {**meta, "retrieval_used": True, "candidates": response["candidates"]}
            except Exception as fallback_exc:
                meta["error"] += f"; fallback: {type(fallback_exc).__name__}: {fallback_exc}"
        elif remaining_after_failure < MIN_REQUEST_SECONDS:
            meta["fallback_behavior"] = "no_retry_insufficient_time"
        return meta

