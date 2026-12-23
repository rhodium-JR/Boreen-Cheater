import json
import unittest
from types import SimpleNamespace
from types import SimpleNamespace
from unittest.mock import patch

import ai_solver


class SolverResponseTests(unittest.TestCase):
    def test_structured_output_is_opt_in_and_candidates_are_validated(self):
        payload = {"candidates": [{"answer": "Otter", "reason": "Mammal", "popularity": "low", "validity_confidence": "high"}]}
        calls = []
        client = SimpleNamespace(responses=SimpleNamespace(create=lambda **kwargs: SimpleNamespace(
            output_text=json.dumps(payload), output=[], status="completed", usage=None)))
        original_create = client.responses.create
        client.responses.create = lambda **kwargs: (calls.append(kwargs) or original_create(**kwargs))
        with patch.object(ai_solver, "get_client", return_value=client) as factory:
            result = ai_solver.generate_candidates("Name a mammal", "Any mammal", count=1,
                                                   structured_output=True, max_input_tokens=2500,
                                                   api_max_retries=0)
        self.assertEqual("Otter", result[0]["answer"])
        self.assertEqual("json_schema", calls[0]["text"]["format"]["type"])
        factory.assert_called_once_with(max_retries=0)

    def test_incomplete_response_reports_status(self):
        client = SimpleNamespace(responses=SimpleNamespace(create=lambda **kwargs: SimpleNamespace(
            output_text="", output=[], status="incomplete", incomplete_details={"reason": "max_output_tokens"})))
        with patch.object(ai_solver, "get_client", return_value=client):
            with self.assertRaisesRegex(RuntimeError, "status=incomplete"):
                ai_solver.generate_candidates("Name a mammal", "Any mammal", count=1)

    def test_input_budget_preflight_rejects_before_client_request(self):
        client_factory = unittest.mock.Mock()
        with patch.object(ai_solver, "get_client", client_factory):
            with self.assertRaises(ai_solver.InputTokenBudgetExceeded):
                ai_solver.generate_candidates("word " * 10000, "Any", max_input_tokens=2500)
        client_factory.assert_not_called()

    def test_candidate_evaluator_uses_structured_output_and_validates_pool_positions(self):
        client = SimpleNamespace(responses=SimpleNamespace(create=lambda **kwargs: SimpleNamespace(
            output_text=json.dumps({"selected_positions": [2, 4, 1]}), output=[], status="completed",
            usage=SimpleNamespace(input_tokens=42, output_tokens=8))))
        with patch.object(ai_solver, "get_client", return_value=client) as factory:
            result = ai_solver.evaluate_candidate_pool("Question", "Rule", "England",
                [{"answer": str(i)} for i in range(5)], evaluation_timeout_seconds=4)
        self.assertEqual([2, 4, 1], result["selected_positions"])
        factory.assert_called_once_with(max_retries=0, timeout=4)

    def test_enhanced_candidate_pool_prompt_preserves_original_answer_metadata(self):
        candidates = [{"answer": str(i), "reason": "reason", "popularity": "low",
                       "validity_confidence": "high"} for i in range(10)]
        calls = []
        client = SimpleNamespace(responses=SimpleNamespace(create=lambda **kwargs: (
            calls.append(kwargs) or SimpleNamespace(output_text=json.dumps({"candidates": candidates}),
                output=[], status="completed", usage=SimpleNamespace(input_tokens=80, output_tokens=150)))) )
        with patch.object(ai_solver, "get_client", return_value=client):
            result = ai_solver.generate_candidates("Q", "Rule", count=10, enhanced_pool=True,
                structured_output=True, max_output_tokens=1800, max_input_tokens=2500,
                api_max_retries=0, return_metadata=True)
        self.assertEqual(10, len(result["candidates"]))
        prompt = calls[0]["input"]
        self.assertIn("20-30", prompt)
        self.assertIn("ten closely related variants", prompt)
        self.assertEqual("json_schema", calls[0]["text"]["format"]["type"])

    def test_candidate_evaluator_rejects_duplicate_or_out_of_range_positions(self):
        for positions in ([1, 1, 2], [1, 2, 6]):
            client = SimpleNamespace(responses=SimpleNamespace())
            client.responses.create = lambda **kwargs: SimpleNamespace(output_text=json.dumps(
                {"selected_positions": positions}), output=[], status="completed", usage=None)
            with patch.object(ai_solver, "get_client", return_value=client):
                with self.assertRaisesRegex(RuntimeError, "invalid or duplicate"):
                    ai_solver.evaluate_candidate_pool("Q", "", "England", [{"answer": "x"}] * 5,
                        evaluation_timeout_seconds=2)


if __name__ == "__main__":
    unittest.main()
