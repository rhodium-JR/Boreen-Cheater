"""Rebuildable local statistics and associations for the Boreen archive."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import sqlite3
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import archive_database


ANALYSIS_VERSION = "1.1.1"
DEFAULT_MIN_SUPPORT = 3
DEFAULT_TOP_PER_ANSWER = 10
DEFAULT_ANSWER_ANCHORS_PER_QUESTION = 24
DEFAULT_QUESTION_NEIGHBOURS = 20
RELATED_TEXT_THRESHOLD = 0.25
RELATED_RULE_THRESHOLD = 0.30
RELATED_ANSWER_JACCARD_THRESHOLD = 0.10
MAX_QUESTION_POSTING = 100


@dataclass
class QuestionRecord:
    """One original question occurrence with its full accepted-answer set."""

    question_id: int
    region: str
    journey_number: int
    question_number: int
    category: str | None
    question_text: str
    acceptance_rule: str
    normalised_text: str
    normalised_rule: str
    context_key: tuple[str, str]
    game_date: str | None
    answer_scores: dict[str, set[int]] = field(default_factory=dict)

    @property
    def answers(self) -> set[str]:
        return set(self.answer_scores)


@dataclass
class AnswerAccumulator:
    """Streaming metrics for one normalised answer."""

    appearances: int = 0
    score_sum: int = 0
    score_square_sum: int = 0
    minimum_score: int | None = None
    maximum_score: int | None = None
    score_counts: Counter = field(default_factory=Counter)
    answer_texts: Counter = field(default_factory=Counter)
    question_texts: set[str] = field(default_factory=set)
    regions: set[str] = field(default_factory=set)
    context_scores: dict[tuple[str, str], set[int]] = field(default_factory=lambda: defaultdict(set))
    context_score_counts: dict[tuple[str, str], Counter] = field(default_factory=lambda: defaultdict(Counter))
    first_seen: str | None = None
    most_recent: str | None = None

    def add(
        self,
        answer_text: str,
        score: int,
        question_text_key: str,
        context_key: tuple[str, str],
        region: str,
        game_date: str | None,
    ) -> None:
        self.appearances += 1
        self.score_sum += score
        self.score_square_sum += score * score
        self.minimum_score = score if self.minimum_score is None else min(self.minimum_score, score)
        self.maximum_score = score if self.maximum_score is None else max(self.maximum_score, score)
        self.score_counts[score] += 1
        self.answer_texts[answer_text] += 1
        self.question_texts.add(question_text_key)
        self.regions.add(region)
        self.context_scores[context_key].add(score)
        self.context_score_counts[context_key][score] += 1
        if game_date:
            self.first_seen = min(self.first_seen, game_date) if self.first_seen else game_date
            self.most_recent = max(self.most_recent, game_date) if self.most_recent else game_date

    def as_record(self, normalised_answer: str, *, regional: bool = False) -> dict:
        """Return the database representation of this accumulator."""
        count = self.appearances
        mean = self.score_sum / count if count else 0.0
        variance = max(0.0, self.score_square_sum / count - mean * mean) if count else 0.0
        perfect_contexts = sum(scores == {100} for scores in self.context_scores.values())
        context_100_rate = (
            sum(
                counts[100] / sum(counts.values())
                for counts in self.context_score_counts.values()
            ) / len(self.context_score_counts)
            if self.context_score_counts else 0.0
        )
        score_100 = self.score_counts[100]
        score_75_plus = sum(value for score, value in self.score_counts.items() if score >= 75)
        score_40_or_lower = sum(value for score, value in self.score_counts.items() if score <= 40)
        display_answer = sorted(
            self.answer_texts.items(), key=lambda item: (-item[1], item[0].casefold(), item[0])
        )[0][0]
        return {
            "normalised_answer": normalised_answer,
            "display_answer": display_answer,
            "total_appearances": count,
            "distinct_question_texts": len(self.question_texts),
            "distinct_question_contexts": len(self.context_scores),
            "distinct_regions": 1 if regional else len(self.regions),
            "average_score": mean,
            "minimum_score": self.minimum_score,
            "maximum_score": self.maximum_score,
            "score_stddev": math.sqrt(variance),
            "score_100_count": score_100,
            "score_100_percentage": 100 * score_100 / count if count else 0.0,
            "score_75_plus_count": score_75_plus,
            "score_75_plus_percentage": 100 * score_75_plus / count if count else 0.0,
            "score_40_or_lower_count": score_40_or_lower,
            "score_40_or_lower_percentage": 100 * score_40_or_lower / count if count else 0.0,
            "first_seen": self.first_seen,
            "most_recent": self.most_recent,
            "perfect_question_contexts": perfect_contexts,
            "perfect_context_rate": (
                perfect_contexts / len(self.context_scores) if self.context_scores else 0.0
            ),
            "distinct_context_100_rate": context_100_rate,
        }


def normalise_text(value: str | None) -> str:
    """Normalise case, Unicode compatibility forms and whitespace for matching."""
    return " ".join(unicodedata.normalize("NFKC", value or "").casefold().split())


def _archive_revision(connection: sqlite3.Connection) -> str:
    """Hash archive contents and refresh markers so same-size refreshes are seen."""
    digest = hashlib.sha256()
    queries = (
        """SELECT region, journey_number, game_date, maximum_score, question_count,
                  scrape_status
           FROM archive_journeys ORDER BY region, journey_number""",
        """SELECT q.region, q.journey_number, q.question_number, q.category,
                  q.question_text, q.acceptance_rule, q.maximum_score, q.answer_count,
                  a.answer_text, a.normalised_answer, a.score
           FROM archive_questions AS q
           JOIN archive_journeys AS j
             ON j.region=q.region AND j.journey_number=q.journey_number
           LEFT JOIN archive_answers AS a ON a.question_id=q.question_id
           ORDER BY q.region,q.journey_number,q.question_number,
                    a.normalised_answer,a.score,a.answer_text""",
    )
    for query in queries:
        for row in connection.execute(query):
            digest.update("\x1f".join("" if value is None else str(value) for value in row).encode("utf-8"))
            digest.update(b"\n")
    return digest.hexdigest()


def _metadata(connection: sqlite3.Connection, key: str) -> str | None:
    row = connection.execute(
        "SELECT value FROM analysis_metadata WHERE key = ?", (key,)
    ).fetchone()
    return row[0] if row else None


def _load_source() -> tuple[list[QuestionRecord], dict[int, QuestionRecord], dict[str, AnswerAccumulator], dict[tuple[str, str], AnswerAccumulator]]:
    """Load original questions and stream answer observations into metrics."""
    questions: list[QuestionRecord] = []
    by_id: dict[int, QuestionRecord] = {}
    global_answers: dict[str, AnswerAccumulator] = defaultdict(AnswerAccumulator)
    regional_answers: dict[tuple[str, str], AnswerAccumulator] = defaultdict(AnswerAccumulator)
    with archive_database.connect() as connection:
        question_rows = connection.execute(
            """SELECT q.question_id, q.region, q.journey_number, q.question_number,
                      q.category, q.question_text, q.acceptance_rule, j.game_date
               FROM archive_questions AS q
               JOIN archive_journeys AS j
                 ON j.region = q.region AND j.journey_number = q.journey_number
               WHERE j.scrape_status = 'success'
               ORDER BY q.question_id"""
        ).fetchall()
        for row in question_rows:
            text = row["question_text"]
            rule = row["acceptance_rule"] or ""
            normalised_text = normalise_text(text)
            normalised_rule = normalise_text(rule)
            record = QuestionRecord(
                question_id=int(row["question_id"]),
                region=row["region"],
                journey_number=int(row["journey_number"]),
                question_number=int(row["question_number"]),
                category=row["category"],
                question_text=text,
                acceptance_rule=rule,
                normalised_text=normalised_text,
                normalised_rule=normalised_rule,
                context_key=(normalised_text, normalised_rule),
                game_date=row["game_date"],
            )
            questions.append(record)
            by_id[record.question_id] = record

        answer_rows = connection.execute(
            """SELECT a.question_id, a.answer_text, a.normalised_answer, a.score
               FROM archive_answers AS a
               JOIN archive_questions AS q ON q.question_id = a.question_id
               JOIN archive_journeys AS j
                 ON j.region = q.region AND j.journey_number = q.journey_number
               WHERE j.scrape_status = 'success'
               ORDER BY a.answer_id"""
        )
        for row in answer_rows:
            question = by_id[int(row["question_id"])]
            normalised_answer = row["normalised_answer"]
            answer_text = row["answer_text"]
            score = int(row["score"])
            question.answer_scores.setdefault(normalised_answer, set()).add(score)
            global_answers[normalised_answer].add(
                answer_text, score, question.normalised_text,
                question.context_key, question.region, question.game_date,
            )
            regional_answers[(normalised_answer, question.region)].add(
                answer_text, score, question.normalised_text,
                question.context_key, question.region, question.game_date,
            )
    return questions, by_id, global_answers, regional_answers


def _tfidf_similarity(documents: dict[int, str]) -> dict[tuple[int, int], float]:
    """Compute sparse word-TF-IDF cosine similarities from token postings."""
    token_pattern = re.compile(r"[^\W_]+", re.UNICODE)
    tokenised = {
        document_id: Counter(token_pattern.findall(normalise_text(text)))
        for document_id, text in documents.items()
    }
    document_frequency: Counter = Counter()
    for counts in tokenised.values():
        document_frequency.update(counts.keys())
    document_total = max(1, len(tokenised))
    vectors: dict[int, dict[str, float]] = {}
    for document_id, counts in tokenised.items():
        weighted = {
            token: (1 + math.log(count))
            * (math.log((document_total + 1) / (document_frequency[token] + 1)) + 1)
            for token, count in counts.items()
        }
        norm = math.sqrt(sum(weight * weight for weight in weighted.values()))
        vectors[document_id] = (
            {token: weight / norm for token, weight in weighted.items()}
            if norm else {}
        )

    postings: dict[str, list[tuple[int, float]]] = defaultdict(list)
    for document_id, vector in vectors.items():
        for token, weight in vector.items():
            postings[token].append((document_id, weight))
    similarities: dict[tuple[int, int], float] = defaultdict(float)
    # Ubiquitous stop words contribute little after IDF weighting but can
    # generate nearly all O(n²) pairs. Skip only tokens in most documents.
    common_limit = max(50, int(document_total * 0.55))
    for token, entries in postings.items():
        if len(entries) > common_limit:
            continue
        for left_index, (left_id, left_weight) in enumerate(entries):
            for right_id, right_weight in entries[left_index + 1:]:
                pair = (left_id, right_id) if left_id < right_id else (right_id, left_id)
                similarities[pair] += left_weight * right_weight
    return similarities


def _answer_associations(
    questions: list[QuestionRecord],
    answer_stats: dict[str, AnswerAccumulator],
    min_support: int,
    top_per_answer: int,
    anchor_limit: int,
) -> list[dict]:
    """Find supported answer pairs using capped rare-anchor candidates."""
    pair_contexts: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for question in questions:
        candidates = [
            answer for answer in question.answers
            if len(answer_stats[answer].context_scores) >= min_support
        ]
        if len(candidates) < 2:
            continue
        candidates.sort(key=lambda answer: (len(answer_stats[answer].context_scores), answer))
        anchors = candidates[:anchor_limit]
        anchor_set = set(anchors)
        for anchor in anchors:
            for other in candidates:
                if anchor == other:
                    continue
                if other in anchor_set and anchor > other:
                    continue
                pair = tuple(sorted((anchor, other)))
                pair_contexts[pair].add(question.context_key)

    total_contexts = len({question.context_key for question in questions})
    candidates: list[dict] = []
    for (left, right), contexts in pair_contexts.items():
        support = len(contexts)
        if support < min_support:
            continue
        left_frequency = len(answer_stats[left].context_scores)
        right_frequency = len(answer_stats[right].context_scores)
        union = left_frequency + right_frequency - support
        candidates.append(
            {
                "left_answer": left,
                "right_answer": right,
                "shared_distinct_questions": support,
                "left_question_frequency": left_frequency,
                "right_question_frequency": right_frequency,
                "jaccard_similarity": support / union if union else 0.0,
                "conditional_left_to_right": support / left_frequency if left_frequency else 0.0,
                "conditional_right_to_left": support / right_frequency if right_frequency else 0.0,
                "lift": (
                    support * total_contexts / (left_frequency * right_frequency)
                    if left_frequency and right_frequency else 0.0
                ),
            }
        )

    rankings: dict[str, dict[str, int]] = defaultdict(dict)
    by_answer: dict[str, list[dict]] = defaultdict(list)
    for pair in candidates:
        by_answer[pair["left_answer"]].append(pair)
        by_answer[pair["right_answer"]].append(pair)
    for answer, pairs in by_answer.items():
        ordered = sorted(
            pairs,
            key=lambda row: (
                -row["shared_distinct_questions"], -row["lift"],
                -row["jaccard_similarity"],
                row["right_answer"] if row["left_answer"] == answer else row["left_answer"],
            ),
        )
        for rank, pair in enumerate(ordered, start=1):
            neighbour = pair["right_answer"] if pair["left_answer"] == answer else pair["left_answer"]
            rankings[answer][neighbour] = rank

    selected = []
    for pair in candidates:
        left, right = pair["left_answer"], pair["right_answer"]
        left_rank = rankings[left][right]
        right_rank = rankings[right][left]
        if left_rank <= top_per_answer or right_rank <= top_per_answer:
            selected.append({**pair, "left_rank": left_rank, "right_rank": right_rank})
    return selected


def _question_associations(questions: list[QuestionRecord]) -> list[dict]:
    """Find repeated and text/answer-supported related question occurrences."""
    question_by_id = {question.question_id: question for question in questions}
    answer_sets = {
        question.question_id: set(question.answer_scores)
        for question in questions
    }
    by_context: dict[tuple[str, str], list[int]] = defaultdict(list)
    for question in questions:
        by_context[question.context_key].append(question.question_id)
    repeated_pairs: set[tuple[int, int]] = set()
    repeated_types: dict[tuple[int, int], str] = {}
    for ids in by_context.values():
        ordered_ids = sorted(ids)
        for left_index, left_id in enumerate(ordered_ids):
            for right_id in ordered_ids[left_index + 1:]:
                pair = (left_id, right_id)
                repeated_pairs.add(pair)
                left = question_by_id[left_id]
                right = question_by_id[right_id]
                repeated_types[pair] = (
                    "exact"
                    if left.question_text == right.question_text
                    and left.acceptance_rule == right.acceptance_rule
                    else "normalised"
                )

    text_similarity = _tfidf_similarity(
        {question.question_id: question.question_text for question in questions}
    )
    rule_similarity = _tfidf_similarity(
        {question.question_id: question.acceptance_rule for question in questions}
    )

    answer_postings: dict[str, list[int]] = defaultdict(list)
    for question in questions:
        for answer in question.answers:
            answer_postings[answer].append(question.question_id)
    candidate_pairs: set[tuple[int, int]] = set(repeated_pairs)
    for question_ids in answer_postings.values():
        unique_ids = sorted(set(question_ids))
        if len(unique_ids) < 2 or len(unique_ids) > MAX_QUESTION_POSTING:
            continue
        for left_index, left_id in enumerate(unique_ids):
            for right_id in unique_ids[left_index + 1:]:
                pair = (left_id, right_id)
                candidate_pairs.add(pair)
    for pair, similarity in text_similarity.items():
        if similarity >= RELATED_TEXT_THRESHOLD:
            candidate_pairs.add(pair)
    for pair, similarity in rule_similarity.items():
        if similarity >= RELATED_RULE_THRESHOLD:
            candidate_pairs.add(pair)

    evaluated = []
    for pair in candidate_pairs:
        left = question_by_id[pair[0]]
        right = question_by_id[pair[1]]
        left_answers = answer_sets[left.question_id]
        right_answers = answer_sets[right.question_id]
        shared = left_answers & right_answers
        union_count = len(left_answers | right_answers)
        jaccard = len(shared) / union_count if union_count else 0.0
        if pair not in repeated_pairs and (
            text_similarity.get(pair, 0.0) < RELATED_TEXT_THRESHOLD
            and rule_similarity.get(pair, 0.0) < RELATED_RULE_THRESHOLD
            and jaccard < RELATED_ANSWER_JACCARD_THRESHOLD
        ):
            continue
        text_score = text_similarity.get(pair, 0.0)
        rule_score = rule_similarity.get(pair, 0.0)
        category_match = (
            left.category.casefold() == right.category.casefold()
            if left.category and right.category else None
        )
        combined = (
            0.50 * text_score + 0.25 * rule_score + 0.15 * jaccard
            + (0.10 if category_match else 0.0)
        )
        score_changes = []
        consistent = 0
        for answer in sorted(shared):
            left_scores = sorted(left.answer_scores.get(answer, set()))
            right_scores = sorted(right.answer_scores.get(answer, set()))
            if left_scores == right_scores:
                consistent += 1
            else:
                score_changes.append(
                    {"normalised_answer": answer, "scores_a": left_scores, "scores_b": right_scores}
                )
        relationship = repeated_types.get(pair, "related")
        evaluated.append(
            {
                "question_id_a": left.question_id,
                "question_id_b": right.question_id,
                "region_a": left.region,
                "region_b": right.region,
                "relationship_type": relationship,
                "similarity_score": combined,
                "text_similarity": text_score,
                "rule_similarity": rule_score,
                "category_match": None if category_match is None else int(category_match),
                "shared_answer_count": len(shared),
                "unique_answer_count_a": len(left_answers - right_answers),
                "unique_answer_count_b": len(right_answers - left_answers),
                "answer_jaccard": jaccard,
                "score_consistency": consistent / len(shared) if shared else None,
                "cross_region": int(left.region != right.region),
                "score_changes_json": json.dumps(score_changes, ensure_ascii=False),
            }
        )

    repeated = [row for row in evaluated if row["relationship_type"] != "related"]
    related = [row for row in evaluated if row["relationship_type"] == "related"]
    related_by_question: dict[int, list[dict]] = defaultdict(list)
    for row in related:
        related_by_question[row["question_id_a"]].append(row)
        related_by_question[row["question_id_b"]].append(row)
    selected_related: set[tuple[int, int]] = set()
    for pairs in related_by_question.values():
        pairs.sort(key=lambda row: (-row["similarity_score"], -row["answer_jaccard"], row["question_id_a"], row["question_id_b"]))
        selected_related.update(
            (row["question_id_a"], row["question_id_b"])
            for row in pairs[:DEFAULT_QUESTION_NEIGHBOURS]
        )
    return repeated + [
        row for row in related
        if (row["question_id_a"], row["question_id_b"]) in selected_related
    ]


def _ensure_schema() -> None:
    """Create derived tables without changing any source archive records."""
    with archive_database.connect() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS answer_statistics (
                normalised_answer TEXT PRIMARY KEY,
                display_answer TEXT NOT NULL,
                total_appearances INTEGER NOT NULL,
                distinct_question_texts INTEGER NOT NULL,
                distinct_question_contexts INTEGER NOT NULL,
                distinct_regions INTEGER NOT NULL,
                average_score REAL NOT NULL,
                minimum_score INTEGER NOT NULL,
                maximum_score INTEGER NOT NULL,
                score_stddev REAL NOT NULL,
                score_100_count INTEGER NOT NULL,
                score_100_percentage REAL NOT NULL,
                score_75_plus_count INTEGER NOT NULL,
                score_75_plus_percentage REAL NOT NULL,
                score_40_or_lower_count INTEGER NOT NULL,
                score_40_or_lower_percentage REAL NOT NULL,
                first_seen TEXT,
                most_recent TEXT,
                perfect_question_contexts INTEGER NOT NULL,
                perfect_context_rate REAL NOT NULL,
                distinct_context_100_rate REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS answer_regional_statistics (
                normalised_answer TEXT NOT NULL,
                region TEXT NOT NULL,
                total_appearances INTEGER NOT NULL,
                distinct_question_texts INTEGER NOT NULL,
                distinct_question_contexts INTEGER NOT NULL,
                average_score REAL NOT NULL,
                minimum_score INTEGER NOT NULL,
                maximum_score INTEGER NOT NULL,
                score_stddev REAL NOT NULL,
                score_100_count INTEGER NOT NULL,
                score_100_percentage REAL NOT NULL,
                score_75_plus_count INTEGER NOT NULL,
                score_75_plus_percentage REAL NOT NULL,
                score_40_or_lower_count INTEGER NOT NULL,
                score_40_or_lower_percentage REAL NOT NULL,
                first_seen TEXT,
                most_recent TEXT,
                perfect_question_contexts INTEGER NOT NULL,
                perfect_context_rate REAL NOT NULL,
                distinct_context_100_rate REAL NOT NULL,
                PRIMARY KEY (normalised_answer, region),
                FOREIGN KEY (normalised_answer) REFERENCES answer_statistics(normalised_answer)
                    ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS answer_associations (
                left_answer TEXT NOT NULL,
                right_answer TEXT NOT NULL,
                shared_distinct_questions INTEGER NOT NULL,
                left_question_frequency INTEGER NOT NULL,
                right_question_frequency INTEGER NOT NULL,
                jaccard_similarity REAL NOT NULL,
                conditional_left_to_right REAL NOT NULL,
                conditional_right_to_left REAL NOT NULL,
                lift REAL NOT NULL,
                left_rank INTEGER NOT NULL,
                right_rank INTEGER NOT NULL,
                PRIMARY KEY (left_answer, right_answer),
                FOREIGN KEY (left_answer) REFERENCES answer_statistics(normalised_answer)
                    ON DELETE CASCADE,
                FOREIGN KEY (right_answer) REFERENCES answer_statistics(normalised_answer)
                    ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS question_associations (
                question_id_a INTEGER NOT NULL,
                question_id_b INTEGER NOT NULL,
                region_a TEXT NOT NULL,
                region_b TEXT NOT NULL,
                relationship_type TEXT NOT NULL,
                similarity_score REAL NOT NULL,
                text_similarity REAL NOT NULL,
                rule_similarity REAL NOT NULL,
                category_match INTEGER,
                shared_answer_count INTEGER NOT NULL,
                unique_answer_count_a INTEGER NOT NULL,
                unique_answer_count_b INTEGER NOT NULL,
                answer_jaccard REAL NOT NULL,
                score_consistency REAL,
                cross_region INTEGER NOT NULL,
                score_changes_json TEXT NOT NULL,
                PRIMARY KEY (question_id_a, question_id_b),
                FOREIGN KEY (question_id_a) REFERENCES archive_questions(question_id)
                    ON DELETE CASCADE,
                FOREIGN KEY (question_id_b) REFERENCES archive_questions(question_id)
                    ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS analysis_metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_answer_stats_versatility
                ON answer_statistics(distinct_question_contexts, score_100_percentage);
            CREATE INDEX IF NOT EXISTS idx_answer_regional_region
                ON answer_regional_statistics(region, distinct_question_contexts);
            CREATE INDEX IF NOT EXISTS idx_answer_associations_support
                ON answer_associations(shared_distinct_questions DESC, lift DESC);
            CREATE INDEX IF NOT EXISTS idx_question_associations_type
                ON question_associations(relationship_type, similarity_score DESC);
            """
        )
        for table in ("answer_statistics", "answer_regional_statistics"):
            columns = {
                row["name"] for row in connection.execute(f"PRAGMA table_info({table})")
            }
            if "distinct_context_100_rate" not in columns:
                connection.execute(
                    f"ALTER TABLE {table} ADD COLUMN distinct_context_100_rate REAL NOT NULL DEFAULT 0"
                )


