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
        with patch.object(ai_solver, "get_client", return_value=client):
            result = ai_solver.generate_candidates("Name a mammal", "Any mammal", count=1, structured_output=True)
        self.assertEqual("Otter", result[0]["answer"])
        self.assertEqual("json_schema", calls[0]["text"]["format"]["type"])

    def test_incomplete_response_reports_status(self):
        client = SimpleNamespace(responses=SimpleNamespace(create=lambda **kwargs: SimpleNamespace(
            output_text="", output=[], status="incomplete", incomplete_details={"reason": "max_output_tokens"})))
        with patch.object(ai_solver, "get_client", return_value=client):
            with self.assertRaisesRegex(RuntimeError, "status=incomplete"):
                ai_solver.generate_candidates("Name a mammal", "Any mammal", count=1)


if __name__ == "__main__":
    unittest.main()
