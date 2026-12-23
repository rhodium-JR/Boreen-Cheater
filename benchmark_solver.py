"""Offline, cutoff-safe Boreen retrieval and solver benchmark harness.

Default mode is a local dry run. API strategies require explicit --execute,
call and budget limits, and user-supplied current pricing rates.
"""

from __future__ import annotations

import argparse
import json
import random
import sqlite3
import time
from itertools import combinations
from statistics import median
from collections import Counter, defaultdict
from pathlib import Path

import archive_database
from archive_retrieval import retrieve, retrieve_experimental, evidence_text, normalise, RetrievalLimits
from archive_scraper import normalise_answer

STRATEGIES = ("baseline", "reasoning", "historical", "combined")
PROMPT_VERSION = "experimental-1"

# Ready for the next local dry-run/paid benchmark. This registry does not
# change the existing four-strategy defaults or production solver settings.
EXPERIMENTAL_STRATEGIES = {
    "A": {"prompt": "original", "reasoning": "low", "retrieval": "none"},
    "B": {"prompt": "original", "reasoning": "medium", "retrieval": "none"},
    "C": {"prompt": "improved", "reasoning": "low", "retrieval": "none"},
    "D": {"prompt": "improved", "reasoning": "medium", "retrieval": "none"},
    "E": {"prompt": "improved", "reasoning": "low", "retrieval": "confidence_gated"},
    "F": {"prompt": "improved", "reasoning": "medium", "retrieval": "confidence_gated"},
    "G": {"prompt": "improved", "reasoning": "low", "retrieval": "confidence_gated", "confidence_threshold": 0.60},
    "H": {"prompt": "original", "reasoning": "low", "retrieval": "confidence_gated", "confidence_threshold": 0.18},
    "I": {"prompt": "original", "reasoning": "low", "retrieval": "confidence_gated", "confidence_threshold": 0.60},
}
DEFAULT_OUTPUT_TOKENS = {"low": 1100, "medium": 1300}


def output_token_limit(reasoning: str, low: int = 1100, medium: int = 1300) -> int:
    """Return the benchmark output cap for the selected reasoning effort."""
    if reasoning not in ("low", "medium"):
        raise ValueError(f"Unsupported benchmark reasoning effort: {reasoning}")
    return medium if reasoning == "medium" else low


def candidate_detail_rows(candidates: list[dict]) -> list[dict]:
    """Preserve structured candidate fields with their original list position."""
    return [{"original_position": index, "answer": item["answer"], "reason": item.get("reason", ""),
             "popularity": item.get("popularity"), "validity_confidence": item.get("validity_confidence")}
            for index, item in enumerate(candidates, 1)]


def sample_questions(count: int, regions: list[str] | None = None, seed: int = 17) -> list[dict]:
    """Select a reproducible round-robin regional/category-stratified sample."""
    with archive_database.connect() as db:
        sql = """SELECT q.question_id,q.region,q.journey_number,q.question_number,q.category,
                         q.question_text,q.acceptance_rule,j.game_date,q.maximum_score,q.answer_count,
                         MAX(a.score) AS max_answer_score
                  FROM archive_questions q JOIN archive_journeys j
                    ON j.region=q.region AND j.journey_number=q.journey_number
                  LEFT JOIN archive_answers a ON a.question_id=q.question_id
                  WHERE j.scrape_status='success'"""
        args = []
        if regions:
            sql += " AND q.region IN (" + ",".join("?" for _ in regions) + ")"
            args.extend(regions)
        sql += " GROUP BY q.question_id ORDER BY q.region,q.category,q.journey_number,q.question_number"
        rows = [dict(row) for row in db.execute(sql, args)]
    randomizer = random.Random(seed)
    groups = defaultdict(list)
    for row in rows:
        # These labels are observable archive strata, not claims about semantics.
        width = "many" if row["answer_count"] >= 100 else "few" if row["answer_count"] <= 20 else "middle"
        top = "has100" if row["max_answer_score"] == 100 else "no100"
        groups[(row["region"], row["category"] or "uncategorised", width, top)].append(row)
    for group in groups.values():
        randomizer.shuffle(group)
    result = []
    keys = sorted(groups)
    while len(result) < count and any(groups.values()):
        for key in keys:
            if groups[key] and len(result) < count:
                result.append(groups[key].pop())
    return result


