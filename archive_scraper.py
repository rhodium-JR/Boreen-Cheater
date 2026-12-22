"""Collect public historical Boreen answers into a separate SQLite archive."""

from __future__ import annotations

import argparse
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup, Tag
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

import archive_database as archive_db
from regions import REGIONS


# The initial archive range requested for the first collection. Pass --end to
# include later journeys as Boreen publishes them.
INITIAL_END_JOURNEY = 41
REQUEST_TIMEOUT_SECONDS = 20
REQUEST_DELAY_SECONDS = 1.0
MAX_RETRIES = 2
UNAVAILABLE_RETRY_AFTER = timedelta(hours=20)
_SYNC_ATTEMPTED: set[tuple[str, int]] = set()


class ArchiveParseError(ValueError):
    """Raised when an archive page is missing required or consistent data."""


@dataclass
class ParsedJourney:
    """Validated journey metadata and its question/answer records."""

    journey_number: int
    game_date: str
    questions: list[dict[str, Any]]
    maximum_score: int
    warnings: list[str]


def normalise_answer(answer: str) -> str:
    """Create a stable matching form while retaining original text separately."""
    compatibility_text = unicodedata.normalize("NFKC", answer)
    return " ".join(compatibility_text.casefold().split())


def decode_html(content: bytes, encoding: str | None = "utf-8") -> str:
    """Decode mostly UTF-8 HTML while preserving occasional legacy bytes."""
    selected_encoding = (encoding or "utf-8").lower()
    try:
        return content.decode(selected_encoding)
    except UnicodeDecodeError:
        # A sampled archive page declares UTF-8 but contains a few CP1252
        # punctuation/accent bytes. Keep valid UTF-8 sequences intact and map
        # only invalid bytes through CP1252 instead of replacing them with �.
        decoded = content.decode("utf-8", errors="surrogateescape")
        repaired = []
        for character in decoded:
            codepoint = ord(character)
            if 0xDC80 <= codepoint <= 0xDCFF:
                raw_byte = bytes((codepoint - 0xDC00,))
                repaired.append(raw_byte.decode("cp1252", errors="replace"))
            else:
                repaired.append(character)
        return "".join(repaired)


def _answer_text(item: Tag) -> str:
    """Read an answer with display spacing and punctuation preserved."""
    text = " ".join(item.get_text(" ", strip=True).split())
    text = re.sub(r"\s+([,.;:!?%)\]])", r"\1", text)
    return re.sub(r"([\(\[])\s+", r"\1", text)


def _journey_date(soup: BeautifulSoup) -> str:
    """Read the publication date from the archive page description."""
    description = soup.select_one('meta[name="description"]')
    content = description.get("content", "") if description else ""
    match = re.search(
        r"\b(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s*"
        r"(\d{1,2}\s+[A-Za-z]+\s+\d{4}|[A-Za-z]+\s+\d{1,2},\s+\d{4})\b",
        content,
        re.IGNORECASE,
    )
    if not match:
        raise ArchiveParseError("Journey date was not found in the page description")
    try:
        date_text = match.group(1)
        for date_format in ("%d %B %Y", "%B %d, %Y"):
            try:
                return datetime.strptime(date_text, date_format).date().isoformat()
            except ValueError:
                continue
        raise ValueError(date_text)
    except ValueError as exc:
        raise ArchiveParseError(f"Unrecognised journey date: {match.group(1)}") from exc


def _question_number(section: Tag) -> int:
    """Extract a question number from the archive section's semantic labels."""
    label = section.get("aria-labelledby", "")
    match = re.search(r"(\d+)$", label)
    if not match:
        category = section.select_one(".an-meta .cat")
        category_text = category.get_text(" ", strip=True) if category else ""
        match = re.search(r"\bQuestion\s+(\d+)\b", category_text, re.IGNORECASE)
    if not match:
        raise ArchiveParseError("A question section has no readable question number")
    return int(match.group(1))


def _extract_category(section: Tag) -> str | None:
    """Return the category text without the displayed question number."""
    category = section.select_one(".an-meta .cat")
    if category is None:
        return None
    text = category.get_text(" ", strip=True)
    return re.sub(r"^Question\s+\d+\s*[·•-]\s*", "", text, flags=re.IGNORECASE).strip() or None


