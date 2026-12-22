"""Tests for the independent archive database and retry recording."""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import requests

import archive_database
from archive_scraper import scrape_archives


class ArchiveDatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path_patcher = patch.object(
            archive_database, "DB_PATH", Path(self.temp_dir.name) / "archive.db"
        )
        self.path_patcher.start()
        archive_database.initialise()

    def tearDown(self) -> None:
        self.path_patcher.stop()
        self.temp_dir.cleanup()

    @staticmethod
    def sample_questions() -> list[dict]:
        return [
            {
                "question_number": 1,
                "category": "English life",
                "question_text": "Name an item.",
                "acceptance_rule": None,
                "maximum_score": 75,
                "answer_count": 2,
                "answers": [
                    {"answer_text": "A & B", "normalised_answer": "a & b", "score": 75},
                    {"answer_text": "A&B", "normalised_answer": "a&b", "score": 40},
                ],
            }
        ]

    def test_saving_same_journey_twice_replaces_instead_of_duplicating(self) -> None:
        for _ in range(2):
            archive_database.save_journey(
                "England", 1, "2026-12-19", "https://example.test/answers/1",
                75, self.sample_questions(),
            )

        stats = archive_database.regional_statistics("England")
        self.assertEqual(stats["journeys"], 1)
        self.assertEqual(stats["questions"], 1)
        self.assertEqual(stats["answers"], 2)
        self.assertEqual(stats["answers_by_score"], {75: 1, 40: 1})

    def test_unavailable_page_is_recorded_and_retryable(self) -> None:
        response = requests.Response()
        response.status_code = 404
        error = requests.HTTPError("404 Not Found", response=response)
        output = io.StringIO()
        with patch("archive_scraper.ArchiveScraper.fetch", side_effect=error):
            with redirect_stdout(output):
                successes, skipped, failed = scrape_archives(
                    ["england"], 99, 99, delay=0, retries=0
                )

        self.assertEqual(successes["england"], 0)
        self.assertEqual(skipped["england"], 0)
        self.assertEqual(failed["england"], 1)
        record = archive_database.journey_record("England", 99)
        self.assertEqual(record["scrape_status"], "unavailable")
        self.assertIn("404", record["last_error"])

    def test_failed_refresh_does_not_remove_previous_success(self) -> None:
        archive_database.save_journey(
            "England", 1, "2026-12-19", "https://example.test/answers/1",
            75, self.sample_questions(),
        )

        archive_database.record_failure(
            "England", 1, "https://example.test/answers/1", "failed", "timeout"
        )

        record = archive_database.journey_record("England", 1)
        stats = archive_database.regional_statistics("England")
        self.assertEqual(record["scrape_status"], "success")
        self.assertEqual(record["last_error"], "timeout")
        self.assertEqual(stats["answers"], 2)


if __name__ == "__main__":
    unittest.main()
