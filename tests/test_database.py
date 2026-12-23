"""Regression tests for SQLite journey storage and historical statistics."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "test.db"
        self.connections = []
        sqlite_connect = database.sqlite3.connect

        def track_connection(*args, **kwargs):
            connection = sqlite_connect(*args, **kwargs)
            self.connections.append(connection)
            return connection

        self.path_patcher = patch.object(database, "DB_PATH", self.database_path)
        self.path_patcher.start()
        self.connect_patcher = patch.object(
            database.sqlite3, "connect", side_effect=track_connection
        )
        self.connect_patcher.start()

    def tearDown(self) -> None:
        self.connect_patcher.stop()
        self.path_patcher.stop()
        for connection in self.connections:
            connection.close()
        self.temp_dir.cleanup()

    def add_journey(
        self,
        region: str,
        game_date: str,
        scores: list[int | None],
        *,
        completed: bool = True,
    ) -> None:
        database.ensure_journey(region, game_date)
        for number, score in enumerate(scores, start=1):
            database.save_question(
                region, number, "question", "rule", "answer", score,
                None, "confirmed" if score is not None else "score_missing",
                game_date,
            )
        if completed:
            database.save_final_result(region, None, None, game_date)

    def test_historical_average_ignores_incomplete_journeys_and_missing_scores(self) -> None:
        self.add_journey("england", "2026-12-01", [10, None, 0])
        self.add_journey("england", "2026-12-02", [100], completed=False)

        average, score_count, journey_count = database.historical_question_average("england")

        self.assertEqual(average, 5)
        self.assertEqual(score_count, 2)
        self.assertEqual(journey_count, 1)

    def test_latest_journey_limit_is_ordered_by_date_and_is_region_scoped(self) -> None:
        self.add_journey("england", "2026-12-01", [10])
        self.add_journey("england", "2026-12-02", [30])
        self.add_journey("england", "2026-12-03", [50])
        self.add_journey("wales", "2026-12-04", [1000])

        average, score_count, journey_count = database.historical_question_average(
            "england", journey_limit=2
        )

        self.assertEqual(average, 40)
        self.assertEqual(score_count, 2)
        self.assertEqual(journey_count, 2)

    def test_question_scores_and_daily_summary_keep_editions_separate(self) -> None:
        self.add_journey("england", "2026-12-17", [10, None])
        self.add_journey("wales", "2026-12-17", [20])

        self.assertEqual(database.question_scores("england", "2026-12-17"), {1: 10})
        summary = database.daily_summary("2026-12-17")
        self.assertEqual(summary["england"]["scores"], {1: 10, 2: None})
        self.assertEqual(summary["wales"]["scores"], {1: 20})

    def test_saving_inferred_score_updates_existing_question(self) -> None:
        database.ensure_journey("england", "2026-12-17")
        database.save_question(
            "england", 7, "final question", "rule", "answer", None,
            12.5, "score_missing", "2026-12-17",
        )

        database.save_question(
            "england", 7, "final question", "rule", "answer", 42,
            12.5, "inferred", "2026-12-17",
        )

        self.assertEqual(
            database.question_scores("england", "2026-12-17"), {7: 42}
        )

    def test_solver_logging_migration_preserves_existing_question_and_records_candidates(self) -> None:
        database.ensure_journey("england", "2026-12-17")
        database.save_question("england", 1, "old", "rule", "answer", 75, 4, "confirmed", "2026-12-17")
        metadata = {"run_id": "run-1", "mode": "historical", "solver_version": "e1",
                    "model": "gpt-6-luna", "prompt_version": "p1", "reasoning_effort": "low",
                    "retrieval_used": True, "retrieval_confidence": .8,
                    "evidence": [{"answer": "Past"}], "provenance": [],
                    "candidates": [{"answer": "New", "reason": "fits", "popularity": "low",
                                    "validity_confidence": "high"}],
                    "retrieval_seconds": .01, "ai_seconds": 1.2, "input_tokens": 30,
                    "output_tokens": 40, "estimated_cost_usd": .000023}
        database.save_solver_run(metadata, "england", 2, "2026-12-17")
        database.save_question("england", 2, "new", "rule", "New", 100, 2, "confirmed", "2026-12-17", solver_run_id="run-1")
        database.save_candidate_attempt("run-1", 1, 1, "model", "New", "accepted")
        database.finish_solver_run("run-1", "New", 100, 2.0)
        with database.connect() as connection:
            old = connection.execute("SELECT score,solver_run_id FROM questions WHERE question_number=1").fetchone()
            run = connection.execute("SELECT solver_mode,candidates_json,actual_score FROM solver_runs WHERE run_id='run-1'").fetchone()
            attempts = connection.execute("SELECT COUNT(*) FROM candidate_attempts WHERE run_id='run-1'").fetchone()[0]
        self.assertEqual(75, old["score"])
        self.assertIsNone(old["solver_run_id"])
        self.assertEqual("historical", run["solver_mode"])
        self.assertIn('"validity_confidence":"high"', run["candidates_json"])
        self.assertEqual(100, run["actual_score"])
        self.assertEqual(1, attempts)

    def test_existing_pre_solver_schema_migrates_additively(self) -> None:
        connection = database.sqlite3.connect(self.database_path)
        connection.executescript("""CREATE TABLE journeys(region TEXT NOT NULL, game_date TEXT NOT NULL,
          final_total INTEGER, completed INTEGER NOT NULL DEFAULT 0, score_matches INTEGER,
          PRIMARY KEY(region,game_date));
          CREATE TABLE questions(region TEXT NOT NULL,game_date TEXT NOT NULL,question_number INTEGER NOT NULL,
          question TEXT NOT NULL DEFAULT '',rule TEXT NOT NULL DEFAULT '',answer TEXT NOT NULL DEFAULT '',
          score INTEGER,elapsed_seconds REAL,status TEXT NOT NULL,other_players INTEGER,answer_count INTEGER,
          PRIMARY KEY(region,game_date,question_number));
          INSERT INTO journeys(region,game_date,final_total,completed) VALUES('england','2026-12-17',75,1);
          INSERT INTO questions(region,game_date,question_number,question,score,status)
          VALUES('england','2026-12-17',1,'preserved',75,'confirmed');""")
        connection.commit()
        connection.close()
        with database.connect() as migrated:
            record = migrated.execute("SELECT question,score,solver_run_id FROM questions").fetchone()
            names = {row["name"] for row in migrated.execute("PRAGMA table_info(questions)")}
            tables = {row["name"] for row in migrated.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(("preserved", 75, None), tuple(record))
        self.assertIn("solver_run_id", names)
        self.assertTrue({"solver_runs", "candidate_attempts"}.issubset(tables))


if __name__ == "__main__":
    unittest.main()