def _insert_rows(connection: sqlite3.Connection, table: str, columns: tuple[str, ...], rows: Iterable[dict]) -> None:
    """Insert dictionaries into a known derived table in batches."""
    placeholders = ",".join("?" for _ in columns)
    sql = f"INSERT INTO {table} ({','.join(columns)}) VALUES ({placeholders})"
    connection.executemany(sql, ([row[column] for column in columns] for row in rows))


def _replace_derived(
    revision: str,
    config: dict,
    global_records: list[dict],
    regional_records: list[dict],
    answer_pairs: list[dict],
    question_pairs: list[dict],
    started_at: float,
) -> None:
    """Atomically replace all derived rows and record their source revision."""
    completed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with archive_database.connect() as connection:
        if _archive_revision(connection) != revision:
            raise RuntimeError("Archive changed during analysis; previous derived results were preserved")
        connection.execute("DELETE FROM question_associations")
        connection.execute("DELETE FROM answer_associations")
        connection.execute("DELETE FROM answer_regional_statistics")
        connection.execute("DELETE FROM answer_statistics")
        _insert_rows(
            connection,
            "answer_statistics",
            (
                "normalised_answer", "display_answer", "total_appearances",
                "distinct_question_texts", "distinct_question_contexts", "distinct_regions",
                "average_score", "minimum_score", "maximum_score", "score_stddev",
                "score_100_count", "score_100_percentage", "score_75_plus_count",
                "score_75_plus_percentage", "score_40_or_lower_count",
                "score_40_or_lower_percentage", "first_seen", "most_recent",
                "perfect_question_contexts", "perfect_context_rate", "distinct_context_100_rate",
            ),
            global_records,
        )
        _insert_rows(
            connection,
            "answer_regional_statistics",
            (
                "normalised_answer", "region", "total_appearances", "distinct_question_texts",
                "distinct_question_contexts", "average_score", "minimum_score", "maximum_score",
                "score_stddev", "score_100_count", "score_100_percentage", "score_75_plus_count",
                "score_75_plus_percentage", "score_40_or_lower_count", "score_40_or_lower_percentage",
                "first_seen", "most_recent", "perfect_question_contexts", "perfect_context_rate",
                "distinct_context_100_rate",
            ),
            regional_records,
        )
        _insert_rows(
            connection,
            "answer_associations",
            (
                "left_answer", "right_answer", "shared_distinct_questions",
                "left_question_frequency", "right_question_frequency", "jaccard_similarity",
                "conditional_left_to_right", "conditional_right_to_left", "lift", "left_rank", "right_rank",
            ),
            answer_pairs,
        )
        _insert_rows(
            connection,
            "question_associations",
            (
                "question_id_a", "question_id_b", "region_a", "region_b", "relationship_type",
                "similarity_score", "text_similarity", "rule_similarity", "category_match",
                "shared_answer_count", "unique_answer_count_a", "unique_answer_count_b",
                "answer_jaccard", "score_consistency", "cross_region", "score_changes_json",
            ),
            question_pairs,
        )
        database_size = connection.execute(
            "PRAGMA page_count"
        ).fetchone()[0] * connection.execute("PRAGMA page_size").fetchone()[0]
        try:
            derived_storage = connection.execute(
                """SELECT COALESCE(SUM(pgsize), 0) FROM dbstat
                   WHERE name IN ('answer_statistics','answer_regional_statistics',
                                  'answer_associations','question_associations','analysis_metadata')"""
            ).fetchone()[0]
            storage_method = "SQLite dbstat"
        except sqlite3.OperationalError:
            all_derived_rows = global_records + regional_records + answer_pairs + question_pairs
            derived_storage = sum(
                24 + sum(len(str(value).encode("utf-8")) + 1 for value in row.values())
                for row in all_derived_rows
            )
            storage_method = "logical payload estimate"
        metadata = {
            "analysis_version": ANALYSIS_VERSION,
            "archive_revision": revision,
            "analysis_config": json.dumps(config, sort_keys=True),
            "completed_at": completed_at,
            "runtime_seconds": f"{time.perf_counter() - started_at:.6f}",
            "unique_answers": str(len(global_records)),
            "regional_answer_rows": str(len(regional_records)),
            "answer_association_rows": str(len(answer_pairs)),
            "question_association_rows": str(len(question_pairs)),
            "archive_database_size_bytes": str(database_size),
            "derived_storage_bytes": str(derived_storage),
            "derived_storage_method": storage_method,
        }
        connection.executemany(
            "INSERT INTO analysis_metadata(key,value) VALUES (?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            list(metadata.items()),
        )


