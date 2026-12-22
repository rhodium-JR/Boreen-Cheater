"""Parser tests using a saved, reduced archive HTML fixture."""

import unittest
from pathlib import Path

from archive_scraper import ArchiveParseError, decode_html, normalise_answer, parse_archive_html


FIXTURE_PATH = Path(__file__).parent / "fixtures" / "archive_journey_41.html"


class ArchiveParserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.html = FIXTURE_PATH.read_text(encoding="utf-8")

    def test_extracts_question_metadata_scores_and_collapsed_answers(self) -> None:
        journey = parse_archive_html(self.html, 41)

        self.assertEqual(journey.game_date, "2026-12-19")
        self.assertEqual(journey.maximum_score, 675)
        self.assertEqual(len(journey.questions), 7)
        first = journey.questions[0]
        self.assertEqual(first["category"], "English life")
        self.assertEqual(first["maximum_score"], 75)
        self.assertEqual(first["answer_count"], 4)
        self.assertEqual(first["answers"][0]["answer_text"], "Baubles (or other tree ornaments)")
        self.assertEqual(
            [answer["answer_text"] for answer in first["answers"]],
            ["Baubles (or other tree ornaments)", "Holly", "Wreath", "Tinsel"],
        )

    def test_preserves_accents_and_creates_normalised_matching_value(self) -> None:
        journey = parse_archive_html(self.html, 41)
        answer = journey.questions[2]["answers"][0]

        self.assertEqual(answer["answer_text"], "Éowyn")
        self.assertEqual(answer["normalised_answer"], "éowyn")
        self.assertEqual(normalise_answer("  Arsène   Wenger "), "arsène wenger")

    def test_repairs_a_legacy_cp1252_byte_inside_utf8_html(self) -> None:
        decoded = decode_html(b"Ars\xe8ne Wenger", "utf-8")

        self.assertEqual(decoded, "Arsène Wenger")

    def test_rejects_mismatched_collapsed_answer_count(self) -> None:
        malformed = self.html.replace("<summary>2 more</summary>", "<summary>3 more</summary>")

        with self.assertRaisesRegex(ArchiveParseError, "collapsed list says 3"):
            parse_archive_html(malformed, 41)

    def test_rejects_missing_question(self) -> None:
        malformed = self.html.replace('<section class="an-q" aria-labelledby="q7">', '<div aria-labelledby="q7">').replace("</section>\n</body>", "</div>\n</body>")

        with self.assertRaisesRegex(ArchiveParseError, "Expected seven questions"):
            parse_archive_html(malformed, 41)


if __name__ == "__main__":
    unittest.main()