def parse_archive_html(html: str, expected_journey: int) -> ParsedJourney:
    """Parse and validate a raw Boreen answer archive page."""
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    title_match = re.search(r"Journey\s+#?0*(\d+)\s+answers", title, re.IGNORECASE)
    if not title_match:
        raise ArchiveParseError("Page title does not identify a Boreen answer journey")
    journey_number = int(title_match.group(1))
    if journey_number != expected_journey:
        raise ArchiveParseError(
            f"Requested journey {expected_journey}, but page identifies journey {journey_number}"
        )

    sections = soup.select("section.an-q")
    if len(sections) != 7:
        raise ArchiveParseError(f"Expected seven questions, found {len(sections)}")

    questions = []
    seen_question_numbers: set[int] = set()
    warnings: list[str] = []
    for section in sections:
        number = _question_number(section)
        if number in seen_question_numbers:
            raise ArchiveParseError(f"Question number {number} appears more than once")
        seen_question_numbers.add(number)

        prompt = section.select_one("h2.an-prompt")
        if prompt is None:
            raise ArchiveParseError(f"Question {number} is missing h2.an-prompt")
        question_text = prompt.get_text(" ", strip=True)
        if not question_text:
            raise ArchiveParseError(f"Question {number} has empty question text")
        rule = section.select_one("p.rule")
        acceptance_rule = rule.get_text(" ", strip=True) if rule else None

        answers: list[dict[str, Any]] = []
        seen_answers: set[tuple[str, int]] = set()
        for tier in section.select("div.an-tier"):
            score_element = tier.select_one("span.an-km")
            if score_element is None:
                raise ArchiveParseError(f"Question {number} has a scoring tier without span.an-km")
            score_match = re.search(r"\d+", score_element.get_text(" ", strip=True))
            if not score_match:
                raise ArchiveParseError(f"Question {number} has an unreadable score band")
            score = int(score_match.group())

            # A tier's ul includes both visible and details.an-more answer lists.
            list_items = tier.select("ul.an-names li")
            if not list_items:
                continue

            for details in tier.select("details.an-more"):
                summary = details.select_one("summary")
                summary_text = summary.get_text(" ", strip=True) if summary else ""
                additional_match = re.search(r"([\d,]+)\s+more\b", summary_text, re.I)
                if additional_match:
                    stated_count = int(additional_match.group(1).replace(",", ""))
                    actual_count = len(details.select("ul.an-names li"))
                    if stated_count != actual_count:
                        warnings.append(
                            f"Q{number} score {score}: collapsed list says {stated_count} "
                            f"additional answers but contains {actual_count}"
                        )

            for item in list_items:
                answer_text = _answer_text(item)
                if not answer_text:
                    raise ArchiveParseError(f"Question {number} contains an empty answer")
                normalized = normalise_answer(answer_text)
                unique_key = (normalized, score)
                if unique_key in seen_answers:
                    continue
                seen_answers.add(unique_key)
                answers.append(
                    {
                        "answer_text": answer_text,
                        "normalised_answer": normalized,
                        "score": score,
                    }
                )

        if not answers:
            raise ArchiveParseError(f"Question {number} has no answer in any scoring tier")
        maximum_score = max(answer["score"] for answer in answers)
        questions.append(
            {
                "question_number": number,
                "category": _extract_category(section),
                "question_text": question_text,
                "acceptance_rule": acceptance_rule,
                "maximum_score": maximum_score,
                "answer_count": len(answers),
                "answers": answers,
            }
        )

    if seen_question_numbers != set(range(1, 8)):
        raise ArchiveParseError(
            "Question numbers are incomplete or unexpected: "
            + ", ".join(map(str, sorted(seen_question_numbers)))
        )
    if warnings:
        raise ArchiveParseError("; ".join(warnings))

    questions.sort(key=lambda question: question["question_number"])
    return ParsedJourney(
        journey_number=journey_number,
        game_date=_journey_date(soup),
        questions=questions,
        maximum_score=sum(question["maximum_score"] for question in questions),
        warnings=warnings,
    )


class ArchiveScraper:
    """Fetch, validate and persist archive journeys at a modest rate."""

    def __init__(self, delay: float, timeout: float, retries: int) -> None:
        self.delay = max(0.0, delay)
        self.timeout = timeout
        self.last_request_started: float | None = None
        self.session = requests.Session()
        retry_policy = Retry(
            total=retries,
            connect=retries,
            read=retries,
            status=retries,
            backoff_factor=0.8,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({"GET"}),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry_policy)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        self.session.headers.update(
            {"User-Agent": "BoreenHistoricalArchive/1.0 (polite public archive collection)"}
        )

    def close(self) -> None:
        """Close the HTTP session."""
        self.session.close()

    def fetch(self, url: str) -> str:
        """Fetch one archive page with timeout and inter-request delay."""
        if self.last_request_started is not None:
            remaining = self.delay - (time.monotonic() - self.last_request_started)
            if remaining > 0:
                time.sleep(remaining)
        self.last_request_started = time.monotonic()
        response = self.session.get(url, timeout=self.timeout)
        response.raise_for_status()
        return decode_html(response.content, response.encoding)


