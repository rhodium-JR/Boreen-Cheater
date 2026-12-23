"""Cutoff-aware local retrieval of historical Boreen answer evidence."""

from __future__ import annotations

import math
import re
import sqlite3
import time
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass

import archive_database


TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


def normalise(value: str | None) -> str:
    value = unicodedata.normalize("NFKC", value or "").casefold()
    value = re.sub(r"[^\w\s]", "", value, flags=re.UNICODE)
    return " ".join(value.split())


def tokens(value: str | None) -> set[str]:
    return set(TOKEN_RE.findall(normalise(value)))


def cosine(left: str, right: str) -> float:
    """Small-document TF-IDF cosine approximation for query-to-document use."""
    a, b = Counter(TOKEN_RE.findall(normalise(left))), Counter(TOKEN_RE.findall(normalise(right)))
    if not a or not b:
        return 0.0
    overlap = set(a) & set(b)
    return sum((1 + math.log(a[t])) * (1 + math.log(b[t])) for t in overlap) / math.sqrt(
        sum((1 + math.log(v)) ** 2 for v in a.values()) *
        sum((1 + math.log(v)) ** 2 for v in b.values())
    )


@dataclass(frozen=True)
class RetrievalLimits:
    questions: int = 5
    high_candidates: int = 20
    low_candidates: int = 10
    associated_candidates: int = 10


def retrieve(question: str, acceptance_rule: str = "", region: str = "England",
             category: str | None = None, cutoff_date: str | None = None,
             exclude_journey: tuple[str, int] | None = None,
             limits: RetrievalLimits = RetrievalLimits()) -> dict:
    """Return ranked evidence using only successful archives before cutoff_date.

    `exclude_journey` is intended for benchmarking and excludes all target-issue
    records even when their game date is missing or malformed.
    """
    started = time.perf_counter()
    target_text, target_rule = normalise(question), normalise(acceptance_rule)
    with archive_database.connect() as db:
        rows = db.execute(
            """SELECT q.question_id,q.region,q.journey_number,q.question_number,q.category,
                      q.question_text,q.acceptance_rule,j.game_date
               FROM archive_questions q JOIN archive_journeys j
                 ON j.region=q.region AND j.journey_number=q.journey_number
               WHERE j.scrape_status='success'
                 AND (? IS NOT NULL AND j.game_date IS NOT NULL AND j.game_date < ?)
               ORDER BY q.question_id""", (cutoff_date, cutoff_date)
        ).fetchall()
        questions = {}
        for row in rows:
            if exclude_journey and (row["region"], row["journey_number"]) == exclude_journey:
                continue
            qid = row["question_id"]
            if qid not in questions:
                text, rule = row["question_text"], row["acceptance_rule"] or ""
                text_norm, rule_norm = normalise(text), normalise(rule)
                exact = text == question and rule == acceptance_rule
                same = text_norm == target_text and rule_norm == target_rule
                text_score = cosine(question, text)
                rule_score = cosine(acceptance_rule, rule)
                category_match = bool(category and row["category"] and category.casefold() == row["category"].casefold())
                score = (0.68 * text_score + 0.22 * rule_score + 0.10 * category_match)
                if same:
                    score = 1.0
                elif text_norm == target_text:
                    score = max(score, 0.92)
                questions[qid] = {"question_id": qid, "region": row["region"], "journey_number": row["journey_number"],
                                  "question_number": row["question_number"], "question_text": text,
                                  "acceptance_rule": rule, "category": row["category"], "game_date": row["game_date"],
                                  "exact_match": exact, "normalised_match": same, "relevance": score,
                                  "answers": defaultdict(list)}

        eligible = [q for q in questions.values() if q["relevance"] >= 0.12]
        eligible.sort(key=lambda q: (not q["exact_match"], not q["normalised_match"],
                                     -q["relevance"], q["game_date"] or ""), reverse=False)
        relevant = eligible[:limits.questions]
        if relevant:
            ids = [q["question_id"] for q in relevant]
            placeholders = ",".join("?" for _ in ids)
            for answer in db.execute(
                f"SELECT question_id,answer_text,normalised_answer,score FROM archive_answers WHERE question_id IN ({placeholders})",
                ids,
            ):
                questions[answer["question_id"]]["answers"][answer["normalised_answer"]].append(
                    {"answer": answer["answer_text"], "score": answer["score"]})
        # Aggregate only evidence from selected, relevant prior question contexts.
        stats = defaultdict(lambda: {"display": "", "scores": [], "contexts": set(), "regions": Counter(), "high": 0, "low": 0})
        for q in relevant:
            for norm, observations in q["answers"].items():
                item = stats[norm]
                item["contexts"].add((q["question_text"].casefold(), (q["acceptance_rule"] or "").casefold()))
                item["regions"][q["region"]] += 1
                for obs in observations:
                    item["display"] = item["display"] or obs["answer"]
                    item["scores"].append(obs["score"])
                    item["high"] += obs["score"] >= 75
                    item["low"] += obs["score"] <= 40
        def rank(norm, item):
            scores = item["scores"]
            region_bonus = 0.04 if item["regions"].get(region) else 0
            context_bonus = min(0.08, max(0, len(item["contexts"])-1) * 0.02)
            return (sum(scores) / len(scores) / 100) * 0.35 + sum(s >= 75 for s in scores) / len(scores) * 0.35 + region_bonus + context_bonus
        ordered = sorted(stats.items(), key=lambda pair: (-rank(*pair), pair[0]))
        high = [{"normalised_answer": n, "answer": d["display"], "mean_score": sum(d["scores"])/len(d["scores"]),
                 "supporting_contexts": len(d["contexts"]), "relevant_score": rank(n,d),
                 "regional_support": bool(d["regions"].get(region))}
                for n,d in ordered if d["scores"] and sum(s >= 75 for s in d["scores"]) > 0][:limits.high_candidates]
        low_order = sorted(((n,d) for n,d in stats.items() if d["low"]),
                           key=lambda pair: (-sum(s <= 40 for s in pair[1]["scores"])/len(pair[1]["scores"]), -rank(*pair), pair[0]))
        low = [{"normalised_answer": n, "answer": d["display"], "low_score_rate": d["low"]/len(d["scores"]),
                "supporting_contexts": len(d["contexts"])} for n,d in low_order[:limits.low_candidates]]

        # Association expansion only from top relevant answers and with cutoff-safe co-occurrence.
        seeds = {row["normalised_answer"] for row in high[:min(5, len(high))]}
        associations = defaultdict(lambda: {"support": 0, "examples": set()})
        for q in eligible:
            answers = set(q["answers"])
            for seed in seeds & answers:
                for other in answers - seeds:
                    associations[other]["support"] += 1
                    associations[other]["examples"].add(q["question_id"])
        high_keys = {row["normalised_answer"] for row in high}
        assoc = [{"normalised_answer": n, "answer": next((o["answer"] for q in eligible for k,os in q["answers"].items() if k == n for o in os), n),
                  "shared_questions": len(v["examples"])}
                 for n,v in associations.items() if len(v["examples"]) >= 2 and n not in high_keys]
        assoc.sort(key=lambda x: (-x["shared_questions"], x["normalised_answer"]))
        associated = assoc[:limits.associated_candidates]
    return {"question_matches": [{k:v for k,v in q.items() if k != "answers"} for q in relevant],
            "high_scoring_candidates": high, "low_scoring_candidates": low,
            "associated_candidates": associated, "retrieval_seconds": time.perf_counter()-started,
            "cutoff_date": cutoff_date}


