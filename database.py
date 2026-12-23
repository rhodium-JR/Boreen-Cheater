"""SQLite storage for daily Boreen journeys and question results."""

import sqlite3
import json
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
            solver_run_id TEXT,
            PRIMARY KEY (region, game_date, question_number),
            FOREIGN KEY (region, game_date)
                REFERENCES journeys(region, game_date)
        );
        """
    )
    columns = {row["name"] for row in connection.execute("PRAGMA table_info(journeys)")}
    if "issue_number" not in columns:
        connection.execute("ALTER TABLE journeys ADD COLUMN issue_number TEXT")
    question_columns = {row["name"] for row in connection.execute("PRAGMA table_info(questions)")}
    if "solver_run_id" not in question_columns:
        connection.execute("ALTER TABLE questions ADD COLUMN solver_run_id TEXT")
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS solver_runs (
            run_id TEXT PRIMARY KEY, region TEXT NOT NULL, game_date TEXT NOT NULL,
            question_number INTEGER NOT NULL, solver_mode TEXT NOT NULL, solver_version TEXT,
            model TEXT, prompt_version TEXT, reasoning_effort TEXT, retrieval_used INTEGER,
            retrieval_confidence REAL, evidence_json TEXT, provenance_json TEXT, candidates_json TEXT,
            retrieval_seconds REAL, ai_seconds REAL, total_question_seconds REAL,
            input_tokens INTEGER, output_tokens INTEGER, estimated_cost_usd REAL,
            error TEXT, fallback_behavior TEXT, accepted_answer TEXT, actual_score INTEGER,
            candidate_pool_json TEXT, original_candidate_order_json TEXT,
            evaluator_selected_candidates_json TEXT, final_submission_order_json TEXT,
            ai_calls_json TEXT, evaluation_changed_ranking INTEGER, evaluation_status TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS candidate_attempts (
            attempt_id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
            attempt_number INTEGER NOT NULL, candidate_position INTEGER, source TEXT NOT NULL,
            answer TEXT NOT NULL, outcome TEXT NOT NULL, feedback TEXT, elapsed_seconds REAL,
            FOREIGN KEY(run_id) REFERENCES solver_runs(run_id)
        );
        CREATE INDEX IF NOT EXISTS idx_solver_runs_region_date ON solver_runs(region,game_date);
        CREATE INDEX IF NOT EXISTS idx_solver_attempt_run ON candidate_attempts(run_id);
    """)
    solver_columns = {row["name"] for row in connection.execute("PRAGMA table_info(solver_runs)")}
    solver_additions = {
        "candidate_pool_json": "TEXT", "original_candidate_order_json": "TEXT",
        "evaluator_selected_candidates_json": "TEXT", "final_submission_order_json": "TEXT",
        "ai_calls_json": "TEXT", "evaluation_changed_ranking": "INTEGER",
        "evaluation_status": "TEXT",
    }
    for column, sql_type in solver_additions.items():
        if column not in solver_columns:
            connection.execute(f"ALTER TABLE solver_runs ADD COLUMN {column} {sql_type}")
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
    solver_run_id: str | None = None,
) -> None:
    """Insert or update one question result."""
    game_date = game_date or date.today().isoformat()
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO questions(
                region, game_date, question_number, question, rule, answer,
                score, elapsed_seconds, status, other_players, answer_count, solver_run_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(region, game_date, question_number) DO UPDATE SET
                question = excluded.question,
                rule = excluded.rule,
                answer = excluded.answer,
                score = excluded.score,
                elapsed_seconds = excluded.elapsed_seconds,
                status = excluded.status,
                other_players = COALESCE(excluded.other_players, questions.other_players),
                answer_count = COALESCE(excluded.answer_count, questions.answer_count),
                solver_run_id = COALESCE(excluded.solver_run_id, questions.solver_run_id)
            """,
            (
                region, game_date, question_number, question, rule, answer,
                score, elapsed_seconds, status, other_players, answer_count, solver_run_id,
            ),
        )


def save_solver_run(metadata: dict, region: str, question_number: int, game_date: str | None = None) -> None:
    """Persist a solver request and its complete candidate/retrieval metadata."""
    game_date = game_date or date.today().isoformat()
    encode = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    with connect() as connection:
        connection.execute("""INSERT OR REPLACE INTO solver_runs(
          run_id,region,game_date,question_number,solver_mode,solver_version,model,prompt_version,
          reasoning_effort,retrieval_used,retrieval_confidence,evidence_json,provenance_json,candidates_json,
          retrieval_seconds,ai_seconds,total_question_seconds,input_tokens,output_tokens,estimated_cost_usd,error,fallback_behavior,
          candidate_pool_json,original_candidate_order_json,evaluator_selected_candidates_json,final_submission_order_json,
          ai_calls_json,evaluation_changed_ranking,evaluation_status
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
          metadata["run_id"], region, game_date, question_number, metadata.get("mode", "unknown"),
          metadata.get("solver_version"), metadata.get("model"), metadata.get("prompt_version"),
          metadata.get("reasoning_effort"), int(bool(metadata.get("retrieval_used"))),
          metadata.get("retrieval_confidence"), encode(metadata.get("evidence", [])),
          encode(metadata.get("provenance", [])), encode(metadata.get("candidates", [])),
          metadata.get("retrieval_seconds"), metadata.get("ai_seconds"), metadata.get("total_question_seconds"),
          metadata.get("input_tokens"), metadata.get("output_tokens"), metadata.get("estimated_cost_usd"),
          metadata.get("error"), metadata.get("fallback_behavior"), encode(metadata.get("candidate_pool", [])),
          encode(metadata.get("original_candidate_order", [])), encode(metadata.get("evaluator_selected_candidates", [])),
          encode(metadata.get("final_submission_order", metadata.get("candidates", []))),
          encode(metadata.get("ai_calls", [])), int(bool(metadata.get("evaluation_changed_ranking"))),
          metadata.get("evaluation_status", "not_applicable")))


