import unittest

from archive_matching import match_answer


class ArchiveMatchingTests(unittest.TestCase):
    def test_strict_matching_preserves_current_archive_key(self):
        self.assertEqual(0, match_answer("Clams", {"clam": 100}, "strict")["score"])

    def test_validated_plural_and_qualifier_rules(self):
        self.assertEqual(100, match_answer("Clams", {"clam": 100}, "validated")["score"])
        self.assertEqual(75, match_answer("Dick Wilkins", {"dick wilkins (scrooge's fellow apprentice)": 75}, "validated")["score"])

    def test_diagnostic_similarity_never_awards(self):
        result = match_answer("Gat Holm", {"gateholm island": 100}, "diagnostic")
        self.assertEqual(0, result["score"])
        self.assertIn("similarity", result)

    def test_ambiguous_near_match_stays_unmatched(self):
        self.assertEqual(0, match_answer("Gateholm", {"Grassholm": 75}, "validated")["score"])


if __name__ == "__main__":
    unittest.main()
