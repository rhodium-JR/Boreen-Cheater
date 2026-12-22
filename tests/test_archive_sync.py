"""Tests for post-journey historical archive synchronisation."""

import io
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import requests

import All
import archive_database
import archive_scraper
import browser


FIXTURE_PATH = Path(__file__).parent / "fixtures" / "archive_journey_41.html"


def html_for(journey_number: int) -> str:
    """Return fixture HTML whose title identifies the requested journey."""
    return FIXTURE_PATH.read_text(encoding="utf-8").replace(
        "#041", f"#{journey_number:03d}"
    )


def stored_fixture(region: str, journey_number: int) -> None:
    """Store a validated fixture journey in the isolated archive database."""
    parsed = archive_scraper.parse_archive_html(html_for(journey_number), journey_number)
    archive_database.save_journey(
        region,
        journey_number,
        parsed.game_date,
        f"https://example.test/answers/{journey_number}",
        parsed.maximum_score,
        parsed.questions,
    )


class ArchiveSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path_patch = patch.object(
            archive_database, "DB_PATH", Path(self.temp_dir.name) / "archive.db"
        )
        self.db_path_patch.start()
        archive_scraper._SYNC_ATTEMPTED.clear()
        archive_database.initialise()

    def tearDown(self) -> None:
        archive_scraper._SYNC_ATTEMPTED.clear()
        self.db_path_patch.stop()
        self.temp_dir.cleanup()

    def fetch_fixture(self, url: str) -> str:
        match = re.search(r"/answers/(\d+)$", url)
        assert match
        return html_for(int(match.group(1)))

    def sync_quietly(self, region: str, current_number: int) -> dict:
        with redirect_stdout(io.StringIO()):
            return archive_scraper.sync_region_archives(region, current_number)

    def test_normal_daily_update_collects_only_prior_journey(self) -> None:
        stored_fixture("England", 1)
        output = io.StringIO()
        with patch.object(archive_scraper.ArchiveScraper, "fetch", side_effect=self.fetch_fixture) as fetch:
            with redirect_stdout(output):
                result = archive_scraper.sync_region_archives("England", 3)

        self.assertEqual(fetch.call_count, 1)
        self.assertTrue(fetch.call_args.args[0].endswith("/answers/2"))
        self.assertIsNone(archive_database.journey_record("England", 3))
        self.assertEqual(result["new_journeys"], 1)
        self.assertEqual(result["new_questions"], 7)
        self.assertIn("Archive database successfully updated.", output.getvalue())

    def test_already_current_region_makes_no_http_request(self) -> None:
        stored_fixture("England", 1)
        stored_fixture("England", 2)
        output = io.StringIO()
        with patch.object(archive_scraper.ArchiveScraper, "fetch") as fetch:
            with redirect_stdout(output):
                result = archive_scraper.sync_region_archives("England", 3)

        fetch.assert_not_called()
        self.assertEqual(result["new_journeys"], 0)
        self.assertIn("Historical archive — England: Up to date.", output.getvalue())

    def test_collects_several_missing_journeys_newest_first(self) -> None:
        with patch.object(archive_scraper.ArchiveScraper, "fetch", side_effect=self.fetch_fixture) as fetch:
            self.sync_quietly("England", 4)

        urls = [call.args[0] for call in fetch.call_args_list]
        self.assertEqual(
            urls,
            [
                "https://boreen.co.uk/answers/3",
                "https://boreen.co.uk/answers/2",
                "https://boreen.co.uk/answers/1",
            ],
        )
        self.assertEqual(archive_database.regional_statistics("England")["journeys"], 3)

    def test_regional_current_numbers_are_independent(self) -> None:
        with patch.object(archive_scraper.ArchiveScraper, "fetch", side_effect=self.fetch_fixture) as fetch:
            self.sync_quietly("England", 3)
            self.sync_quietly("Wales", 2)

        urls = [call.args[0] for call in fetch.call_args_list]
        self.assertIn("https://boreen.co.uk/answers/2", urls)
        self.assertIn("https://wales.boreen.ie/answers/1", urls)
        self.assertIsNone(archive_database.journey_record("Wales", 2))

    def test_previously_unavailable_journey_is_retried_and_saved(self) -> None:
        stored_fixture("England", 1)
        archive_database.record_failure(
            "England", 2, "https://boreen.co.uk/answers/2", "unavailable", "HTTP 404"
        )
        with archive_database.connect() as connection:
            connection.execute(
                "UPDATE archive_journeys SET last_attempt_at = ? WHERE region = ? AND journey_number = ?",
                ("2000-01-01T00:00:00+00:00", "England", 2),
            )

        with patch.object(archive_scraper.ArchiveScraper, "fetch", side_effect=self.fetch_fixture) as fetch:
            result = self.sync_quietly("England", 3)

        fetch.assert_called_once()
        self.assertEqual(archive_database.journey_record("England", 2)["scrape_status"], "success")
        self.assertEqual(result["new_journeys"], 1)

    def test_recent_older_404_is_cooled_down_but_expected_predecessor_is_checked(self) -> None:
        archive_database.record_failure(
            "England", 1, "https://boreen.co.uk/answers/1", "unavailable", "HTTP 404"
        )
        response = requests.Response()
        response.status_code = 404
        not_found = requests.HTTPError("404 Not Found", response=response)

        with patch.object(
            archive_scraper.ArchiveScraper, "fetch", side_effect=not_found
        ) as fetch, redirect_stdout(io.StringIO()):
            archive_scraper.sync_region_archives("England", 3)

        fetch.assert_called_once()
        self.assertTrue(fetch.call_args.args[0].endswith("/answers/2"))

    def test_disable_setting_prevents_sync_and_sync_errors_do_not_escape(self) -> None:
        output = io.StringIO()
        with (
            patch.dict("os.environ", {"BOREEN_ARCHIVE_SYNC": "0"}),
            patch.object(archive_scraper, "sync_region_archives") as sync,
            redirect_stdout(output),
        ):
            browser.sync_historical_archive("England", "003")
        sync.assert_not_called()
        self.assertIn("sync disabled", output.getvalue())

        output = io.StringIO()
        with (
            patch.dict("os.environ", {"BOREEN_ARCHIVE_SYNC": "1"}),
            patch.object(archive_scraper, "sync_region_archives", side_effect=OSError("disk error")),
            patch.object(browser, "update_historical_analysis"),
            redirect_stdout(output),
        ):
            browser.sync_historical_archive("England", "003")
        self.assertIn("update failed", output.getvalue())
        self.assertIn("Will retry next run", output.getvalue())

    def test_network_failure_is_reported_but_not_raised(self) -> None:
        output = io.StringIO()
        with patch.object(
            archive_scraper.ArchiveScraper,
            "fetch",
            side_effect=requests.ConnectionError("offline"),
        ):
            with redirect_stdout(output):
                result = archive_scraper.sync_region_archives("England", 2)

        self.assertEqual(result["failed"], 1)
        self.assertIn("archive request(s) failed", output.getvalue())
        self.assertEqual(archive_database.journey_record("England", 1)["scrape_status"], "failed")

    def test_repeat_sync_in_one_process_does_not_repeat_unavailable_request(self) -> None:
        response = requests.Response()
        response.status_code = 404
        not_found = requests.HTTPError("404 Not Found", response=response)
        with patch.object(
            archive_scraper.ArchiveScraper, "fetch", side_effect=not_found
        ) as fetch, redirect_stdout(io.StringIO()):
            archive_scraper.sync_region_archives("England", 2)
            archive_scraper.sync_region_archives("England", 2)

        fetch.assert_called_once()

    def test_already_completed_game_branch_also_triggers_sync(self) -> None:
        class FakeLocator:
            def __init__(self, text: str, visible: bool = True) -> None:
                self.text = text
                self.visible = visible

            def inner_text(self, timeout: int = 250) -> str:
                return self.text

            def count(self) -> int:
                return 1

            def is_visible(self) -> bool:
                return self.visible

        class FakePage:
            def title(self) -> str:
                return "Boreen test"

            def goto(self, *args, **kwargs) -> None:
                pass

            def locator(self, selector: str) -> FakeLocator:
                if selector == browser.ISSUE_SELECTOR:
                    return FakeLocator("Journey #003")
                if selector == browser.COPY_RESULT_SELECTOR:
                    return FakeLocator("Copy result")
                if selector == browser.FINAL_TOTAL_SELECTOR:
                    return FakeLocator("650 miles")
                raise AssertionError(f"Unexpected locator: {selector}")

        class FakeContext:
            pages = [FakePage()]

            def close(self) -> None:
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args) -> None:
                pass

        class FakeFirefox:
            def launch_persistent_context(self, **kwargs) -> FakeContext:
                return FakeContext()

        class FakePlaywright:
            firefox = FakeFirefox()

        class FakePlaywrightManager:
            def __enter__(self) -> FakePlaywright:
                return FakePlaywright()

            def __exit__(self, *args) -> None:
                pass

        with (
            patch.object(browser, "sync_playwright", return_value=FakePlaywrightManager()),
            patch.object(browser.db, "ensure_journey", return_value=True),
            patch.object(browser.db, "save_issue_number") as save_issue,
            patch.object(browser.db, "save_final_result") as save_result,
            patch.object(browser, "sync_historical_archive") as sync,
            redirect_stdout(io.StringIO()),
        ):
            browser.run_journey(region="England")

        save_issue.assert_called_once_with("England", "003")
        save_result.assert_called_once_with("England", 650, None)
        sync.assert_called_once_with("England", "003")

    def test_all_launcher_dispatches_all_five_shared_region_workflows(self) -> None:
        launched: list[str] = []
        with (
            patch.object(All, "run_region", side_effect=lambda key: launched.append(key)),
            patch.object(All.db, "daily_summary", return_value={}),
            patch.object(All, "update_archive_analysis") as analyse,
            redirect_stdout(io.StringIO()),
        ):
            All.main()

        self.assertEqual(launched, ["ireland", "england", "scotland", "usa", "wales"])
        analyse.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