def save_candidate_attempt(run_id: str, attempt_number: int, candidate_position: int | None,
                           source: str, answer: str, outcome: str, feedback: str = "",
                           elapsed_seconds: float | None = None) -> None:
    """Persist an answer submission attempt associated with a solver run."""
    with connect() as connection:
        connection.execute("""INSERT INTO candidate_attempts
          (run_id,attempt_number,candidate_position,source,answer,outcome,feedback,elapsed_seconds)
          VALUES(?,?,?,?,?,?,?,?)""", (run_id, attempt_number, candidate_position, source, answer,
                                         outcome, feedback, elapsed_seconds))


def finish_solver_run(run_id: str, answer: str, score: int | None, elapsed_seconds: float) -> None:
    """Attach observed gameplay outcome to a previously logged solver run."""
    with connect() as connection:
        connection.execute("""UPDATE solver_runs SET accepted_answer=?,actual_score=?,total_question_seconds=?
                             WHERE run_id=?""", (answer, score, elapsed_seconds, run_id))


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



def daily_summary(game_date: str | None = None) -> dict[str, dict[str, Any]]:
    """Return each edition's saved scores and final total for one day."""
    game_date = game_date or date.today().isoformat()
    with connect() as connection:
        journeys = connection.execute(
            """
            SELECT region, final_total, completed, score_matches
            FROM journeys
            WHERE game_date = ?
            ORDER BY region
            """,
            (game_date,),
        ).fetchall()
        summary = {}
        for journey in journeys:
            rows = connection.execute(
                """
                SELECT question_number, score
                FROM questions
                WHERE region = ? AND game_date = ?
                ORDER BY question_number
                """,
                (journey["region"], game_date),
            ).fetchall()
            summary[journey["region"]] = {
                "scores": {
                    int(row["question_number"]): (
                        int(row["score"]) if row["score"] is not None else None
                    )
                    for row in rows
                },
                "final_total": (
                    int(journey["final_total"])
                    if journey["final_total"] is not None else None
                ),
                "completed": bool(journey["completed"]),
                "score_matches": journey["score_matches"],
                "solver_configuration": _journey_solver_configuration(connection, journey["region"], game_date),
            }
    return summary


def _journey_solver_configuration(connection: sqlite3.Connection, region: str, game_date: str) -> str:
    modes = {row[0] for row in connection.execute("""SELECT DISTINCT COALESCE(sr.solver_mode,'unknown')
        FROM questions q LEFT JOIN solver_runs sr ON sr.run_id=q.solver_run_id
        WHERE q.region=? AND q.game_date=?""", (region, game_date))}
    return next(iter(modes)) if len(modes) == 1 else ("mixed" if modes else "unknown")