def _export_csvs(export_dir: Path) -> None:
    """Export derived records and original answer contexts for manual review."""
    export_dir.mkdir(parents=True, exist_ok=True)
    with archive_database.connect() as connection:
        exports = {
            "answer_statistics.csv": (
                "SELECT * FROM answer_statistics ORDER BY distinct_question_contexts DESC, total_appearances DESC",
                None,
            ),
            "answer_regional_statistics.csv": (
                "SELECT r.*, s.display_answer FROM answer_regional_statistics r "
                "JOIN answer_statistics s USING(normalised_answer) ORDER BY region, total_appearances DESC",
                None,
            ),
            "answer_associations.csv": (
                "SELECT a.*, l.display_answer AS left_display_answer, r.display_answer AS right_display_answer "
                "FROM answer_associations a JOIN answer_statistics l ON l.normalised_answer=a.left_answer "
                "JOIN answer_statistics r ON r.normalised_answer=a.right_answer "
                "ORDER BY shared_distinct_questions DESC, lift DESC",
                None,
            ),
            "question_associations.csv": (
                "SELECT a.*, qa.question_text AS question_text_a, qa.acceptance_rule AS rule_a, qa.category AS category_a, "
                "qa.journey_number AS journey_a, qa.question_number AS number_a, "
                "qb.question_text AS question_text_b, qb.acceptance_rule AS rule_b, qb.category AS category_b, "
                "qb.journey_number AS journey_b, qb.question_number AS number_b "
                "FROM question_associations a JOIN archive_questions qa ON qa.question_id=a.question_id_a "
                "JOIN archive_questions qb ON qb.question_id=a.question_id_b "
                "ORDER BY relationship_type, similarity_score DESC",
                None,
            ),
            "answer_contexts.csv": (
                "SELECT a.normalised_answer, a.answer_text, a.score, q.region, q.journey_number, "
                "j.game_date, q.question_number, q.category, q.question_text, q.acceptance_rule "
                "FROM archive_answers a JOIN archive_questions q ON q.question_id=a.question_id "
                "JOIN archive_journeys j ON j.region=q.region AND j.journey_number=q.journey_number "
                "WHERE j.scrape_status='success' ORDER BY a.normalised_answer,q.region,q.journey_number,q.question_number",
                None,
            ),
        }
        for filename, (query, _) in exports.items():
            cursor = connection.execute(query)
            columns = [description[0] for description in cursor.description]
            with (export_dir / filename).open("w", newline="", encoding="utf-8-sig") as file:
                writer = csv.writer(file)
                writer.writerow(columns)
                writer.writerows(cursor)