def evidence_text(evidence: dict) -> str:
    """Render compact, bounded evidence for an experimental prompt."""
    lines = ["Historical evidence (use only when the question and rule are relevant):"]
    for q in evidence["question_matches"]:
        lines.append(f"- {q['region']} #{q['journey_number']:03}: {q['question_text']} [relevance {q['relevance']:.2f}]")
    for candidate in evidence["high_scoring_candidates"]:
        lines.append(f"- Strong historical answer: {candidate['answer']} ({candidate['mean_score']:.0f} average; {candidate['supporting_contexts']} contexts)")
    if evidence["low_scoring_candidates"]:
        lines.append("Answers with low scores on these relevant questions: " + ", ".join(x["answer"] for x in evidence["low_scoring_candidates"]))
    if evidence["associated_candidates"]:
        lines.append("Related accepted answers (association only): " + ", ".join(x["answer"] for x in evidence["associated_candidates"]))
    return "\n".join(lines)


def retrieve_experimental(question: str, acceptance_rule: str = "", region: str = "England",
                          category: str | None = None, cutoff_date: str | None = None,
                          exclude_journey: tuple[str, int] | None = None,
                          limits: RetrievalLimits = RetrievalLimits(),
                          confidence_threshold: float = 0.18) -> dict:
    """Return confidence-gated, provenance-preserving historical evidence.

    This experimental path uses only pre-cutoff questions, IDF-weighted token
    overlap, regional/category signals and relevance-weighted answer ranking.
    A low-confidence query abstains. The production ``retrieve`` stays intact.
    """
    started = time.perf_counter()
    target_tokens = tokens(question)
    target_rule_tokens = tokens(acceptance_rule)
    if not cutoff_date or not target_tokens:
        return {"question_matches": [], "high_scoring_candidates": [],
                "low_scoring_candidates": [], "associated_candidates": [],
                "retrieval_seconds": time.perf_counter() - started,
                "cutoff_date": cutoff_date, "confidence": 0.0, "abstained": True}
    with archive_database.connect() as db:
        rows = db.execute(
            """SELECT q.question_id,q.region,q.journey_number,q.question_number,q.category,
                      q.question_text,q.acceptance_rule,j.game_date
               FROM archive_questions q JOIN archive_journeys j
                 ON j.region=q.region AND j.journey_number=q.journey_number
               WHERE j.scrape_status='success' AND j.game_date IS NOT NULL AND j.game_date < ?
               ORDER BY q.question_id""", (cutoff_date,)).fetchall()
        docs = []
        df = Counter()
        for row in rows:
            if exclude_journey and (row["region"], row["journey_number"]) == exclude_journey:
                continue
            terms = tokens(row["question_text"])
            rule_terms = tokens(row["acceptance_rule"])
            df.update(terms | rule_terms)
            docs.append((row, terms, rule_terms))
        n_docs = max(1, len(docs))
        def weighted_cosine(left: set[str], right: set[str]) -> float:
            if not left or not right:
                return 0.0
            weights = {t: math.log(1 + n_docs / (1 + df[t])) for t in left | right}
            numerator = sum(weights[t] ** 2 for t in left & right)
            denom = math.sqrt(sum(weights[t] ** 2 for t in left) * sum(weights[t] ** 2 for t in right))
            return numerator / denom if denom else 0.0
        matches = []
        qnorm, rnorm = normalise(question), normalise(acceptance_rule)
        for row, terms, rule_terms in docs:
            text_sim = weighted_cosine(target_tokens, terms)
            rule_sim = weighted_cosine(target_rule_tokens, rule_terms)
            exact = row["question_text"] == question and (row["acceptance_rule"] or "") == acceptance_rule
            normal_match = normalise(row["question_text"]) == qnorm and normalise(row["acceptance_rule"]) == rnorm
            region_factor = 1.0 if row["region"] == region else 0.84
            category_match = bool(category and row["category"] and category.casefold() == row["category"].casefold())
            base = min(1.0, 0.78 * text_sim + 0.16 * rule_sim + 0.06 * category_match)
            relevance = 1.0 if exact or normal_match else base * region_factor
            if relevance >= confidence_threshold:
                matches.append({"question_id": row["question_id"], "region": row["region"],
                    "journey_number": row["journey_number"], "question_number": row["question_number"],
                    "question_text": row["question_text"], "acceptance_rule": row["acceptance_rule"],
                    "category": row["category"], "game_date": row["game_date"],
                    "exact_match": exact, "normalised_match": normal_match, "relevance": relevance})
        matches.sort(key=lambda q: (-q["relevance"], q["region"] != region, q["game_date"] or ""))
        selected = matches[:limits.questions]
        answer_stats = defaultdict(lambda: {"display": "", "obs": [], "contexts": set(), "provenance": []})
        if selected:
            ids = [q["question_id"] for q in selected]
            marks = ",".join("?" for _ in ids)
            for a in db.execute(f"SELECT question_id,answer_text,normalised_answer,score FROM archive_answers WHERE question_id IN ({marks})", ids):
                q = next(q for q in selected if q["question_id"] == a["question_id"])
                item = answer_stats[a["normalised_answer"]]
                item["display"] = item["display"] or a["answer_text"]
                item["obs"].append((a["score"], q["relevance"]))
                item["contexts"].add((q["question_text"], q["acceptance_rule"] or ""))
                item["provenance"].append({"region": q["region"], "journey_number": q["journey_number"],
                    "question_id": q["question_id"], "question_text": q["question_text"],
                    "relevance": q["relevance"], "score": a["score"]})
        ranked = []
        for key, item in answer_stats.items():
            weight = sum(rel for _, rel in item["obs"])
            mean = sum(score * rel for score, rel in item["obs"]) / weight
            high_rate = sum(rel for score, rel in item["obs"] if score >= 75) / weight
            rank = 0.68 * mean / 100 + 0.32 * high_rate
            ranked.append({"normalised_answer": key, "answer": item["display"], "mean_score": mean,
                "high_score_rate": high_rate, "supporting_contexts": len(item["contexts"]),
                "relevant_score": rank, "provenance": item["provenance"]})
        ranked.sort(key=lambda x: (-x["relevant_score"], -x["supporting_contexts"], x["normalised_answer"]))
    confidence = selected[0]["relevance"] if selected else 0.0
    abstain = confidence < confidence_threshold
    return {"question_matches": selected,
        "high_scoring_candidates": [] if abstain else ranked[:limits.high_candidates],
        "low_scoring_candidates": [], "associated_candidates": [],
        "retrieval_seconds": time.perf_counter() - started, "cutoff_date": cutoff_date,
        "confidence": confidence, "abstained": abstain}
