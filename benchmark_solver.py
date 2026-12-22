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
from collections import Counter, defaultdict
from pathlib import Path

import archive_database
from archive_retrieval import retrieve, evidence_text, normalise, RetrievalLimits
from archive_scraper import normalise_answer

STRATEGIES = ("baseline", "reasoning", "historical", "combined")
PROMPT_VERSION = "experimental-1"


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


def sample_journeys(count: int, regions: list[str] | None = None, seed: int = 17) -> list[tuple[str, int]]:
    """Select whole successful journeys in a reproducible regional round robin."""
    with archive_database.connect() as db:
        sql = "SELECT region,journey_number FROM archive_journeys WHERE scrape_status='success'"
        args = []
        if regions:
            sql += " AND region IN (" + ",".join("?" for _ in regions) + ")"
            args.extend(regions)
        sql += " ORDER BY region,journey_number"
        rows = [tuple(row) for row in db.execute(sql, args)]
    randomizer = random.Random(seed)
    groups = defaultdict(list)
    for row in rows:
        groups[row[0]].append(row)
    for group in groups.values():
        randomizer.shuffle(group)
    chosen = []
    keys = sorted(groups)
    while len(chosen) < count and any(groups.values()):
        for key in keys:
            if groups[key] and len(chosen) < count:
                chosen.append(groups[key].pop())
    return chosen


