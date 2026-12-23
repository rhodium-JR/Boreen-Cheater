"""Local, no-network regression tests for the production solver wrapper."""

import unittest
from unittest.mock import patch

import production_solver


class ProductionSolverTests(unittest.TestCase):
    def candidate_result(self, count=3):
        return {"candidates": [{"answer": str(i), "reason": "fits", "popularity": "low",
                                "validity_confidence": "high"} for i in range(count)],
                "input_tokens": 30, "output_tokens": 50}

    def test_historical_mode_is_default_and_uses_evaluated_settings(self):
        with patch.dict("os.environ", {"BOREEN_SOLVER_MODE": "historical"}, clear=True), \
             patch.object(production_solver, "archive_is_fresh", return_value=True), \
             patch.object(production_solver.archive_retrieval, "retrieve_experimental", return_value={
                 "confidence": .8, "abstained": False, "retrieval_seconds": .01,
                 "high_scoring_candidates": [{"answer": "Prior"}], "question_matches": []}) as retrieve, \
             patch.object(production_solver.archive_retrieval, "evidence_text", return_value="evidence"), \
             patch.object(production_solver, "generate_candidates", return_value=self.candidate_result()) as generate:
            result = production_solver.solve_question("Question", "Rule", "England", remaining_seconds=20,
                                                       active_journey=42, cutoff_date="2026-12-17")
        self.assertEqual("historical", result["mode"])
        self.assertTrue(result["retrieval_used"])
        kwargs = generate.call_args.kwargs
        self.assertTrue(kwargs["structured_output"])
        self.assertTrue(kwargs["experimental_prompt"])
        self.assertEqual(1100, kwargs["max_output_tokens"])
        self.assertEqual(2500, kwargs["max_input_tokens"])
        self.assertEqual(0, kwargs["api_max_retries"])
        retrieval_call = retrieve.call_args
        self.assertEqual(("England", 42), retrieval_call.args[5])
        self.assertEqual(.18, retrieval_call.kwargs["confidence_threshold"])

    def test_enhanced_default_runs_pool_then_evaluator_and_logs_order(self):
        pool = self.candidate_result(10)
        evaluation = {"selected_positions": [4, 2, 8], "input_tokens": 90, "output_tokens": 12}
        with patch.dict("os.environ", {}, clear=True), \
             patch.object(production_solver, "generate_candidates", return_value=pool) as generate, \
             patch.object(production_solver, "evaluate_candidate_pool", return_value=evaluation) as evaluate:
            result = production_solver.solve_question("Q", "Rule", "England", remaining_seconds=24)
        self.assertEqual("enhanced", result["mode"])
        self.assertEqual(10, len(result["candidate_pool"]))
        self.assertEqual(["3", "1", "7"], [item["answer"] for item in result["candidates"]])
        self.assertTrue(result["evaluation_changed_ranking"])
        self.assertEqual("completed", result["evaluation_status"])
        self.assertEqual(2, len(result["ai_calls"]))
        self.assertEqual("candidate_generation", result["ai_calls"][0]["name"])
        self.assertEqual("candidate_evaluation", result["ai_calls"][1]["name"])
        self.assertEqual(0, generate.call_args.kwargs["api_max_retries"])
        self.assertTrue(generate.call_args.kwargs["enhanced_pool"])
        self.assertLessEqual(evaluate.call_args.kwargs["evaluation_timeout_seconds"], 5)

    def test_enhanced_evaluator_failure_uses_first_stage_order(self):
        pool = self.candidate_result(10)
        with patch.dict("os.environ", {"BOREEN_SOLVER_MODE": "enhanced"}), \
             patch.object(production_solver, "generate_candidates", return_value=pool), \
             patch.object(production_solver, "evaluate_candidate_pool", side_effect=TimeoutError("late")):
            result = production_solver.solve_question("Q", "R", "England", remaining_seconds=24)
        self.assertEqual(["0", "1", "2"], [item["answer"] for item in result["candidates"]])
        self.assertEqual("failed", result["evaluation_status"])
        self.assertEqual("used_first_stage_ranking", result["fallback_behavior"])

    def test_enhanced_skips_evaluator_when_generation_leaves_no_safe_time(self):
        pool = self.candidate_result(10)
        with patch.dict("os.environ", {"BOREEN_SOLVER_MODE": "enhanced"}), \
             patch.object(production_solver, "generate_candidates", return_value=pool), \
             patch.object(production_solver, "evaluate_candidate_pool") as evaluate, \
             patch.object(production_solver.time, "monotonic", side_effect=[0, 21]):
            result = production_solver.solve_question("Q", "R", "England", remaining_seconds=24)
        evaluate.assert_not_called()
        self.assertEqual("skipped_insufficient_time", result["evaluation_status"])

    def test_missing_archive_still_makes_one_no_evidence_call(self):
        with patch.dict("os.environ", {}, clear=True), \
             patch.object(production_solver, "archive_is_fresh", return_value=False), \
             patch.object(production_solver, "generate_candidates", return_value=self.candidate_result()) as generate:
            result = production_solver.solve_question("Q", "R", "England", remaining_seconds=20)
        self.assertEqual(3, len(result["candidates"]))
        self.assertFalse(result["retrieval_used"])
        generate.assert_called_once()
        self.assertEqual("", generate.call_args.kwargs["additional_evidence"])

    def test_insufficient_time_prevents_api_call(self):
        with patch.dict("os.environ", {"BOREEN_SOLVER_MODE": "legacy"}), \
             patch.object(production_solver, "generate_candidates") as generate:
            result = production_solver.solve_question("Q", "R", "England", remaining_seconds=7.9)
        generate.assert_not_called()
        self.assertIn("insufficient question time", result["error"])

    def test_generation_failure_with_evidence_retries_once_without_evidence_when_time_allows(self):
        responses = [RuntimeError("failure"), self.candidate_result()]
        with patch.dict("os.environ", {"BOREEN_SOLVER_MODE": "historical"}, clear=True), \
             patch.object(production_solver, "archive_is_fresh", return_value=True), \
             patch.object(production_solver.archive_retrieval, "retrieve_experimental", return_value={
                 "confidence": .8, "abstained": False, "retrieval_seconds": 0,
                 "high_scoring_candidates": [{"answer": "Prior"}], "question_matches": []}), \
             patch.object(production_solver.archive_retrieval, "evidence_text", return_value="evidence"), \
             patch.object(production_solver, "generate_candidates", side_effect=responses) as generate:
            result = production_solver.solve_question("Q", "R", "England", remaining_seconds=20)
        self.assertEqual(2, generate.call_count)
        self.assertEqual("evidence", generate.call_args_list[0].kwargs["additional_evidence"])
        self.assertEqual("", generate.call_args_list[1].kwargs["additional_evidence"])
        self.assertIn("retried_once_without_historical_evidence", result["fallback_behavior"])


if __name__ == "__main__":
    unittest.main()