def run_analysis(
    *,
    force: bool = False,
    min_support: int = DEFAULT_MIN_SUPPORT,
    top_per_answer: int = DEFAULT_TOP_PER_ANSWER,
    answer_anchors_per_question: int = DEFAULT_ANSWER_ANCHORS_PER_QUESTION,
    export_dir: str | Path | None = None,
    print_summary: bool = True,
) -> dict:
    """Build analytical tables if archive data or analysis settings changed."""
    if min_support < 2:
        raise ValueError("Minimum association support must be at least two questions")
    if top_per_answer < 1 or answer_anchors_per_question < 1:
        raise ValueError("Association limits must be positive")
    started = time.perf_counter()
    _ensure_schema()
    config = {
        "min_support": min_support,
        "top_per_answer": top_per_answer,
        "answer_anchors_per_question": answer_anchors_per_question,
        "question_neighbours": DEFAULT_QUESTION_NEIGHBOURS,
    }
    with archive_database.connect() as connection:
        revision = _archive_revision(connection)
        is_current = (
            _metadata(connection, "archive_revision") == revision
            and _metadata(connection, "analysis_version") == ANALYSIS_VERSION
            and _metadata(connection, "analysis_config") == json.dumps(config, sort_keys=True)
        )

    rebuilt = force or not is_current
    if rebuilt:
        questions, _, answer_accumulators, regional_accumulators = _load_source()
        global_records = [
            accumulator.as_record(answer)
            for answer, accumulator in answer_accumulators.items()
        ]
        regional_records = [
            {"region": region, **accumulator.as_record(answer, regional=True)}
            for (answer, region), accumulator in regional_accumulators.items()
        ]
        answer_pairs = _answer_associations(
            questions, answer_accumulators, min_support,
            top_per_answer, answer_anchors_per_question,
        )
        question_pairs = _question_associations(questions)
        _replace_derived(
            revision, config, global_records, regional_records,
            answer_pairs, question_pairs, started,
        )

    if export_dir is not None:
        _export_csvs(Path(export_dir))
    report = summary_report(print_output=print_summary)
    report["rebuilt"] = rebuilt
    report["runtime_seconds"] = time.perf_counter() - started
    return report