def first_accepted_score(candidates: list[str], accepted: dict[str, int]) -> dict:
    """Simulate sequential gameplay; an absent archive match remains unmatched."""
    for position, candidate in enumerate(candidates, 1):
        key = normalise_answer(candidate)
        if key in accepted:
            return {"score": accepted[key], "accepted_position": position, "unmatched": False}
    return {"score": 0, "accepted_position": None, "unmatched": True}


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
    selected_journeys = sample_journeys(args.journeys, args.regions, args.seed) if args.journeys else None
    questions = sample_questions(args.questions, args.regions, args.seed)
    if selected_journeys:
        wanted = set(selected_journeys)
        questions = [q for q in sample_questions(10**9, args.regions, args.seed)
                     if (q["region"], q["journey_number"]) in wanted]
    completed_before = _load_completed(args.output / "results.jsonl")
    planned = sum((q["question_id"], s) not in completed_before
                  for q in questions for s in strategies)
    estimated_cost = planned * (args.max_input_tokens * args.input_rate + args.max_output_tokens * args.output_rate) / 1_000_000
    worst_cost = 0.0
    if args.execute:
        if args.max_calls is None or args.max_calls < planned:
            raise ValueError(f"--execute requires --max-calls >= {planned} planned calls")
        if args.input_rate is None or args.output_rate is None or args.max_budget is None:
            raise ValueError("API execution requires pricing rates and --max-budget")
        worst_cost = planned * (args.max_input_tokens * args.input_rate + args.max_output_tokens * args.output_rate) / 1_000_000
        if worst_cost > args.max_budget:
            raise ValueError(f"Configured worst-case estimate ${worst_cost:.4f} exceeds budget ${args.max_budget:.4f}")
    args.output.mkdir(parents=True, exist_ok=True)
    result_file = args.output / "results.jsonl"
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
            if (item["question_id"], strategy) in completed:
                continue
            row = {"question_id": item["question_id"], "region": item["region"], "category": item["category"],
                   "journey_number": item["journey_number"], "cutoff_date": item["game_date"], "maximum_score": item["maximum_score"], "strategy": strategy,
                   "model": args.model, "reasoning": args.reasoning, "prompt_version": PROMPT_VERSION,
                   "status": "not_run_dry_run", "retrieval_seconds": evidence["retrieval_seconds"],
                   "candidates": [], "score": None}
            if args.execute:
                import ai_solver
                effort = "medium" if strategy in ("reasoning", "combined") else args.reasoning
                historical = strategy in ("historical", "combined")
                improved = strategy == "combined"
                evidence_arg = evidence_text(evidence) if historical else ""
                call_started = time.perf_counter()
                generated = ai_solver.generate_candidates(
                    item["question_text"], item["acceptance_rule"] or "", item["region"],
                    reasoning_effort=effort, additional_evidence=evidence_arg,
                    experimental_prompt=improved,
                    return_metadata=True,
                    model=args.model,
                    max_output_tokens=args.max_output_tokens,
                )
                response_seconds = time.perf_counter() - call_started
                answers = [candidate["answer"] for candidate in generated["candidates"]]
                scored = score_candidates(item["question_id"], answers)
                input_tokens, output_tokens = generated["input_tokens"], generated["output_tokens"]
                cost = ((input_tokens or 0) * args.input_rate + (output_tokens or 0) * args.output_rate) / 1_000_000
                usage_total["input_tokens"] += input_tokens or 0
                usage_total["output_tokens"] += output_tokens or 0
                usage_total["estimated_cost_usd"] += cost
                row.update(status="complete", reasoning=effort, candidates=answers,
                           result=scored, response_seconds=response_seconds,
                           token_usage={"input": input_tokens, "output": output_tokens}, estimated_cost_usd=cost)
                observations.append({**row, **scored})
                with result_file.open("a", encoding="utf-8") as file:
                    file.write(json.dumps(row, ensure_ascii=False) + "\n")
    if result_file.exists():
        selected_ids = {item["question_id"] for item in questions}
        selected_strategy_set = set(strategies)
        observations = [json.loads(line) for line in result_file.read_text(encoding="utf-8").splitlines()
                        if line.strip()]
        observations = [row for row in observations if row.get("question_id") in selected_ids
                        and row.get("strategy") in selected_strategy_set and row.get("status") == "complete"]
    completed_rows = [r for r in observations if r.get("status") == "complete"]
    durations = sorted(r["response_seconds"] for r in completed_rows)
    def percentile(p):
        return durations[min(len(durations)-1, int((len(durations)-1)*p))] if durations else None
    summary = {"completed_api_questions": len(completed_rows), "average_question_score":
               sum(r["score"] for r in completed_rows)/len(completed_rows) if completed_rows else None,
               "score_distribution": dict(Counter(r["score"] for r in completed_rows)),
               "100_rate": sum(r["score"] == 100 for r in completed_rows)/len(completed_rows) if completed_rows else None,
               "75_plus_rate": sum(r["score"] >= 75 for r in completed_rows)/len(completed_rows) if completed_rows else None,
               "40_or_lower_rate": sum(r["score"] <= 40 for r in completed_rows)/len(completed_rows) if completed_rows else None,
               "unmatched_rate": sum(r["unmatched"] for r in completed_rows)/len(completed_rows) if completed_rows else None,
               "first_candidate_acceptance_rate": sum(r.get("accepted_position") == 1 for r in completed_rows)/len(completed_rows) if completed_rows else None,
               "average_accepted_position": (sum(r["accepted_position"] for r in completed_rows if r.get("accepted_position"))/
                                             sum(bool(r.get("accepted_position")) for r in completed_rows)) if any(r.get("accepted_position") for r in completed_rows) else None,
               "average_fraction_of_question_maximum": (sum(r["score"]/r["maximum_score"] for r in completed_rows if r.get("maximum_score"))/
                                                         sum(bool(r.get("maximum_score")) for r in completed_rows)) if any(r.get("maximum_score") for r in completed_rows) else None,
               "response_seconds_average": sum(durations)/len(durations) if durations else None,
               "response_seconds_max": max(durations) if durations else None,
               "response_seconds_p50": percentile(.5), "response_seconds_p95": percentile(.95)}
    for dimension in ("region", "category"):
        grouped = defaultdict(list)
        for row in completed_rows:
            grouped[row.get(dimension) or "uncategorised"].append(row)
        summary[f"by_{dimension}"] = {key: {"questions": len(values),
            "average_score": sum(value["score"] for value in values)/len(values),
            "100_rate": sum(value["score"] == 100 for value in values)/len(values),
            "75_plus_rate": sum(value["score"] >= 75 for value in values)/len(values),
            "40_or_lower_rate": sum(value["score"] <= 40 for value in values)/len(values),
            "unmatched_rate": sum(value["unmatched"] for value in values)/len(values)}
            for key, values in grouped.items()}
    if selected_journeys and completed_rows:
        journey_scores = defaultdict(int)
        for row in completed_rows:
            journey_scores[(row["strategy"], row["region"], row["journey_number"])] += row["score"]
        per_strategy = defaultdict(list)
        for (strategy, _region, _journey), score in journey_scores.items():
            per_strategy[strategy].append(score)
        summary["observed_complete_journey_scores"] = {strategy: {
            "journeys": len(scores), "average": sum(scores)/len(scores),
            "625_plus_rate": sum(score >= 625 for score in scores)/len(scores),
            "650_plus_rate": sum(score >= 650 for score in scores)/len(scores),
            "675_plus_rate": sum(score >= 675 for score in scores)/len(scores),
            "700_rate": sum(score >= 700 for score in scores)/len(scores)}
            for strategy, scores in per_strategy.items()}
    return {"questions": len(questions), "strategies": strategies, "planned_api_calls": planned,
            "worst_case_estimated_cost_usd": round(estimated_cost, 6), "usage": usage_total, "summary": summary,
            "dry_run": True, "retrieval_average_seconds": sum(retrieval_times)/len(retrieval_times) if retrieval_times else 0,
            "retrieval_max_seconds": max(retrieval_times, default=0), "output": str(result_file)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--questions", type=int, default=25)
    size.add_argument("--journeys", type=int, help="Benchmark whole journeys (all questions in each selected issue)")
    parser.add_argument("--regions", nargs="*", choices=["England", "Ireland", "Scotland", "Wales", "USA"])
    parser.add_argument("--strategies", nargs="+", choices=STRATEGIES)
    parser.add_argument("--seed", type=int, default=17)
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
    parser.add_argument("--max-input-tokens", type=int, default=3000)
    parser.add_argument("--max-output-tokens", type=int, default=500)
    args = parser.parse_args()
    result = run(args)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