def sample_journeys(count: int, regions: list[str] | None = None, seed: int = 17,
                    latter_half: bool = True,
                    excluded_question_ids: set[int] | None = None) -> list[tuple[str, int]]:
    """Select journeys by region, optionally minimising prior question overlap."""
    with archive_database.connect() as db:
        sql = """SELECT j.region,j.journey_number,q.question_id FROM archive_journeys j
                 JOIN archive_questions q USING(region,journey_number)
                 WHERE j.scrape_status='success'"""
        args = []
        if regions:
            sql += " AND j.region IN (" + ",".join("?" for _ in regions) + ")"
            args.extend(regions)
        sql += " ORDER BY j.region,j.journey_number,q.question_number"
        rows = [tuple(row) for row in db.execute(sql, args)]
    randomizer = random.Random(seed)
    grouped_ids = defaultdict(lambda: defaultdict(set))
    for region, journey_number, question_id in rows:
        grouped_ids[region][journey_number].add(question_id)
    groups = {}
    for region, by_journey in grouped_ids.items():
        group = [(region, journey) for journey in sorted(by_journey)]
        if latter_half:
            group = group[len(group)//2:]
        if excluded_question_ids is not None:
            randomizer.shuffle(group)
            group.sort(key=lambda pair: sum(qid in excluded_question_ids for qid in by_journey[pair[1]]), reverse=True)
        groups[region] = group
    if excluded_question_ids is None:
        for group in groups.values():
            randomizer.shuffle(group)
    chosen = []
    keys = sorted(groups)
    if keys:
        quota, remainder = divmod(count, len(keys))
        for index, key in enumerate(keys):
            for _ in range(quota + (index < remainder)):
                if groups[key]:
                    chosen.append(groups[key].pop())
    return chosen


def first_accepted_score(candidates: list[str], accepted: dict[str, int]) -> dict:
    """Simulate sequential gameplay; an absent archive match remains unmatched."""
    for position, candidate in enumerate(candidates, 1):
        key = normalise_answer(candidate)
        if key in accepted:
            return {"score": accepted[key], "accepted_position": position, "unmatched": False,
                    "accepted_candidate": candidate}
    return {"score": 0, "accepted_position": None, "unmatched": True, "accepted_candidate": None}


def score_candidates(question_id: int, candidates: list[str]) -> dict:
    """Read target answers only after generation, as the scoring component."""
    with archive_database.connect() as db:
        accepted = {}
        for row in db.execute("SELECT normalised_answer,score FROM archive_answers WHERE question_id=?", (question_id,)):
            accepted[row["normalised_answer"]] = max(accepted.get(row["normalised_answer"], 0), row["score"])
    result = first_accepted_score(candidates, accepted)
    result["best_candidate_score"] = max((accepted.get(normalise_answer(x), 0) for x in candidates), default=0)
    return result


def _load_completed(path: Path) -> set[tuple[int, str]]:
    if not path.exists():
        return set()
    completed = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
            if row.get("status") == "complete":
                completed.add((row["question_id"], row["strategy"]))
        except (ValueError, KeyError):
            continue
    return completed


def run(args: argparse.Namespace) -> dict:
    strategies = args.strategies or ["baseline", "reasoning", "historical", "combined"]
    if args.smoke_test and (not args.execute or not args.journeys):
        raise ValueError("--smoke-test requires --execute and a complete --journeys sample")
    if args.smoke_test and set(strategies) != {"A", "C", "E", "G"}:
        raise ValueError("--smoke-test must cover exactly strategies A, C, E and G")
    def strategy_effort(strategy: str) -> str:
        profile = EXPERIMENTAL_STRATEGIES.get(strategy)
        return profile["reasoning"] if profile else ("medium" if strategy in ("reasoning", "combined") else args.reasoning)

    def strategy_output_limit(strategy: str) -> int:
        if args.max_output_tokens is not None:
            return args.max_output_tokens
        return output_token_limit(strategy_effort(strategy), args.low_output_tokens, args.medium_output_tokens)

    def strategy_reserve(strategy: str) -> float:
        return (args.max_input_tokens * args.input_rate + strategy_output_limit(strategy) * args.output_rate) / 1_000_000

    excluded_question_ids = None
    if args.exclude_question_ids_file:
        excluded_question_ids = {int(value) for value in args.exclude_question_ids_file.read_text(encoding="utf-8").split()}
    selected_journeys = sample_journeys(
        args.journeys, args.regions, args.seed, not args.full_archive, excluded_question_ids
    ) if args.journeys else None
    questions = sample_questions(args.questions, args.regions, args.seed)
    if selected_journeys:
        wanted = set(selected_journeys)
        questions = [q for q in sample_questions(10**9, args.regions, args.seed)
                     if (q["region"], q["journey_number"]) in wanted]
        if args.journeys == 20 and (len(questions) != 140 or Counter(region for region, _ in selected_journeys) != Counter({"England": 4, "Ireland": 4, "Scotland": 4, "Wales": 4, "USA": 4})):
            raise ValueError(f"Requested 20-journey all-region benchmark but archive yielded {len(questions)} questions and {len(selected_journeys)} journeys")
        if args.smoke_test:
            questions = questions[:1]
    completed_before = _load_completed(args.output / "results.jsonl")
    pending_pairs = [(q["question_id"], s) for q in questions for s in strategies
                     if (q["question_id"], s) not in completed_before]
    planned = len(pending_pairs)
    estimated_cost = sum(strategy_reserve(s) for _, s in pending_pairs)
    result_file = args.output / "results.jsonl"
    selected_ids = {q["question_id"] for q in questions}
    prior_rows = []
    if result_file.exists():
        prior_rows = [json.loads(line) for line in result_file.read_text(encoding="utf-8").splitlines()
                      if line.strip()]
    prior_completed = [row for row in prior_rows if row.get("question_id") in selected_ids
                       and row.get("strategy") in strategies and row.get("status") == "complete"]
    prior_attempts = [row for row in prior_rows if row.get("question_id") in selected_ids
                      and row.get("strategy") in strategies
                      and row.get("status") in ("complete", "failed_response")]
    prior_cost = sum((row.get("estimated_cost_usd") if row.get("estimated_cost_usd") is not None
                      else row.get("cost_reserved_usd", 0)) or 0 for row in prior_attempts)
    retry_keys = set()
    if args.retry_failed_limit:
        retry_keys = list(dict.fromkeys(
            (row["question_id"], row["strategy"])
            for row in prior_rows if row.get("question_id") in selected_ids
            and row.get("strategy") in strategies and row.get("status") == "failed_response"
            and (row["question_id"], row["strategy"]) not in completed_before
        ))[:args.retry_failed_limit]
        retry_keys = set(retry_keys)
        planned = len(retry_keys)
        estimated_cost = sum(strategy_reserve(s) for _, s in retry_keys)
    worst_cost = 0.0
    if args.execute:
        if args.max_calls is None or args.max_calls < planned + len(prior_attempts):
            raise ValueError(f"--execute requires --max-calls >= {planned + len(prior_attempts)} total planned plus previously attempted calls")
        if args.input_rate is None or args.output_rate is None or args.max_budget is None:
            raise ValueError("API execution requires pricing rates and --max-budget")
        retry_keys_for_cost = retry_keys if args.retry_failed_limit else set()
        if retry_keys_for_cost:
            pending_reserve = sum(strategy_reserve(s) for _, s in retry_keys_for_cost)
        else:
            pending_reserve = sum(strategy_reserve(s) for _, s in pending_pairs)
        worst_cost = prior_cost + pending_reserve
        if worst_cost > args.max_budget:
            raise ValueError(f"Configured worst-case estimate ${worst_cost:.4f} exceeds budget ${args.max_budget:.4f}")
    args.output.mkdir(parents=True, exist_ok=True)
    if selected_journeys:
        overlap_rows = []
        if excluded_question_ids is not None:
            with archive_database.connect() as db:
                for region, journey in selected_journeys:
                    overlap = db.execute(
                        "SELECT COUNT(*) FROM archive_questions WHERE region=? AND journey_number=? AND question_id IN (" +
                        (",".join("?" for _ in excluded_question_ids) or "NULL") + ")",
                        (region, journey, *sorted(excluded_question_ids)),
                    ).fetchone()[0]
                    overlap_rows.append({"region": region, "journey_number": journey,
                                         "previously_used_question_count": overlap})
        manifest = {"seed": args.seed, "regions": args.regions or ["England", "Ireland", "Scotland", "Wales", "USA"],
                    "journeys": [{"region": region, "journey_number": journey} for region, journey in selected_journeys],
                    "strategies": strategies, "questions": len(questions), "historical_cutoff": "strictly before each target game's date",
                    "model": args.model, "reasoning": args.reasoning,
                    "excluded_question_ids_file": str(args.exclude_question_ids_file) if args.exclude_question_ids_file else None,
                    "journey_overlap": overlap_rows, "smoke_test": bool(args.smoke_test)}
        (args.output / "sample_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    completed = _load_completed(result_file)
    retrieval_times = []
    usage_total = {"input_tokens": 0, "output_tokens": 0, "estimated_cost_usd": 0.0}
    observations = []
    for item in questions:
        evidence = retrieve(item["question_text"], item["acceptance_rule"] or "", item["region"],
                            item["category"], item["game_date"], (item["region"], item["journey_number"]),
                            RetrievalLimits(args.historical_questions, args.high_candidates,
                                            args.low_candidates, args.associated_candidates))
        retrieval_times.append(evidence["retrieval_seconds"])
        for strategy in strategies:
            if (item["question_id"], strategy) in completed or (args.retry_failed_limit and (item["question_id"], strategy) not in retry_keys):
                continue
            profile = EXPERIMENTAL_STRATEGIES.get(strategy)
            effort = strategy_effort(strategy)
            output_limit = strategy_output_limit(strategy)
            per_call_reserve = strategy_reserve(strategy)
            row = {"question_id": item["question_id"], "region": item["region"], "category": item["category"],
                   "journey_number": item["journey_number"], "cutoff_date": item["game_date"], "maximum_score": item["maximum_score"], "strategy": strategy,
                   "model": args.model, "reasoning": effort, "max_output_tokens": output_limit,
                   "prompt_version": PROMPT_VERSION,
                   "status": "not_run_dry_run", "retrieval_seconds": evidence["retrieval_seconds"],
                   "candidates": [], "score": None}
            row["strategy_prompt_version"] = {
                "baseline": "production-prompt-v1", "reasoning": "production-prompt-v1",
                "historical": "production-prompt-plus-history-v1", "combined": "adaptive-prompt-plus-history-v1",
                "A": "production-prompt-v1-structured", "B": "production-prompt-v1-structured",
                "C": "improved-prompt-v1-structured", "D": "improved-prompt-v1-structured",
                "E": "improved-prompt-v1-retrieval-0.18-structured", "F": "improved-prompt-v1-retrieval-0.18-structured",
                "G": "improved-prompt-v1-retrieval-0.60-structured",
                "H": "production-prompt-v1-retrieval-0.18-structured",
                "I": "production-prompt-v1-retrieval-0.60-structured",
            }.get(strategy, PROMPT_VERSION)
            if args.execute:
                if prior_cost + usage_total["estimated_cost_usd"] + per_call_reserve > args.max_budget:
                    raise RuntimeError("Stopped before the next API request because its reserved worst-case cost would exceed --max-budget")
                import ai_solver
                historical = profile["retrieval"] == "confidence_gated" if profile else strategy in ("historical", "combined")
                improved = profile["prompt"] == "improved" if profile else strategy == "combined"
                strategy_evidence = evidence
                row["retrieval_threshold"] = profile.get("confidence_threshold", 0.18) if profile and historical else None
                if historical and profile:
                    threshold = profile.get("confidence_threshold", 0.18)
                    strategy_evidence = retrieve_experimental(
                        item["question_text"], item["acceptance_rule"] or "", item["region"],
                        item["category"], item["game_date"], (item["region"], item["journey_number"]),
                        confidence_threshold=threshold)
                    evidence_arg = evidence_text(strategy_evidence) if not strategy_evidence["abstained"] else ""
                elif not historical:
                    evidence_arg = ""
                elif not profile:
                    evidence_arg = evidence_text(evidence)
                if historical and profile:
                    abstained = bool(strategy_evidence.get("abstained", False))
                    evidence_supplied = bool(evidence_arg)
                    row.update(retrieval_confidence=strategy_evidence.get("confidence", 0.0),
                               retrieval_abstained=abstained,
                               historical_evidence_supplied=evidence_supplied,
                               retrieval_question_matches=strategy_evidence.get("question_matches", []),
                               retrieval_candidate_provenance={
                                   "high_scoring_candidates": strategy_evidence.get("high_scoring_candidates", []),
                                   "associated_candidates": strategy_evidence.get("associated_candidates", []),
                               },
                               historical_question_contexts=[
                                   {"region": q["region"], "journey_number": q["journey_number"],
                                    "question_id": q["question_id"], "question_text": q["question_text"],
                                    "relevance": q["relevance"], "exact_match": q["exact_match"],
                                    "normalised_match": q["normalised_match"]}
                                   for q in strategy_evidence.get("question_matches", [])
                               ] if evidence_supplied else [],
                               historical_evidence_answers=[
                                   answer["answer"] for answer in strategy_evidence.get("high_scoring_candidates", []) + strategy_evidence.get("associated_candidates", [])
                               ] if evidence_supplied else [])
                call_started = time.perf_counter()
                try:
                    generated = ai_solver.generate_candidates(
                        item["question_text"], item["acceptance_rule"] or "", item["region"],
                        reasoning_effort=effort, additional_evidence=evidence_arg,
                        experimental_prompt=improved,
                        structured_output=bool(profile),
                        count=3,
                        return_metadata=True,
                        model=args.model,
                        max_output_tokens=output_limit,
                        max_input_tokens=args.max_input_tokens,
                        api_max_retries=0,
                    )
                except Exception as error:
                    row.update(status="failed_response", response_seconds=time.perf_counter()-call_started,
                               generation_error=f"{type(error).__name__}: {error}",
                               token_usage=None, estimated_cost_usd=None,
                               cost_reserved_usd=per_call_reserve)
                    with result_file.open("a", encoding="utf-8") as file:
                        file.write(json.dumps(row, ensure_ascii=False) + "\n")
                    prior_cost += per_call_reserve
                    print(f"Failed response | {item['region']} #{item['journey_number']:03} Q{item['question_number']} | {strategy} | reserved ${prior_cost:.4f}; saved for resume", flush=True)
                    continue
                response_seconds = time.perf_counter() - call_started
                answers = [candidate["answer"] for candidate in generated["candidates"]]
                scored = score_candidates(item["question_id"], answers)
                input_tokens, output_tokens = generated["input_tokens"], generated["output_tokens"]
                cost = ((input_tokens or 0) * args.input_rate + (output_tokens or 0) * args.output_rate) / 1_000_000
                usage_total["input_tokens"] += input_tokens or 0
                usage_total["output_tokens"] += output_tokens or 0
                usage_total["estimated_cost_usd"] += cost
                row.update(status="complete", reasoning=effort, candidates=answers,
                           candidate_details=candidate_detail_rows(generated["candidates"]),
                           result=scored, response_seconds=response_seconds,
                           token_usage={"input": input_tokens, "output": output_tokens,
                                        "estimated_input_tokens": generated.get("estimated_input_tokens")},
                           estimated_cost_usd=cost)
                row["historical_question_contexts"] = [
                    {"region": q["region"], "journey_number": q["journey_number"],
                     "question_text": q["question_text"]}
                    for q in strategy_evidence["question_matches"]
                ] if historical and not strategy_evidence.get("abstained", False) else []
                row["historical_evidence_answers"] = [
                    answer["answer"] for answer in strategy_evidence["high_scoring_candidates"] + strategy_evidence["associated_candidates"]
                ] if historical and not strategy_evidence.get("abstained", False) else []
                observations.append({**row, **scored})
                with result_file.open("a", encoding="utf-8") as file:
                    file.write(json.dumps(row, ensure_ascii=False) + "\n")
                print(f"Completed {len(completed) + 1}/{planned + len(completed_before)} | {item['region']} #{item['journey_number']:03} Q{item['question_number']} | {strategy} | {scored['score']} points | {response_seconds:.1f}s | ${usage_total['estimated_cost_usd'] + prior_cost:.4f}", flush=True)
                completed.add((item["question_id"], strategy))
    if result_file.exists():
        selected_ids = {item["question_id"] for item in questions}
        selected_strategy_set = set(strategies)
        observations = [json.loads(line) for line in result_file.read_text(encoding="utf-8").splitlines()
                        if line.strip()]
        observations = [row for row in observations if row.get("question_id") in selected_ids
                        and row.get("strategy") in selected_strategy_set and row.get("status") == "complete"]
        observations = [{**row, **(row.get("result") or {})} for row in observations]
    completed_rows = [r for r in observations if r.get("status") == "complete"]
    final_rows = ([json.loads(line) for line in result_file.read_text(encoding="utf-8").splitlines()
                   if line.strip()] if result_file.exists() else [])
    all_failed_response_rows = [row for row in final_rows if row.get("question_id") in selected_ids
                                and row.get("strategy") in strategies and row.get("status") == "failed_response"]
    complete_keys = {(row["question_id"], row["strategy"]) for row in completed_rows}
    unresolved_failed_keys = {(row["question_id"], row["strategy"]) for row in all_failed_response_rows
                              if (row["question_id"], row["strategy"]) not in complete_keys}
    failed_response_rows = [row for row in all_failed_response_rows
                            if (row["question_id"], row["strategy"]) in unresolved_failed_keys]
    durations = sorted(r["response_seconds"] for r in completed_rows)
    def percentile(p):
        return durations[min(len(durations)-1, int((len(durations)-1)*p))] if durations else None
    def metric_block(values):
        times = sorted(row["response_seconds"] for row in values)
        def qtile(fraction):
            return times[int((len(times)-1)*fraction)] if times else None
        accepted = [row["accepted_position"] for row in values if row.get("accepted_position")]
        return {"questions": len(values),
                "average_question_score": sum(r["score"] for r in values)/len(values) if values else None,
                "score_distribution": dict(Counter(r["score"] for r in values)),
                "100_count": sum(r["score"] == 100 for r in values),
                "100_percentage": 100*sum(r["score"] == 100 for r in values)/len(values) if values else None,
                "75_plus_percentage": 100*sum(r["score"] >= 75 for r in values)/len(values) if values else None,
                "40_or_lower_percentage": 100*sum(r["score"] <= 40 for r in values)/len(values) if values else None,
                "unmatched_rate": sum(r["unmatched"] for r in values)/len(values) if values else None,
                "first_candidate_acceptance_rate": sum(r.get("accepted_position") == 1 for r in values)/len(values) if values else None,
                "average_accepted_position": sum(accepted)/len(accepted) if accepted else None,
                "average_fraction_of_question_maximum": sum(r["score"]/r["maximum_score"] for r in values if r.get("maximum_score"))/sum(bool(r.get("maximum_score")) for r in values) if any(r.get("maximum_score") for r in values) else None,
                "response_seconds_average": sum(times)/len(times) if times else None,
                "response_seconds_median": median(times) if times else None, "response_seconds_p95": qtile(.95),
                "response_over_10_seconds": sum(t > 10 for t in times),
                "response_over_15_seconds": sum(t > 15 for t in times),
                "response_over_20_seconds": sum(t > 20 for t in times),
                "actual_api_cost_usd": sum(r.get("estimated_cost_usd") or 0 for r in values)}
    by_strategy_rows = {strategy: [row for row in completed_rows if row["strategy"] == strategy]
                        for strategy in strategies}
    summary = {"by_strategy": {strategy: metric_block(values) for strategy, values in by_strategy_rows.items()}}
    for strategy, strategy_rows in by_strategy_rows.items():
        for dimension in ("region", "category"):
            grouped = defaultdict(list)
            for row in strategy_rows:
                grouped[row.get(dimension) or "uncategorised"].append(row)
            summary["by_strategy"][strategy][f"by_{dimension}"] = {
                key: metric_block(values) for key, values in grouped.items()}
    baseline = {row["question_id"]: row for row in by_strategy_rows.get("baseline", [])}
    summary["paired_vs_baseline"] = {}
    for strategy, values in by_strategy_rows.items():
        matched = [(baseline[row["question_id"]], row) for row in values if row["question_id"] in baseline]
        summary["paired_vs_baseline"][strategy] = {"paired_questions": len(matched),
            "average_score_difference": sum(current["score"]-base["score"] for base,current in matched)/len(matched) if matched else None,
            "improved_questions": sum(current["score"] > base["score"] for base,current in matched),
            "reduced_questions": sum(current["score"] < base["score"] for base,current in matched),
            "prevented_unmatched": sum(base["unmatched"] and not current["unmatched"] for base,current in matched),
            "introduced_unmatched": sum(not base["unmatched"] and current["unmatched"] for base,current in matched)}
    summary["paired_strategy_comparisons"] = {}
    for left_name, right_name in combinations(strategies, 2):
        left_rows = {row["question_id"]: row for row in by_strategy_rows[left_name]}
        pairs = [(left_rows[row["question_id"]], row) for row in by_strategy_rows[right_name]
                 if row["question_id"] in left_rows]
        summary["paired_strategy_comparisons"][f"{left_name}__vs__{right_name}"] = {
            "paired_questions": len(pairs),
            "average_score_difference_right_minus_left": sum(right["score"]-left["score"] for left,right in pairs)/len(pairs) if pairs else None,
            "right_strategy_improved": sum(right["score"] > left["score"] for left,right in pairs),
            "right_strategy_reduced": sum(right["score"] < left["score"] for left,right in pairs),
            "right_prevented_unmatched": sum(left["unmatched"] and not right["unmatched"] for left,right in pairs),
            "right_introduced_unmatched": sum(not left["unmatched"] and right["unmatched"] for left,right in pairs)}
    if selected_journeys and completed_rows:
        journey_rows = defaultdict(list)
        for row in completed_rows:
            journey_rows[(row["strategy"], row["region"], row["journey_number"])].append(row)
        per_strategy = defaultdict(list)
        for (strategy, _region, _journey), values in journey_rows.items():
            if len(values) == 7:
                per_strategy[strategy].append({"score": sum(row["score"] for row in values),
                                               "maximum": sum(row["maximum_score"] for row in values)})
        summary["observed_complete_journey_scores"] = {strategy: {
            "journeys": len(scores), "average": sum(row["score"] for row in scores)/len(scores) if scores else None,
            "median": median([row["score"] for row in scores]) if scores else None,
            "minimum": min(row["score"] for row in scores) if scores else None,
            "maximum": max(row["score"] for row in scores) if scores else None,
            "average_fraction_of_maximum": sum(row["score"]/row["maximum"] for row in scores if row["maximum"])/sum(bool(row["maximum"]) for row in scores) if any(row["maximum"] for row in scores) else None,
            **{f"{threshold}_count": sum(row["score"] >= threshold for row in scores)
               for threshold in (625, 650, 675, 700)},
            **{f"{threshold}_percentage": 100*sum(row["score"] >= threshold for row in scores)/len(scores) if scores else None
               for threshold in (625, 650, 675, 700)}}
            for strategy, scores in per_strategy.items()}
    examples = {"improved_score": [], "reduced_score": [], "prevented_unmatched": [],
                "introduced_unsuitable_answer": [], "reused_historical_answer_different_context": []}
    for strategy in ("historical", "combined"):
        by_question = {row["question_id"]: row for row in by_strategy_rows.get(strategy, [])}
        for question_id, historical_row in by_question.items():
            base = baseline.get(question_id)
            if not base:
                continue
            sample = {"question_id": question_id, "region": historical_row["region"],
                      "journey_number": historical_row["journey_number"], "strategy": strategy,
                      "baseline_score": base["score"], "historical_score": historical_row["score"],
                      "baseline_candidates": base.get("candidates"), "historical_candidates": historical_row.get("candidates")}
            if historical_row["score"] > base["score"] and len(examples["improved_score"]) < 10: examples["improved_score"].append(sample)
            if historical_row["score"] < base["score"] and len(examples["reduced_score"]) < 10: examples["reduced_score"].append(sample)
            if base["unmatched"] and not historical_row["unmatched"] and len(examples["prevented_unmatched"]) < 10: examples["prevented_unmatched"].append(sample)
            if historical_row["score"] < base["score"] and len(examples["introduced_unsuitable_answer"]) < 10: examples["introduced_unsuitable_answer"].append(sample)
            accepted = normalise(historical_row.get("result", {}).get("accepted_candidate", ""))
            contexts = historical_row.get("historical_question_contexts", [])
            evidence_answers = {normalise(answer) for answer in historical_row.get("historical_evidence_answers", [])}
            different_contexts = [context for context in contexts
                                  if normalise(context["question_text"]) != normalise(
                                      next((q["question_text"] for q in questions if q["question_id"] == question_id), ""))]
            if historical_row["score"] > 0 and accepted in evidence_answers and different_contexts and len(examples["reused_historical_answer_different_context"]) < 10:
                sample["historical_question_contexts"] = different_contexts
                sample["accepted_candidate"] = historical_row["result"].get("accepted_candidate")
                examples["reused_historical_answer_different_context"].append(sample)
    total_input_tokens = sum((row.get("token_usage") or {}).get("input") or 0 for row in completed_rows)
    total_output_tokens = sum((row.get("token_usage") or {}).get("output") or 0 for row in completed_rows)
    successful_cost = sum(row.get("estimated_cost_usd", 0) or 0 for row in completed_rows)
    failed_reserved = sum(row.get("cost_reserved_usd", 0) or 0 for row in all_failed_response_rows)
    usage_total = {"input_tokens": total_input_tokens, "output_tokens": total_output_tokens,
                   "successful_response_cost_usd": successful_cost,
                   "failed_response_reserved_upper_bound_usd": failed_reserved,
                   "total_cost_upper_bound_usd": successful_cost + failed_reserved}
    report = {"questions": len(questions), "strategies": strategies, "planned_api_calls": planned,
            "worst_case_estimated_cost_usd": round(prior_cost + estimated_cost, 6), "usage": usage_total, "summary": summary,
            "successful_response_cost_usd": successful_cost,
            "unresolved_failed_response_pairs": len(unresolved_failed_keys),
            "failed_response_attempt_count": len(all_failed_response_rows),
            "failed_response_reserved_upper_bound_usd": failed_reserved,
            "examples": examples,
            "selected_journeys": [{"region": region, "journey_number": journey} for region,journey in selected_journeys] if selected_journeys else [],
            "dry_run": not args.execute, "retrieval_average_seconds": sum(retrieval_times)/len(retrieval_times) if retrieval_times else 0,
            "retrieval_max_seconds": max(retrieval_times, default=0), "output": str(result_file)}
    (args.output / "summary.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--questions", type=int, default=25)
    size.add_argument("--journeys", type=int, help="Benchmark whole journeys (all questions in each selected issue)")
    parser.add_argument("--regions", nargs="*", choices=["England", "Ireland", "Scotland", "Wales", "USA"])
    parser.add_argument("--strategies", nargs="+", choices=(*STRATEGIES, *EXPERIMENTAL_STRATEGIES))
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--full-archive", action="store_true", help="Sample from both halves of each regional archive")
    parser.add_argument("--exclude-question-ids-file", type=Path,
                        help="UTF-8 file of archived question IDs to minimise overlap with")
    parser.add_argument("--smoke-test", action="store_true",
                        help="Run only the first selected question across all requested strategies")
    parser.add_argument("--model", default="gpt-6-luna")
    parser.add_argument("--reasoning", default="low")
    parser.add_argument("--historical-questions", type=int, default=5)
    parser.add_argument("--high-candidates", type=int, default=20)
    parser.add_argument("--low-candidates", type=int, default=10)
    parser.add_argument("--associated-candidates", type=int, default=10)
    parser.add_argument("--output", type=Path, default=Path("data/benchmarks"))
    parser.add_argument("--execute", action="store_true", help="Reserved for explicitly bounded API execution")
    parser.add_argument("--max-calls", type=int)
    parser.add_argument("--max-budget", type=float)
    parser.add_argument("--input-rate", type=float, default=0.10, help="USD per million input tokens; default is current GPT-6 Luna standard rate")
    parser.add_argument("--output-rate", type=float, default=0.50, help="USD per million output tokens; default is current GPT-6 Luna standard rate")
    parser.add_argument("--max-input-tokens", type=int, default=2500)
    parser.add_argument("--low-output-tokens", type=int, default=DEFAULT_OUTPUT_TOKENS["low"])
    parser.add_argument("--medium-output-tokens", type=int, default=DEFAULT_OUTPUT_TOKENS["medium"])
    parser.add_argument("--max-output-tokens", type=int,
                        help="Compatibility override: use this output cap for both reasoning efforts")
    parser.add_argument("--retry-failed-limit", type=int, default=0,
                        help="Retry at most this many previously failed response pairs (counts against --max-calls)")
    args = parser.parse_args()
    result = run(args)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