def summary_report(top: int = 10, *, print_output: bool = True) -> dict:
    """Return and print a readable summary of the last successful analysis."""
    _ensure_schema()
    with archive_database.connect() as connection:
        metadata = {row["key"]: row["value"] for row in connection.execute("SELECT key,value FROM analysis_metadata")}
        if not metadata:
            return {"rebuilt": False, "unique_answers": 0}
        answer_counts = connection.execute(
            """SELECT COUNT(*) AS all_answers,
                      SUM(CASE WHEN distinct_question_contexts >= 2 THEN 1 ELSE 0 END) AS reusable,
                      SUM(CASE WHEN distinct_question_contexts >= 5 THEN 1 ELSE 0 END) AS versatile,
                      SUM(CASE WHEN distinct_question_contexts >= 5 AND perfect_question_contexts >= 5 THEN 1 ELSE 0 END) AS consistently_perfect,
                      SUM(CASE WHEN distinct_question_contexts >= 5 AND distinct_context_100_rate >= 0.9 THEN 1 ELSE 0 END) AS high_100_rate
               FROM answer_statistics"""
        ).fetchone()
        highest = connection.execute(
            """SELECT display_answer, total_appearances, distinct_question_contexts,
                      average_score, score_100_percentage, perfect_question_contexts,
                      distinct_context_100_rate
               FROM answer_statistics WHERE distinct_question_contexts >= 2
               ORDER BY distinct_question_contexts DESC, distinct_context_100_rate DESC,
                        average_score DESC, display_answer LIMIT ?""",
            (top,),
        ).fetchall()
        associations = connection.execute(
            """SELECT l.display_answer AS left_answer,r.display_answer AS right_answer,
                      shared_distinct_questions,jaccard_similarity,
                      conditional_left_to_right,conditional_right_to_left,lift
               FROM answer_associations a
               JOIN answer_statistics l ON l.normalised_answer=a.left_answer
               JOIN answer_statistics r ON r.normalised_answer=a.right_answer
               ORDER BY shared_distinct_questions DESC,lift DESC,jaccard_similarity DESC LIMIT ?""",
            (top,),
        ).fetchall()
        question_counts = {
            row["relationship_type"]: int(row["n"])
            for row in connection.execute(
                "SELECT relationship_type,COUNT(*) n FROM question_associations GROUP BY relationship_type"
            )
        }
        repeated_question_associations = connection.execute(
            """SELECT a.relationship_type, a.similarity_score, a.text_similarity,
                      a.answer_jaccard, a.shared_answer_count, a.cross_region,
                      qa.region AS region_a, qa.journey_number AS journey_a,
                      qa.question_text AS text_a, qa.acceptance_rule AS rule_a,
                      qb.region AS region_b, qb.journey_number AS journey_b,
                      qb.question_text AS text_b, qb.acceptance_rule AS rule_b
               FROM question_associations AS a
               JOIN archive_questions AS qa ON qa.question_id=a.question_id_a
               JOIN archive_questions AS qb ON qb.question_id=a.question_id_b
               WHERE a.relationship_type IN ('exact','normalised')
               ORDER BY a.similarity_score DESC,a.shared_answer_count DESC
               LIMIT ?""",
            (top,),
        ).fetchall()
        related_question_associations = connection.execute(
            """SELECT a.relationship_type, a.similarity_score, a.text_similarity,
                      a.answer_jaccard, a.shared_answer_count, a.cross_region,
                      qa.region AS region_a, qa.journey_number AS journey_a,
                      qa.question_text AS text_a, qa.acceptance_rule AS rule_a,
                      qb.region AS region_b, qb.journey_number AS journey_b,
                      qb.question_text AS text_b, qb.acceptance_rule AS rule_b
               FROM question_associations AS a
               JOIN archive_questions AS qa ON qa.question_id=a.question_id_a
               JOIN archive_questions AS qb ON qb.question_id=a.question_id_b
               WHERE a.relationship_type='related'
               ORDER BY a.similarity_score DESC,a.answer_jaccard DESC
               LIMIT ?""",
            (top,),
        ).fetchall()
        report = {
            "unique_answers": int(answer_counts["all_answers"] or 0),
            "reusable_answers": int(answer_counts["reusable"] or 0),
            "versatile_answers": int(answer_counts["versatile"] or 0),
            "consistently_perfect_answers": int(answer_counts["consistently_perfect"] or 0),
            "high_100_rate_answers": int(answer_counts["high_100_rate"] or 0),
            "top_answers": [dict(row) for row in highest],
            "top_associations": [dict(row) for row in associations],
            "question_associations": question_counts,
            "repeated_question_associations": [dict(row) for row in repeated_question_associations],
            "related_question_associations": [dict(row) for row in related_question_associations],
            "analysis_version": metadata.get("analysis_version"),
            "completed_at": metadata.get("completed_at"),
            "source_revision": metadata.get("archive_revision"),
            "recorded_runtime_seconds": float(metadata.get("runtime_seconds", 0)),
            "archive_database_size_bytes": int(metadata.get("archive_database_size_bytes", 0)),
            "derived_storage_bytes": metadata.get("derived_storage_bytes"),
            "derived_storage_method": metadata.get("derived_storage_method"),
        }

    if print_output:
        print("\n========== HISTORICAL KNOWLEDGE ANALYSIS ==========")
        print(f"Unique normalised answers: {report['unique_answers']:,}")
        print(f"Reusable answers (2+ distinct question contexts): {report['reusable_answers']:,}")
        print(f"Versatile answers (5+ distinct question contexts): {report['versatile_answers']:,}")
        print(f"Consistently perfect (5+ contexts, all 100): {report['consistently_perfect_answers']:,}")
        print(f"High 100-point rate (5+ contexts, >=90%): {report['high_100_rate_answers']:,}")
        print("Highest-ranking versatile answers:")
        for answer in report["top_answers"]:
            print(
                f"  {answer['display_answer']}: {answer['distinct_question_contexts']} contexts, "
                f"{answer['score_100_percentage']:.1f}% 100-point, avg {answer['average_score']:.1f}"
            )
        print("Strongest answer associations:")
        for pair in report["top_associations"]:
            print(
                f"  {pair['left_answer']} + {pair['right_answer']}: "
                f"support {pair['shared_distinct_questions']}, Jaccard {pair['jaccard_similarity']:.3f}, "
                f"lift {pair['lift']:.2f}"
            )
        print(f"Question matches: {report['question_associations'] or 'none'}")
        print("Repeated question examples:")
        for pair in report["repeated_question_associations"]:
            print(
                f"  {pair['relationship_type']} ({pair['region_a']} #{pair['journey_a']:03d} / "
                f"{pair['region_b']} #{pair['journey_b']:03d}, "
                f"{pair['shared_answer_count']} shared answers): "
                f"{pair['text_a']} / {pair['text_b']}"
            )
        print("Related question examples:")
        for pair in report["related_question_associations"]:
            print(
                f"  similarity {pair['similarity_score']:.3f}, "
                f"answer Jaccard {pair['answer_jaccard']:.3f}, "
                f"{pair['shared_answer_count']} shared answers: "
                f"{pair['text_a']} / {pair['text_b']} "
                f"(rules: {(pair['rule_a'] or 'none')[:90]} / {(pair['rule_b'] or 'none')[:90]})"
            )
        print(
            f"Analysis runtime: {report['recorded_runtime_seconds']:.2f}s; "
            f"database {report['archive_database_size_bytes'] / (1024 * 1024):.1f} MiB; "
            f"derived tables ~{int(report['derived_storage_bytes'] or 0):,} bytes "
            f"({report['derived_storage_method']})"
        )
    return report


def build_argument_parser() -> argparse.ArgumentParser:
    """Build the independent analysis command-line interface."""
    parser = argparse.ArgumentParser(
        description="Build or inspect local historical answer and question analysis."
    )
    parser.add_argument("--force", action="store_true", help="rebuild even if the archive revision is unchanged")
    parser.add_argument("--min-support", type=int, default=DEFAULT_MIN_SUPPORT)
    parser.add_argument("--top-per-answer", type=int, default=DEFAULT_TOP_PER_ANSWER)
    parser.add_argument("--answer-anchors-per-question", type=int, default=DEFAULT_ANSWER_ANCHORS_PER_QUESTION)
    parser.add_argument("--export-dir", type=Path, help="write derived CSVs and answer contexts to this directory")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the independent analysis rebuild and summary."""
    args = build_argument_parser().parse_args(argv)
    run_analysis(
        force=args.force,
        min_support=args.min_support,
        top_per_answer=args.top_per_answer,
        answer_anchors_per_question=args.answer_anchors_per_question,
        export_dir=args.export_dir,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
