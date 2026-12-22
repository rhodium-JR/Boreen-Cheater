"""SQLite storage for the independently collected Boreen answer archive."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


DB_PATH = Path("data") / "archive.db"


def utc_now() -> str:
    """Return an ISO 8601 UTC timestamp."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Open an archive database connection and always close it."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialise() -> None:
    """Create the archive schema and indexes when they are first needed."""
    with connect() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS archive_journeys (
                region TEXT NOT NULL,
                journey_number INTEGER NOT NULL,
                game_date TEXT,
                source_url TEXT NOT NULL,
                maximum_score INTEGER,
                question_count INTEGER NOT NULL DEFAULT 0,
                scraped_at TEXT,
                scrape_status TEXT NOT NULL,
                last_attempt_at TEXT,
                last_error TEXT,
                PRIMARY KEY (region, journey_number)
            );

            CREATE TABLE IF NOT EXISTS archive_questions (
                question_id INTEGER PRIMARY KEY,
                region TEXT NOT NULL,
                journey_number INTEGER NOT NULL,
                question_number INTEGER NOT NULL,
                category TEXT,
                question_text TEXT NOT NULL,
                acceptance_rule TEXT,
                maximum_score INTEGER NOT NULL,
                answer_count INTEGER NOT NULL,
                UNIQUE (region, journey_number, question_number),
                FOREIGN KEY (region, journey_number)
                    REFERENCES archive_journeys(region, journey_number)
                    ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS archive_answers (
                answer_id INTEGER PRIMARY KEY,
                question_id INTEGER NOT NULL,
                answer_text TEXT NOT NULL,
                normalised_answer TEXT NOT NULL,
                score INTEGER NOT NULL,
                UNIQUE (question_id, normalised_answer, score),
                FOREIGN KEY (question_id) REFERENCES archive_questions(question_id)
                    ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS archive_scrape_attempts (
                attempt_id INTEGER PRIMARY KEY,
                region TEXT NOT NULL,
                journey_number INTEGER NOT NULL,
                source_url TEXT NOT NULL,
                attempted_at TEXT NOT NULL,
                scrape_status TEXT NOT NULL,
                error_message TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_archive_journeys_status
                ON archive_journeys(scrape_status, region, journey_number);
            CREATE INDEX IF NOT EXISTS idx_archive_questions_region
                ON archive_questions(region, journey_number, question_number);
            CREATE INDEX IF NOT EXISTS idx_archive_answers_score
                ON archive_answers(score);
            CREATE INDEX IF NOT EXISTS idx_archive_attempts_region
                ON archive_scrape_attempts(region, journey_number, attempted_at);
            """
        )


def journey_record(region: str, journey_number: int) -> sqlite3.Row | None:
    """Return the stored record for a journey, if one exists."""
    with connect() as connection:
        return connection.execute(
            "SELECT * FROM archive_journeys WHERE region = ? AND journey_number = ?",
            (region, journey_number),
        ).fetchone()


def latest_successful_journey(region: str) -> int | None:
    """Return the greatest successfully archived journey number for an edition."""
    with connect() as connection:
        value = connection.execute(
            """SELECT MAX(journey_number) FROM archive_journeys
               WHERE region = ? AND scrape_status = 'success'""",
            (region,),
        ).fetchone()[0]
    return int(value) if value is not None else None


def save_journey(
    region: str,
    journey_number: int,
    game_date: str | None,
    source_url: str,
    maximum_score: int,
    questions: list[dict],
) -> None:
    """Atomically replace one successfully validated journey and its answers."""
    scraped_at = utc_now()
    with connect() as connection:
        connection.execute(
            """INSERT INTO archive_journeys (
                   region, journey_number, game_date, source_url, maximum_score,
                   question_count, scraped_at, scrape_status, last_attempt_at, last_error
               ) VALUES (?, ?, ?, ?, ?, ?, ?, 'success', ?, NULL)
               ON CONFLICT(region, journey_number) DO UPDATE SET
                   game_date = excluded.game_date,
                   source_url = excluded.source_url,
                   maximum_score = excluded.maximum_score,
                   question_count = excluded.question_count,
                   scraped_at = excluded.scraped_at,
                   scrape_status = 'success',
                   last_attempt_at = excluded.last_attempt_at,
                   last_error = NULL""",
            (
                region, journey_number, game_date, source_url, maximum_score,
                len(questions), scraped_at, scraped_at,
            ),
        )
        connection.execute(
            "DELETE FROM archive_questions WHERE region = ? AND journey_number = ?",
            (region, journey_number),
        )
        for question in questions:
            cursor = connection.execute(
                """INSERT INTO archive_questions (
                       region, journey_number, question_number, category,
                       question_text, acceptance_rule, maximum_score, answer_count
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    region, journey_number, question["question_number"],
                    question["category"], question["question_text"],
                    question["acceptance_rule"], question["maximum_score"],
                    question["answer_count"],
                ),
            )
            question_id = cursor.lastrowid
            connection.executemany(
                """INSERT OR IGNORE INTO archive_answers (
                       question_id, answer_text, normalised_answer, score
                   ) VALUES (?, ?, ?, ?)""",
                [
                    (
                        question_id, answer["answer_text"],
                        answer["normalised_answer"], answer["score"],
                    )
                    for answer in question["answers"]
                ],
            )
        connection.execute(
            """INSERT INTO archive_scrape_attempts (
                   region, journey_number, source_url, attempted_at,
                   scrape_status, error_message
               ) VALUES (?, ?, ?, ?, 'success', NULL)""",
            (region, journey_number, source_url, scraped_at),
        )


def record_failure(
    region: str,
    journey_number: int,
    source_url: str,
    status: str,
    error_message: str,
) -> None:
    """Record an unsuccessful attempt without erasing a prior good scrape."""
    attempted_at = utc_now()
    with connect() as connection:
        existing = connection.execute(
            """SELECT scrape_status FROM archive_journeys
               WHERE region = ? AND journey_number = ?""",
            (region, journey_number),
        ).fetchone()
        if existing is None:
            connection.execute(
                """INSERT INTO archive_journeys (
                       region, journey_number, source_url, question_count,
                       scrape_status, last_attempt_at, last_error
                   ) VALUES (?, ?, ?, 0, ?, ?, ?)""",
                (region, journey_number, source_url, status, attempted_at, error_message),
            )
        elif existing["scrape_status"] != "success":
            connection.execute(
                """UPDATE archive_journeys SET source_url = ?, scrape_status = ?,
                       last_attempt_at = ?, last_error = ?
                   WHERE region = ? AND journey_number = ?""",
                (source_url, status, attempted_at, error_message, region, journey_number),
            )
        else:
            connection.execute(
                """UPDATE archive_journeys SET last_attempt_at = ?, last_error = ?
                   WHERE region = ? AND journey_number = ?""",
                (attempted_at, error_message, region, journey_number),
            )
        connection.execute(
            """INSERT INTO archive_scrape_attempts (
                   region, journey_number, source_url, attempted_at,
                   scrape_status, error_message
               ) VALUES (?, ?, ?, ?, ?, ?)""",
            (region, journey_number, source_url, attempted_at, status, error_message),
        )


def regional_statistics(region: str) -> dict:
    """Return counts and score statistics for successfully stored journeys."""
    with connect() as connection:
        journey_count = connection.execute(
            """SELECT COUNT(*) FROM archive_journeys
               WHERE region = ? AND scrape_status = 'success'""",
            (region,),
        ).fetchone()[0]
        question_count = connection.execute(
            """SELECT COUNT(*) FROM archive_questions AS q
               JOIN archive_journeys AS j
                 ON j.region = q.region AND j.journey_number = q.journey_number
               WHERE q.region = ? AND j.scrape_status = 'success'""",
            (region,),
        ).fetchone()[0]
        answer_count = connection.execute(
            """SELECT COUNT(*) FROM archive_answers AS a
               JOIN archive_questions AS q ON q.question_id = a.question_id
               JOIN archive_journeys AS j
                 ON j.region = q.region AND j.journey_number = q.journey_number
               WHERE q.region = ? AND j.scrape_status = 'success'""",
            (region,),
        ).fetchone()[0]
        max_score_count = connection.execute(
            """SELECT
                   SUM(CASE WHEN q.maximum_score = 100 THEN 1 ELSE 0 END),
                   SUM(CASE WHEN q.maximum_score <= 75 THEN 1 ELSE 0 END),
                   AVG(q.maximum_score)
               FROM archive_questions AS q
               JOIN archive_journeys AS j
                 ON j.region = q.region AND j.journey_number = q.journey_number
               WHERE q.region = ? AND j.scrape_status = 'success'""",
            (region,),
        ).fetchone()
        bands = connection.execute(
            """SELECT score, COUNT(*) AS answer_count
               FROM archive_answers AS a
               JOIN archive_questions AS q ON q.question_id = a.question_id
               JOIN archive_journeys AS j
                 ON j.region = q.region AND j.journey_number = q.journey_number
               WHERE q.region = ? AND j.scrape_status = 'success'
               GROUP BY score ORDER BY score DESC""",
            (region,),
        ).fetchall()
        return {
            "journeys": int(journey_count),
            "questions": int(question_count),
            "answers": int(answer_count),
            "answers_by_score": {int(row["score"]): int(row["answer_count"]) for row in bands},
            "questions_with_100": int(max_score_count[0] or 0),
            "questions_at_most_75": int(max_score_count[1] or 0),
            "average_journey_score": connection.execute(
                """SELECT AVG(maximum_score) FROM archive_journeys
                   WHERE region = ? AND scrape_status = 'success'""",
                (region,),
            ).fetchone()[0],
        }