def historical_question_average(
    region: str,
    journey_limit: int | None = None,
) -> tuple[float | None, int, int]:
    """Return mean question score across all or the latest completed journeys."""
    with connect() as connection:
        if journey_limit is None:
            rows = connection.execute(
                """
                SELECT q.score
                FROM journeys AS j
                JOIN questions AS q
                  ON q.region = j.region AND q.game_date = j.game_date
                WHERE j.region = ? AND j.completed = 1 AND q.score IS NOT NULL
                """,
                (region,),
            ).fetchall()
            journey_count = connection.execute(
                "SELECT COUNT(*) FROM journeys WHERE region = ? AND completed = 1",
                (region,),
            ).fetchone()[0]
        else:
            rows = connection.execute(
                """
                SELECT q.score
                FROM questions AS q
                JOIN (
                    SELECT game_date
                    FROM journeys
                    WHERE region = ? AND completed = 1
                    ORDER BY game_date DESC
                    LIMIT ?
                ) AS recent
                  ON recent.game_date = q.game_date
                WHERE q.region = ? AND q.score IS NOT NULL
                """,
                (region, journey_limit, region),
            ).fetchall()
            journey_count = connection.execute(
                """
                SELECT COUNT(*) FROM (
                    SELECT game_date
                    FROM journeys
                    WHERE region = ? AND completed = 1
                    ORDER BY game_date DESC
                    LIMIT ?
                )
                """,
                (region, journey_limit),
            ).fetchone()[0]
    scores = [int(row["score"]) for row in rows]
    average = sum(scores) / len(scores) if scores else None
    return average, len(scores), int(journey_count)


def solver_performance_summary(region: str | None = None, journey_limit: int | None = None) -> list[dict[str, Any]]:
    """Summarise observed questions by solver mode; legacy records remain unknown."""
    with connect() as connection:
        params: list[Any] = []
        where = ""
        if region:
            where = "WHERE q.region = ?"
            params.append(region)
        rows = connection.execute(f"""SELECT COALESCE(sr.solver_mode,'unknown') mode,
             COUNT(*) n, AVG(CASE WHEN q.status!='code_error' THEN q.score END) avg_score,
             SUM(CASE WHEN q.score=100 THEN 1 ELSE 0 END) perfect,
             SUM(CASE WHEN q.score>=75 THEN 1 ELSE 0 END) high,
             SUM(CASE WHEN q.status='code_error' THEN 1 ELSE 0 END) code_errors,
             SUM(CASE WHEN q.score=0 AND q.status!='code_error' THEN 1 ELSE 0 END) unsuccessful,
             AVG(sr.ai_seconds) ai_seconds, AVG(sr.retrieval_seconds) retrieval_seconds,
             SUM(COALESCE(sr.estimated_cost_usd,0)) cost
             FROM questions q LEFT JOIN solver_runs sr ON sr.run_id=q.solver_run_id
             {where} GROUP BY COALESCE(sr.solver_mode,'unknown') ORDER BY mode""", params).fetchall()
    return [{"mode": row["mode"], "questions": row["n"], "average_question_score": row["avg_score"],
             "perfect_rate": row["perfect"] / row["n"] if row["n"] else 0,
             "75_plus_rate": row["high"] / row["n"] if row["n"] else 0,
             "code_error_rate": row["code_errors"] / row["n"] if row["n"] else 0,
             "unsuccessful_rate": row["unsuccessful"] / row["n"] if row["n"] else 0,
             "average_ai_seconds": row["ai_seconds"], "average_retrieval_seconds": row["retrieval_seconds"],
             "estimated_cost_usd": row["cost"]} for row in rows]


def solver_journey_summary(region: str | None = None) -> list[dict[str, Any]]:
    """Report completed journey outcomes by the configuration used for its questions."""
    with connect() as connection:
        params: list[Any] = []
        region_clause = ""
        if region:
            region_clause = " AND j.region=?"
            params.append(region)
        rows = connection.execute(f"""WITH tagged AS (
            SELECT j.region,j.game_date,j.final_total,
              CASE WHEN COUNT(DISTINCT COALESCE(sr.solver_mode,'unknown'))=1
                   THEN MIN(COALESCE(sr.solver_mode,'unknown')) ELSE 'mixed' END mode
            FROM journeys j LEFT JOIN questions q ON q.region=j.region AND q.game_date=j.game_date
            LEFT JOIN solver_runs sr ON sr.run_id=q.solver_run_id
            WHERE j.completed=1{region_clause} GROUP BY j.region,j.game_date,j.final_total
          ) SELECT mode,COUNT(*) n,AVG(final_total) avg_total,AVG(CASE WHEN final_total>=625 THEN 1.0 ELSE 0 END) t625,
            AVG(CASE WHEN final_total>=650 THEN 1.0 ELSE 0 END) t650,
            AVG(CASE WHEN final_total>=675 THEN 1.0 ELSE 0 END) t675,
            AVG(CASE WHEN final_total>=700 THEN 1.0 ELSE 0 END) t700
            FROM tagged GROUP BY mode ORDER BY mode""", params).fetchall()
    return [{"mode": r["mode"], "journeys": r["n"], "average_journey_score": r["avg_total"],
             "rates": {threshold: r[f"t{threshold}"] for threshold in (625, 650, 675, 700)}} for r in rows]
