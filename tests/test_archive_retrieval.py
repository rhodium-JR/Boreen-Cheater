import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import archive_database
import benchmark_solver
from archive_retrieval import retrieve, retrieve_experimental


def question(text, rule, answers, number):
    return {"question_number": number, "category": "Animals", "question_text": text,
            "acceptance_rule": rule, "maximum_score": max(a["score"] for a in answers),
            "answer_count": len(answers), "answers": [{"answer_text": a["text"],
            "normalised_answer": a["text"].casefold(), "score": a["score"]} for a in answers]}


class RetrievalBenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "archive.db"
        self.path_patch = patch.object(archive_database, "DB_PATH", self.db_path)
        self.path_patch.start()
        archive_database.initialise()
        archive_database.save_journey("England", 1, "2025-01-01", "x", 100, [question(
            "Name a mammal", "Any mammal", [{"text": "Otter", "score": 100}, {"text": "Lion", "score": 25}], 1)])
        archive_database.save_journey("Scotland", 1, "2025-01-02", "x", 100, [question(
            "Name a mammal", "Any mammal", [{"text": "Otter", "score": 100}, {"text": "Seal", "score": 75}], 1)])
        archive_database.save_journey("England", 2, "2025-01-03", "x", 100, [question(
            "Name a mammal", "Any mammal", [{"text": "Otter", "score": 100}], 1)])

    def tearDown(self):
        self.path_patch.stop()
        self.temp.cleanup()

    def test_exact_question_region_ranking_and_cutoff(self):
        result = retrieve("Name a mammal", "Any mammal", "England", cutoff_date="2025-01-03",
                          exclude_journey=("England", 2))
        self.assertTrue(result["question_matches"][0]["exact_match"])
        self.assertEqual({q["region"] for q in result["question_matches"]}, {"England", "Scotland"})
        self.assertIn("Otter", [x["answer"] for x in result["high_scoring_candidates"]])
        self.assertEqual({"England"}, {q["region"] for q in retrieve("Name a mammal", "Any mammal", cutoff_date="2025-01-02")["question_matches"]})

    def test_missing_cutoff_returns_no_future_evidence(self):
        self.assertEqual([], retrieve("Name a mammal")["question_matches"])

    def test_experimental_retrieval_is_cutoff_safe_and_has_provenance(self):
        result = retrieve_experimental("Name a mammal", "Any mammal", "England",
                                       cutoff_date="2025-01-03", exclude_journey=("England", 2))
        self.assertTrue(result["question_matches"])
        self.assertNotIn(("England", 2), {(q["region"], q["journey_number"]) for q in result["question_matches"]})
        otter = next(x for x in result["high_scoring_candidates"] if x["answer"] == "Otter")
        self.assertTrue(otter["provenance"])
        self.assertTrue(all(x["game_date"] < "2025-01-03" for x in result["question_matches"]))

    def test_experimental_retrieval_abstains_without_cutoff_or_match(self):
        self.assertTrue(retrieve_experimental("Name a mammal")["abstained"])
        result = retrieve_experimental("Completely unrelated phrase", "", cutoff_date="2025-01-03")
        self.assertTrue(result["abstained"])
        self.assertEqual([], result["high_scoring_candidates"])

    def test_first_accepted_scoring_and_unmatched_status(self):
        self.assertEqual({"score": 25, "accepted_position": 2, "unmatched": False, "accepted_candidate": "Lion"},
                         benchmark_solver.first_accepted_score(["wrong", "Lion"], {"lion": 25}))
        self.assertTrue(benchmark_solver.first_accepted_score(["Unknown"], {"lion": 25})["unmatched"])

    def test_sampling_is_reproducible_and_stratified(self):
        first = benchmark_solver.sample_questions(3, seed=7)
        second = benchmark_solver.sample_questions(3, seed=7)
        self.assertEqual([(x["question_id"], x["region"]) for x in first],
                         [(x["question_id"], x["region"]) for x in second])
        self.assertGreaterEqual(len({x["region"] for x in first}), 2)

    def test_journey_sampling_is_even_by_region_and_latter_half(self):
        journeys = benchmark_solver.sample_journeys(10, seed=3)
        counts = {}
        for region, number in journeys:
            counts[region] = counts.get(region, 0) + 1
        self.assertLessEqual(max(counts.values()) - min(counts.values()), 1)
        self.assertEqual(2, len(journeys))

    def test_resume_only_skips_completed_calls(self):
        output = Path(self.temp.name) / "results.jsonl"
        output.write_text(json.dumps({"question_id": 1, "strategy": "baseline", "status": "complete"}) + "\n" +
                          json.dumps({"question_id": 2, "strategy": "baseline", "status": "not_run_dry_run"}) + "\n")
        self.assertEqual({(1, "baseline")}, benchmark_solver._load_completed(output))

    def test_benchmark_output_caps_cover_saved_low_and_medium_response_tails(self):
        self.assertEqual(1100, benchmark_solver.output_token_limit("low"))
        self.assertEqual(1300, benchmark_solver.output_token_limit("medium"))

    def test_strategy_g_uses_high_confidence_low_reasoning_profile(self):
        profile = benchmark_solver.EXPERIMENTAL_STRATEGIES["G"]
        self.assertEqual("low", profile["reasoning"])
        self.assertEqual("confidence_gated", profile["retrieval"])
        self.assertEqual(0.60, profile["confidence_threshold"])

    def test_strategies_h_and_i_use_original_prompt_with_gated_retrieval(self):
        broad = benchmark_solver.EXPERIMENTAL_STRATEGIES["H"]
        selective = benchmark_solver.EXPERIMENTAL_STRATEGIES["I"]
        for profile in (broad, selective):
            self.assertEqual("original", profile["prompt"])
            self.assertEqual("low", profile["reasoning"])
            self.assertEqual("confidence_gated", profile["retrieval"])
        self.assertEqual(0.18, broad["confidence_threshold"])
        self.assertEqual(0.60, selective["confidence_threshold"])

    def test_candidate_detail_rows_preserve_structured_fields_and_position(self):
        rows = benchmark_solver.candidate_detail_rows([
            {"answer": "First", "reason": "Fits", "popularity": "low", "validity_confidence": "high"},
            {"answer": "Second", "reason": "Alternative", "popularity": "medium", "validity_confidence": "medium"},
        ])
        self.assertEqual(1, rows[0]["original_position"])
        self.assertEqual("First", rows[0]["answer"])
        self.assertEqual("low", rows[0]["popularity"])
        self.assertEqual("high", rows[0]["validity_confidence"])
        self.assertEqual(2, rows[1]["original_position"])

    def test_journey_sampling_prefers_questions_not_used_before(self):
        for journey in (3, 4):
            archive_database.save_journey("England", journey, f"2025-01-0{journey}", "x", 100,
                                          [question("Name a mammal", "Any mammal", [{"text": "Otter", "score": 100}], 1)])
        with archive_database.connect() as db:
            excluded = {db.execute("SELECT question_id FROM archive_questions WHERE region='England' AND journey_number=3").fetchone()[0]}
        selected = benchmark_solver.sample_journeys(1, regions=["England"], seed=2,
                                                     latter_half=True, excluded_question_ids=excluded)
        self.assertEqual([("England", 4)], selected)


if __name__ == "__main__":
    unittest.main()