def _archive_url(region_key: str, journey_number: int) -> str:
    """Build an archive URL from the existing regional configuration."""
    base_url = REGIONS[region_key]["url"]
    return urljoin(base_url.rstrip("/") + "/", f"answers/{journey_number}")


def _progress_line(region_name: str, journey_number: int, parsed: ParsedJourney) -> None:
    """Print per-question collection counts in a compact readable format."""
    print(f"{region_name} | Journey {journey_number:03d}")
    total_answers = 0
    for question in parsed.questions:
        total_answers += question["answer_count"]
        print(
            f"  Q{question['question_number']} | {question['maximum_score']:3d} maximum "
            f"| {question['answer_count']:4d} answers"
        )
    print(f"  Maximum journey score: {parsed.maximum_score}")
    print(f"  Total answers collected: {total_answers}")


def _print_summary(
    regions: list[str],
    successes: dict[str, int],
    skipped: dict[str, int],
    failed: dict[str, int],
) -> None:
    """Print run outcomes and the archive statistics for each edition."""
    print("\n========== ARCHIVE SCRAPE SUMMARY ==========")
    print(f"Journeys successfully collected: {sum(successes.values())}")
    print(f"Journeys skipped: {sum(skipped.values())}")
    print(f"Journeys unavailable or failed: {sum(failed.values())}")
    all_stats = [
        archive_db.regional_statistics(REGIONS[key]["name"])
        for key in regions
    ]
    total_journeys = sum(stats["journeys"] for stats in all_stats)
    total_questions = sum(stats["questions"] for stats in all_stats)
    total_answers = sum(stats["answers"] for stats in all_stats)
    total_questions_with_100 = sum(stats["questions_with_100"] for stats in all_stats)
    total_questions_at_most_75 = sum(stats["questions_at_most_75"] for stats in all_stats)
    total_bands: dict[int, int] = {}
    for stats in all_stats:
        for score, count in stats["answers_by_score"].items():
            total_bands[score] = total_bands.get(score, 0) + count
    weighted_average = (
        sum(stats["average_journey_score"] * stats["journeys"] for stats in all_stats
            if stats["average_journey_score"] is not None)
        / total_journeys
        if total_journeys else None
    )
    print(
        f"Archive totals: {total_journeys} journeys, {total_questions} questions, "
        f"{total_answers} answers"
    )
    print(
        "Answers by score band: "
        + (", ".join(f"{score}: {count}" for score, count in sorted(total_bands.items(), reverse=True))
           if total_bands else "none")
    )
    if total_questions:
        print(
            f"Questions with 100-point answers: "
            f"{100 * total_questions_with_100 / total_questions:.1f}%"
        )
        print(
            f"Questions with maximum score <=75: "
            f"{100 * total_questions_at_most_75 / total_questions:.1f}%"
        )
    print(
        "Average maximum journey score: "
        + (f"{weighted_average:.2f}" if weighted_average is not None else "n/a")
    )
    for region_key in regions:
        name = REGIONS[region_key]["name"]
        stats = archive_db.regional_statistics(name)
        total_questions = stats["questions"]
        pct_100 = (
            100 * stats["questions_with_100"] / total_questions
            if total_questions else 0.0
        )
        pct_75_or_lower = (
            100 * stats["questions_at_most_75"] / total_questions
            if total_questions else 0.0
        )
        average_score = stats["average_journey_score"]
        average_text = f"{average_score:.2f}" if average_score is not None else "n/a"
        print(f"\n{name}: collected {successes[region_key]}, skipped {skipped[region_key]}, "
              f"unavailable/failed {failed[region_key]}")
        print(
            f"  Archive totals: {stats['journeys']} journeys, {total_questions} questions, "
            f"{stats['answers']} answers"
        )
        band_summary = ", ".join(
            f"{score}: {count}" for score, count in stats["answers_by_score"].items()
        ) or "none"
        print(f"  Answers by score band: {band_summary}")
        print(f"  Questions with 100-point answers: {pct_100:.1f}%")
        print(f"  Questions with maximum score <=75: {pct_75_or_lower:.1f}%")
        print(f"  Average maximum journey score: {average_text}")


