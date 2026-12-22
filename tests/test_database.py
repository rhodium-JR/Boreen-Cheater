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


if __name__ == "__main__":
    unittest.main()
