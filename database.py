"""SQLite storage for daily Boreen journeys and question results."""

import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

DB_PATH = Path("data") / "boreen.db"


def connect() -> sqlite3.Connection:
    """Open the database and ensure its tables exist."""
    DB_PATH.parent.mkdir(exist_ok=True)
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS journeys (
            region TEXT NOT NULL,
            game_date TEXT NOT NULL,
            final_total INTEGER,
            issue_number TEXT,
            completed INTEGER NOT NULL DEFAULT 0,
            score_matches INTEGER,
            PRIMARY KEY (region, game_date)
        );

        CREATE TABLE IF NOT EXISTS questions (
            region TEXT NOT NULL,
            game_date TEXT NOT NULL,
            question_number INTEGER NOT NULL,
            question TEXT NOT NULL DEFAULT '',
            rule TEXT NOT NULL DEFAULT '',
            answer TEXT NOT NULL DEFAULT '',
            score INTEGER,
            elapsed_seconds REAL,
            status TEXT NOT NULL,
            other_players INTEGER,
            answer_count INTEGER,
            PRIMARY KEY (region, game_date, question_number),
            FOREIGN KEY (region, game_date)
                REFERENCES journeys(region, game_date)
        );
        """
    )
    columns = {row["name"] for row in connection.execute("PRAGMA table_info(journeys)")}
    if "issue_number" not in columns:
        connection.execute("ALTER TABLE journeys ADD COLUMN issue_number TEXT")
    return connection


def save_issue_number(
    region: str,
    issue_number: str,
    game_date: str | None = None,
) -> None:
    """Store the Boreen quiz issue number for this daily edition."""
    game_date = game_date or date.today().isoformat()
    with connect() as connection:
        connection.execute(
            "UPDATE journeys SET issue_number = ? WHERE region = ? AND game_date = ?",
            (issue_number, region, game_date),
        )


def ensure_journey(region: str, game_date: str | None = None) -> bool:
    """Create today's journey; return whether it already existed."""
    game_date = game_date or date.today().isoformat()
    with connect() as connection:
        cursor = connection.execute(
            "SELECT 1 FROM journeys WHERE region = ? AND game_date = ?",
            (region, game_date),
        )
        existed = cursor.fetchone() is not None
        connection.execute(
            "INSERT OR IGNORE INTO journeys(region, game_date) VALUES (?, ?)",
            (region, game_date),
        )
    return existed


def saved_question_numbers(region: str, game_date: str | None = None) -> set[int]:
    """Return question numbers already stored for this daily edition."""
    game_date = game_date or date.today().isoformat()
    with connect() as connection:
        rows = connection.execute(
            "SELECT question_number FROM questions WHERE region = ? AND game_date = ?",
            (region, game_date),
        ).fetchall()
    return {int(row["question_number"]) for row in rows}


def save_question(
    region: str,
    question_number: int,
    question: str,
    rule: str,
    answer: str,
    score: int | None,
    elapsed_seconds: float | None,
    status: str,
    game_date: str | None = None,
    other_players: int | None = None,
    answer_count: int | None = None,
) -> None:
    """Insert or update one question result."""
    game_date = game_date or date.today().isoformat()
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO questions(
                region, game_date, question_number, question, rule, answer,
                score, elapsed_seconds, status, other_players, answer_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(region, game_date, question_number) DO UPDATE SET
                question = excluded.question,
                rule = excluded.rule,
                answer = excluded.answer,
                score = excluded.score,
                elapsed_seconds = excluded.elapsed_seconds,
                status = excluded.status,
                other_players = COALESCE(excluded.other_players, questions.other_players),
                answer_count = COALESCE(excluded.answer_count, questions.answer_count)
            """,
            (
                region, game_date, question_number, question, rule, answer,
                score, elapsed_seconds, status, other_players, answer_count,
            ),
        )


def mark_missing_questions(
    region: str,
    current_question: int,
    game_date: str | None = None,
) -> list[int]:
    """Mark earlier absent questions as code errors on a resumed run."""
    game_date = game_date or date.today().isoformat()
    missing = []
    existing = saved_question_numbers(region, game_date)
    for number in range(1, current_question):
        if number not in existing:
            save_question(
                region, number, "", "", "", 0, None, "code_error", game_date
            )
            missing.append(number)
    return missing


def save_final_result(
    region: str,
    final_total: int | None,
    score_matches: bool | None,
    game_date: str | None = None,
) -> None:
    """Store the final total and whether recorded scores match it."""
    game_date = game_date or date.today().isoformat()
    with connect() as connection:
        connection.execute(
            """
            UPDATE journeys
            SET final_total = ?, completed = 1, score_matches = ?
            WHERE region = ? AND game_date = ?
            """,
            (
                final_total,
                None if score_matches is None else int(score_matches),
                region,
                game_date,
            ),
        )


def save_answer_popularity(
    region: str,
    game_date: str,
    question_number: int,
    other_players: int | None,
    answer_count: int | None,
) -> None:
    """Store answer popularity from Boreen's final answers page."""
    with connect() as connection:
        connection.execute(
            """
            UPDATE questions
            SET other_players = ?, answer_count = ?
            WHERE region = ? AND game_date = ? AND question_number = ?
            """,
            (other_players, answer_count, region, game_date, question_number),
        )


def question_scores(region: str, game_date: str | None = None) -> dict[int, int]:
    """Return all recorded numeric question scores for a daily edition."""
    game_date = game_date or date.today().isoformat()
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT question_number, score FROM questions
            WHERE region = ? AND game_date = ? AND score IS NOT NULL
            """,
            (region, game_date),
        ).fetchall()
    return {int(row["question_number"]): int(row["score"]) for row in rows}