def scrape_archives(
    region_keys: list[str],
    start: int,
    end: int,
    force: bool = False,
    delay: float = REQUEST_DELAY_SECONDS,
    timeout: float = REQUEST_TIMEOUT_SECONDS,
    retries: int = MAX_RETRIES,
    journey_numbers: list[int] | None = None,
    show_progress: bool = True,
    show_summary: bool = True,
) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    """Scrape a range of journeys for selected regions and print a summary."""
    if start < 1 or end < start:
        raise ValueError("Journey range must satisfy 1 <= start <= end")
    numbers = (
        list(range(start, end + 1))
        if journey_numbers is None
        else list(dict.fromkeys(journey_numbers))
    )
    if any(number < start or number > end for number in numbers):
        raise ValueError("Every requested journey number must be inside the supplied range")
    archive_db.initialise()
    successes = {key: 0 for key in region_keys}
    skipped = {key: 0 for key in region_keys}
    failed = {key: 0 for key in region_keys}
    scraper = ArchiveScraper(delay=delay, timeout=timeout, retries=retries)
    try:
        for region_key in region_keys:
            region_name = REGIONS[region_key]["name"]
            for journey_number in numbers:
                url = _archive_url(region_key, journey_number)
                existing = archive_db.journey_record(region_name, journey_number)
                if (
                    existing
                    and existing["scrape_status"] == "success"
                    and not existing["last_error"]
                    and not force
                ):
                    skipped[region_key] += 1
                    if show_progress:
                        print(f"{region_name} | Journey {journey_number:03d} | already collected, skipped")
                    continue

                if show_progress:
                    print(f"{region_name} | Journey {journey_number:03d} | fetching {url}")
                try:
                    html = scraper.fetch(url)
                    parsed = parse_archive_html(html, journey_number)
                    archive_db.save_journey(
                        region_name,
                        journey_number,
                        parsed.game_date,
                        url,
                        parsed.maximum_score,
                        parsed.questions,
                    )
                except requests.HTTPError as exc:
                    status_code = exc.response.status_code if exc.response is not None else None
                    status = "unavailable" if status_code in (404, 410) else "failed"
                    message = f"HTTP {status_code}: {exc}" if status_code else str(exc)
                    archive_db.record_failure(
                        region_name, journey_number, url, status, message
                    )
                    failed[region_key] += 1
                    if show_progress:
                        print(f"  {status}: {message}")
                except (requests.RequestException, ArchiveParseError) as exc:
                    archive_db.record_failure(
                        region_name, journey_number, url, "failed", str(exc)
                    )
                    failed[region_key] += 1
                    if show_progress:
                        print(f"  failed: {exc}")
                else:
                    successes[region_key] += 1
                    if show_progress:
                        _progress_line(region_name, journey_number, parsed)
    finally:
        scraper.close()

    if show_summary:
        _print_summary(region_keys, successes, skipped, failed)
    return successes, skipped, failed


