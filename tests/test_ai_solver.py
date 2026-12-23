import json
import unittest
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


if __name__ == "__main__":
    unittest.main()
