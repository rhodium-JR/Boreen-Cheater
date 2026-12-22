"""Tests for rebuildable historical answer and question analysis."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import archive_analysis
import archive_database


class ArchiveAnalysisTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path_patch = patch.object(
            archive_database, "DB_PATH", Path(self.temp_dir.name) / "archive.db"
        )
        self.db_path_patch.start()
        archive_database.initialise()
        archive_analysis._ensure_schema()

    def tearDown(self) -> None:
        self.db_path_patch.stop()
        self.temp_dir.cleanup()

    def add_journey(self, region: str, number: int, game_date: str, questions: dict[int, tuple]) -> None:
        """Store seven test questions, with specifications for selected numbers."""
        records = []
        for question_number in range(1, 8):
            spec = questions.get(question_number)
            if spec is None:
                text = f"Filler question {region} {number} {question_number}?"
                rule = "A unique filler answer."
                category = "Test"
                answer_specs = [(f"filler-{region}-{number}-{question_number}", 40)]
            else:
                text, rule, category, answer_specs = spec
            answers = [
                {
                    "answer_text": answer,
                    "normalised_answer": archive_analysis.normalise_text(answer),
                    "score": score,
                }
                for answer, score in answer_specs
            ]
            records.append(
                {
                    "question_number": question_number,
                    "category": category,
                    "question_text": text,
                    "acceptance_rule": rule,
                    "maximum_score": max(score for _, score in answer_specs),
                    "answer_count": len(answers),
                    "answers": answers,
                }
            )
        archive_database.save_journey(
            region, number, game_date, f"https://example.test/{region}/{number}",
            sum(question["maximum_score"] for question in records), records,
        )

    def test_answer_statistics_are_global_regional_and_repetition_aware(self) -> None:
        repeated_england = (
            "Name a sport.", "Any team sport.", "Sport",
            [("Alpha", 100), ("Korfball", 100), ("Bandy", 100), ("Always100", 100)],
        )
        repeated_wales = (
            "Name a sport.", "Any team sport.", "Sport",
            [("Alpha", 100), ("Korfball", 100), ("Bandy", 100), ("Always100", 100)],
        )
        repeated_scotland = (
            " name a sport. ", "ANY TEAM SPORT.", "Sport",
            [("Alpha", 75), ("Korfball", 100), ("Bandy", 75), ("Always100", 100)],
        )
        self.add_journey("England", 1, "2026-01-01", {1: repeated_england})
        self.add_journey("Wales", 1, "2026-01-02", {1: repeated_wales})
        self.add_journey("Scotland", 1, "2026-01-03", {1: repeated_scotland})

        archive_analysis.run_analysis(print_summary=False)
        with archive_database.connect() as connection:
            alpha = connection.execute(
                "SELECT * FROM answer_statistics WHERE normalised_answer='alpha'"
            ).fetchone()
            regional = connection.execute(
                "SELECT * FROM answer_regional_statistics WHERE normalised_answer='alpha' AND region='Scotland'"
            ).fetchone()

        self.assertEqual(alpha["total_appearances"], 3)
        self.assertEqual(alpha["distinct_question_texts"], 1)
        self.assertEqual(alpha["distinct_question_contexts"], 1)
        self.assertEqual(alpha["distinct_regions"], 3)
        self.assertAlmostEqual(alpha["average_score"], 275 / 3)
        self.assertEqual(alpha["minimum_score"], 75)
        self.assertEqual(alpha["maximum_score"], 100)
        self.assertEqual(alpha["score_100_count"], 2)
        self.assertAlmostEqual(alpha["score_100_percentage"], 200 / 3)
        self.assertEqual(alpha["first_seen"], "2026-01-01")
        self.assertEqual(alpha["most_recent"], "2026-01-03")
        self.assertEqual(regional["total_appearances"], 1)
        self.assertEqual(regional["score_100_count"], 0)

    def test_answer_association_support_uses_distinct_question_contexts(self) -> None:
        self.add_journey("England", 1, "2026-01-01", {
            1: ("Name a sport.", "Any sport.", "Sport", [("Korfball", 100), ("Bandy", 100)]),
            2: ("Name a winter sport.", "Any sport.", "Sport", [("Korfball", 100), ("Bandy", 100)]),
            3: ("Name an indoor sport.", "Any sport.", "Sport", [("Korfball", 100), ("Bandy", 100)]),
        })
        self.add_journey("Wales", 1, "2026-01-02", {
            1: ("Name a sport.", "Any sport.", "Sport", [("Korfball", 100), ("Bandy", 100)]),
            2: ("Name a court sport.", "Any sport.", "Sport", [("Korfball", 100), ("Bandy", 100)]),
        })

        archive_analysis.run_analysis(min_support=3, answer_anchors_per_question=40, print_summary=False)
        with archive_database.connect() as connection:
            pair = connection.execute(
                """SELECT * FROM answer_associations
                   WHERE left_answer='bandy' AND right_answer='korfball'"""
            ).fetchone()

        self.assertIsNotNone(pair)
        self.assertEqual(pair["shared_distinct_questions"], 4)
        self.assertAlmostEqual(pair["jaccard_similarity"], 1.0)
        self.assertAlmostEqual(pair["conditional_left_to_right"], 1.0)
        self.assertGreater(pair["lift"], 1)

    def test_perfect_and_high_100_rate_thresholds_use_distinct_contexts(self) -> None:
        for journey_number in range(1, 11):
            answers = [("PerfectEverywhere", 100)]
            answers.append(("NinetyPct", 75 if journey_number == 10 else 100))
            if journey_number <= 5:
                answers.append(("BelowNinety", 75 if journey_number == 5 else 100))
            if journey_number <= 2:
                answers.append(("Reusable", 100))
            self.add_journey(
                "England", journey_number, f"2026-01-{journey_number:02d}",
                {1: (f"Unique prompt {journey_number}.", "A test rule.", "Test", answers)},
            )

        report = archive_analysis.run_analysis(print_summary=False)
        with archive_database.connect() as connection:
            rows = {
                row["normalised_answer"]: row
                for row in connection.execute("SELECT * FROM answer_statistics")
            }

        self.assertEqual(rows["perfecteverywhere"]["distinct_question_contexts"], 10)
        self.assertEqual(rows["perfecteverywhere"]["perfect_question_contexts"], 10)
        self.assertAlmostEqual(rows["ninetypct"]["perfect_context_rate"], 0.9)
        self.assertAlmostEqual(rows["belowninety"]["perfect_context_rate"], 0.8)
        self.assertAlmostEqual(rows["ninetypct"]["distinct_context_100_rate"], 0.9)
        self.assertAlmostEqual(rows["belowninety"]["distinct_context_100_rate"], 0.8)
        self.assertGreaterEqual(report["consistently_perfect_answers"], 2)
        self.assertGreaterEqual(report["high_100_rate_answers"], 2)

    def test_minimum_support_excludes_pairs_below_threshold(self) -> None:
        observations = (
            ("Name a sport.", [("PairA", 100), ("PairB", 75)]),
            ("Name a game.", [("PairA", 100), ("PairB", 75)]),
            ("Name a pastime.", [("PairA", 100), ("Other", 75)]),
            ("Name an activity.", [("PairB", 100), ("Other", 75)]),
        )
        for journey_number, (question_text, answers) in enumerate(observations, start=1):
            self.add_journey(
                "England", journey_number, f"2026-01-0{journey_number}",
                {1: (question_text, "Any activity.", "Sport", answers)},
            )
        archive_analysis.run_analysis(min_support=3, answer_anchors_per_question=40, print_summary=False)
        with archive_database.connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM answer_associations WHERE left_answer='paira' AND right_answer='pairb'"
            ).fetchone()
        self.assertIsNone(row)

    def test_repeated_questions_keep_occurrences_and_expose_score_changes(self) -> None:
        spec_a = ("Name a sport.", "Any sport.", "Sport", [("Bandy", 100), ("Korfball", 100)])
        spec_b = (" name a sport. ", "ANY SPORT.", "Sport", [("Bandy", 75), ("Korfball", 100)])
        self.add_journey("England", 1, "2026-01-01", {1: spec_a})
        self.add_journey("Wales", 1, "2026-01-02", {1: spec_b})
        archive_analysis.run_analysis(min_support=2, print_summary=False)
        with archive_database.connect() as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM archive_questions WHERE question_text LIKE '%sport%'"
            ).fetchone()[0]
            match = connection.execute(
                """SELECT * FROM question_associations
                   WHERE relationship_type='normalised' AND shared_answer_count=2"""
            ).fetchone()

        self.assertEqual(count, 2)
        self.assertIsNotNone(match)
        self.assertEqual(match["cross_region"], 1)
        self.assertAlmostEqual(match["score_consistency"], 0.5)
        changes = json.loads(match["score_changes_json"])
        self.assertEqual(changes[0]["normalised_answer"], "bandy")
        self.assertEqual(changes[0]["scores_a"], [100])
        self.assertEqual(changes[0]["scores_b"], [75])

    def test_analysis_skip_and_same_count_refresh_detection(self) -> None:
        self.add_journey("England", 1, "2026-01-01", {
            1: ("Name a thing.", "Any item.", "General", [("OldAnswer", 100)])
        })
        first = archive_analysis.run_analysis(print_summary=False)
        second = archive_analysis.run_analysis(print_summary=False)
        self.assertTrue(first["rebuilt"])
        self.assertFalse(second["rebuilt"])

        # Replace one observation with another while keeping all table counts equal.
        self.add_journey("England", 1, "2026-01-01", {
            1: ("Name a thing.", "Any item.", "General", [("NewAnswer", 75)])
        })
        refreshed = archive_analysis.run_analysis(print_summary=False)
        self.assertTrue(refreshed["rebuilt"])
        with archive_database.connect() as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM answer_statistics WHERE normalised_answer='oldanswer'").fetchone())
            self.assertIsNotNone(connection.execute("SELECT 1 FROM answer_statistics WHERE normalised_answer='newanswer'").fetchone())

    def test_failed_rebuild_preserves_last_successful_derived_tables(self) -> None:
        self.add_journey("England", 1, "2026-01-01", {
            1: ("Name a thing.", "Any item.", "General", [("OldAnswer", 100)])
        })
        archive_analysis.run_analysis(print_summary=False)
        with archive_database.connect() as connection:
            old_revision = connection.execute(
                "SELECT value FROM analysis_metadata WHERE key='archive_revision'"
            ).fetchone()[0]
        self.add_journey("England", 1, "2026-01-01", {
            1: ("Name a thing.", "Any item.", "General", [("NewAnswer", 75)])
        })

        insert_rows = archive_analysis._insert_rows

        def fail_on_associations(connection, table, columns, rows):
            if table == "answer_associations":
                raise RuntimeError("simulated write failure")
            return insert_rows(connection, table, columns, rows)

        with patch.object(archive_analysis, "_insert_rows", side_effect=fail_on_associations):
            with self.assertRaisesRegex(RuntimeError, "simulated write failure"):
                archive_analysis.run_analysis(print_summary=False)
        with archive_database.connect() as connection:
            revision_after_failure = connection.execute(
                "SELECT value FROM analysis_metadata WHERE key='archive_revision'"
            ).fetchone()[0]
            old_answer = connection.execute(
                "SELECT 1 FROM answer_statistics WHERE normalised_answer='oldanswer'"
            ).fetchone()
        self.assertEqual(revision_after_failure, old_revision)
        self.assertIsNotNone(old_answer)

        recovered = archive_analysis.run_analysis(print_summary=False)
        self.assertTrue(recovered["rebuilt"])


if __name__ == "__main__":
    unittest.main()