def sync_region_archives(
    region_name: str,
    current_journey_number: int,
) -> dict[str, int | None]:
    """Collect missing published journeys older than the active journey.

    Successfully archived journeys are skipped. Missing or previously
    unavailable numbers are considered once in descending order for this
    process run, so recent journeys are checked first and one unavailable page
    is never requested twice by repeated calls in the same process.
    """
    region_key = next(
        (key for key, config in REGIONS.items() if config["name"] == region_name),
        None,
    )
    if region_key is None:
        raise ValueError(f"Unknown Boreen region: {region_name}")
    if current_journey_number < 1:
        raise ValueError("Current journey number must be positive")

    archive_db.initialise()
    now = datetime.now(timezone.utc)

    def is_retry_eligible(number: int) -> bool:
        record = archive_db.journey_record(region_name, number)
        if record is None:
            return True
        if record["scrape_status"] == "success":
            return bool(record["last_error"])
        if record["scrape_status"] != "unavailable":
            return True
        # Always check the immediately preceding journey once per process; it
        # is the most likely newly published page. Older 404s get a cooldown.
        if number == current_journey_number - 1:
            return True
        attempted_at = record["last_attempt_at"]
        if not attempted_at:
            return True
        try:
            last_attempt = datetime.fromisoformat(attempted_at)
            if last_attempt.tzinfo is None:
                last_attempt = last_attempt.replace(tzinfo=timezone.utc)
        except ValueError:
            return True
        return now - last_attempt >= UNAVAILABLE_RETRY_AFTER

    eligible_numbers = [
        number
        for number in range(current_journey_number - 1, 0, -1)
        if (
            (region_name, number) not in _SYNC_ATTEMPTED
            and is_retry_eligible(number)
        )
    ]
    for number in eligible_numbers:
        _SYNC_ATTEMPTED.add((region_name, number))

    before = archive_db.regional_statistics(region_name)
    successes = {region_key: 0}
    failed = {region_key: 0}
    if eligible_numbers:
        successes, _, failed = scrape_archives(
            [region_key],
            1,
            current_journey_number - 1,
            journey_numbers=eligible_numbers,
            show_progress=False,
            show_summary=False,
        )
    after = archive_db.regional_statistics(region_name)
    latest_published = archive_db.latest_successful_journey(region_name)
    expected_previous = current_journey_number - 1
    expected_record = (
        archive_db.journey_record(region_name, expected_previous)
        if expected_previous > 0 else None
    )
    still_missing = [
        number
        for number in range(1, current_journey_number)
        if (
            (record := archive_db.journey_record(region_name, number)) is None
            or record["scrape_status"] != "success"
            or record["last_error"]
        )
    ]

    new_journeys = successes[region_key]
    new_questions = max(0, after["questions"] - before["questions"])
    new_answers = max(0, after["answers"] - before["answers"])
    if not new_journeys and not still_missing:
        print(f"Historical archive — {region_name}: Up to date.")
    else:
        print(f"Historical archive update — {region_name}")
        print(
            "  Latest published journey: "
            + (f"#{latest_published:03d}" if latest_published is not None else "not known")
        )
        print(f"  New journeys collected: {new_journeys}")
        print(f"  New questions collected: {new_questions}")
        print(f"  New answers collected: {new_answers:,}")
        if (
            expected_previous > 0
            and expected_record is not None
            and expected_record["scrape_status"] == "unavailable"
        ):
            print(
                f"Historical archive — {region_name}: Journey #{expected_previous:03d} "
                "not yet available. Will retry during the next run."
            )
        elif failed[region_key]:
            print(
                f"  {failed[region_key]} archive request(s) failed; "
                "they will be retried during a later run."
            )
        elif still_missing:
            print(
                f"  {len(still_missing)} older journey(s) are still unavailable; "
                "they will be retried during a later run."
            )
        else:
            print("  Archive database successfully updated.")

    return {
        "latest_published": latest_published,
        "new_journeys": new_journeys,
        "new_questions": new_questions,
        "new_answers": new_answers,
        "failed": failed[region_key],
        "missing": len(still_missing),
    }


def build_argument_parser() -> argparse.ArgumentParser:
    """Create the archive scraper command-line argument parser."""
    parser = argparse.ArgumentParser(
        description="Collect Boreen historical answers without opening a browser."
    )
    parser.add_argument(
        "--region",
        choices=["all", *REGIONS],
        default="all",
        help="regional edition to collect (default: all five)",
    )
    parser.add_argument("--start", type=int, default=1, help="first journey number (default: 1)")
    parser.add_argument(
        "--end",
        type=int,
        default=INITIAL_END_JOURNEY,
        help=f"last journey number (default: initial collection range ending at {INITIAL_END_JOURNEY})",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="refresh journeys already collected successfully",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=REQUEST_DELAY_SECONDS,
        help=f"minimum seconds between HTTP requests (default: {REQUEST_DELAY_SECONDS})",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=REQUEST_TIMEOUT_SECONDS,
        help=f"HTTP timeout in seconds (default: {REQUEST_TIMEOUT_SECONDS})",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=MAX_RETRIES,
        help=f"limited retry count per request (default: {MAX_RETRIES})",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the command-line archive collection."""
    parser = build_argument_parser()
    args = parser.parse_args(argv)
    if args.start < 1 or args.end < args.start:
        parser.error("journey range must satisfy 1 <= --start <= --end")
    if args.timeout <= 0 or args.delay < 0 or args.retries < 0:
        parser.error("timeout must be positive; delay and retries cannot be negative")
    region_keys = list(REGIONS) if args.region == "all" else [args.region]
    scrape_archives(
        region_keys,
        args.start,
        args.end,
        force=args.force,
        delay=args.delay,
        timeout=args.timeout,
        retries=args.retries,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
