"""Playwright workflow for testing Boreen in an isolated Firefox session."""

import csv
import os
import time
import re
import uuid
from datetime import datetime
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

from production_solver import solve_question
import database as db

# Selectors confirmed from the Boreen page inspection.
START_SELECTOR = ".landing-start"
QUESTION_SELECTOR = "#q-prompt"
RULE_SELECTOR = "#q-rule"
ANSWER_SELECTOR = "#answer"
FEEDBACK_SELECTOR = ".feedback-msg"
NEXT_SELECTOR = "button.btn.btn-primary.btn-next"
SCORE_SELECTOR = ".km-chip"
HUD_COUNTER_SELECTOR = ".hud-q"
FINAL_TOTAL_SELECTOR = ".total > b:nth-child(1)"
ISSUE_SELECTOR = ".issue"
COPY_RESULT_SELECTOR = "button.btn:nth-child(1)"

# Public Boreen homepage and local result storage.
BOREEN_URL = "https://boreen.co.uk/"
DATA_DIR = Path("data")
CSV_PATH = DATA_DIR / "boreen_attempts.csv"
JOURNEYS_PATH = DATA_DIR / "boreen_journeys.csv"
FIREFOX_PROFILE = DATA_DIR / "firefox-profile"

# Keep a safety margin inside Boreen's 25-second question timer.
QUESTION_LIMIT_SECONDS = 24
RESPONSE_WAIT_SECONDS = 2
SCORE_SCREEN_PAUSE_SECONDS = 5


def read_current_question(page) -> dict[str, str]:
    """Read the visible question and its explanatory rule."""
    # Read the main question heading.
    question = page.locator(QUESTION_SELECTOR).inner_text().strip()

    # Read the explanatory rule when it is present.
    rule_locator = page.locator(RULE_SELECTOR)
    rule = rule_locator.inner_text().strip() if rule_locator.count() else ""

    # Capture visible game text for later category inspection.
    game_locator = page.locator(".play")
    game_text = game_locator.inner_text().strip() if game_locator.count() else ""

    # Return the extracted page information.
    return {"question": question, "rule": rule, "game_text": game_text}



def current_question_number(page) -> int | None:
    """Read the current question number from Boreen's HUD."""
    # Read the visible question counter.
    counter_text = safe_inner_text(page.locator(HUD_COUNTER_SELECTOR), 500)

    # Extract the number from Question 2 of 7.
    match = re.search(r"Question\s+(\d+)\s+of\s+7", counter_text, re.I)

    # Return None when no counter is available.
    return int(match.group(1)) if match else None

def wait_for_question(
    page,
    previous_question: str = "",
    timeout_seconds: int = 30,
) -> bool:
    """Wait for a question and report useful page diagnostics."""
    # Set a bounded wait instead of silently waiting five minutes.
    deadline = time.monotonic() + timeout_seconds
    next_report = time.monotonic() + 5

    # Check the page until a new question appears.
    while time.monotonic() < deadline:
        # Read the question only when it is visible.
        locator = page.locator(QUESTION_SELECTOR)
        if locator.count() and locator.is_visible():
            # Ignore a question that has not changed yet.
            current = safe_inner_text(locator, 500)
            if current and current != previous_question:
                print("Active question detected.", flush=True)
                return True

        # Print the current page state every five seconds.
        if time.monotonic() >= next_report:
            # Read visible page text without dumping the entire page.
            body_text = safe_inner_text(page.locator("body"), 500)
            body_excerpt = " ".join(body_text.split())[:350]
            # Read visible button labels to identify the current screen.
            buttons = page.locator("button:visible")
            button_labels = []
            for index in range(min(buttons.count(), 8)):
                label = safe_inner_text(buttons.nth(index), 200)
                if label:
                    button_labels.append(label)
            # Report URL, title, page text and available buttons.
            print(f"Still waiting for question. URL: {page.url}", flush=True)
            print(f"Page title: {page.title()}", flush=True)
            print(f"Page text: {body_excerpt or '[empty]'}", flush=True)
            print(f"Visible buttons: {button_labels or '[none]'}", flush=True)
            # Schedule the next diagnostic report.
            next_report = time.monotonic() + 5

        # Avoid busy-waiting while the page updates.
        page.wait_for_timeout(250)

    # Report that no new question appeared before the timeout.
    print(f"No question appeared within {timeout_seconds} seconds.", flush=True)
    return False


def save_attempt(
    question_number: int,
    question: str,
    rule: str,
    candidate: str,
    status: str,
    score: str = "",
) -> None:
    """Append one candidate outcome to the local CSV file."""
    # Create the data directory when it does not exist.
    DATA_DIR.mkdir(exist_ok=True)

    # Check whether the CSV needs its header.
    needs_header = not CSV_PATH.exists()

    # Define the columns recorded for each attempt.
    fields = [
        "timestamp",
        "question_number",
        "question",
        "rule",
        "candidate",
        "status",
        "score",
    ]

    # Append the attempt without interrupting the SQLite database workflow.
    try:
        # Open the CSV in append mode.
        with CSV_PATH.open("a", newline="", encoding="utf-8") as file:
            # Create a CSV writer using the defined columns.
            writer = csv.DictWriter(file, fieldnames=fields)

            # Write the header only for a new file.
            if needs_header:
                writer.writeheader()

            # Store the candidate outcome.
            writer.writerow(
                {
                    "timestamp": datetime.now().isoformat(timespec="seconds"),
                    "question_number": question_number,
                    "question": question,
                    "rule": rule,
                    "candidate": candidate,
                    "status": status,
                    "score": score,
                }
            )
    except PermissionError:
        # Keep the run alive when Excel or another app locks the CSV.
        print("WARNING: CSV is locked or read-only; result remains saved in SQLite.", flush=True)
    except OSError as exc:
        print(f"WARNING: CSV attempt log unavailable ({type(exc).__name__}).", flush=True)


def _log_candidate_attempt(metadata: dict, attempt_number: int, position: int | None,
                           source: str, answer: str, outcome: str, feedback: str,
                           elapsed: float) -> None:
    """Record an attempt without allowing diagnostics to interrupt gameplay."""
    try:
        db.save_candidate_attempt(metadata["run_id"], attempt_number, position,
                                  source, answer, outcome, feedback, elapsed)
    except Exception as exc:
        print(f"Candidate attempt logging unavailable ({type(exc).__name__}); continuing.")
def safe_inner_text(locator, timeout_ms: int = 250) -> str:
    """Read locator text without stalling when page elements disappear."""
    # Read text with a short timeout to handle changing page elements.
    try:
        return locator.inner_text(timeout=timeout_ms).strip()
    except PlaywrightTimeoutError:
        # Treat a disappearing or detached element as temporarily unavailable.
        return ""


def visible_score(page) -> str:
    """Return the visible score text when available."""
    # Locate the score chip.
    locator = page.locator(SCORE_SELECTOR)

    # Return its text only when visible.
    if locator.count() and locator.is_visible():
        return locator.inner_text().strip()

    # Use an empty value when no score is displayed.
    return ""


def wait_for_result_screen(page, seconds: float) -> bool:
    """Wait for Boreen's score or result button."""
    # Calculate the maximum waiting time.
    deadline = time.monotonic() + seconds

    # Check for the result button until the deadline.
    while time.monotonic() < deadline:
        # Detect the visible score-screen button.
        button = page.locator(NEXT_SELECTOR)
        if button.count() and button.is_visible():
            return True

        # Detect the final results screen.
        final_total = page.locator(FINAL_TOTAL_SELECTOR)
        if final_total.count() and final_total.is_visible():
            return True

        # Allow the page to update.
        page.wait_for_timeout(200)

    # Report that the result screen was not detected.
    return False



def score_value(score_text: str) -> int:
    """Extract the numeric miles value from Boreen's score chip."""
    # Find the first signed or unsigned integer in the score text.
    match = re.search(r"-?\d+", score_text)

    # Return zero when no score number is visible.
    return int(match.group()) if match else 0


def save_journey_summary(
    run_id: str,
    question_scores: list[int | None],
    question_times: list[float | None],
    final_total: int | None = None,
) -> None:
    """Save one completed journey for future historical comparisons."""
    # Create the local data directory when needed.
    DATA_DIR.mkdir(exist_ok=True)

    # Define one row per completed journey.
    fields = [
        "run_id", "date",
        "q1_score", "q2_score", "q3_score", "q4_score",
        "q5_score", "q6_score", "q7_score",
        "total_score", "average_score",
        "q1_seconds", "q2_seconds", "q3_seconds", "q4_seconds",
        "q5_seconds", "q6_seconds", "q7_seconds",
    ]

    # Calculate journey totals and averages.
    known_scores = [score for score in question_scores if score is not None]
    total = final_total if final_total is not None else sum(known_scores)
    average = total / 7 if len(known_scores) == 7 else None

    # Append the completed journey to the history file.
    with JOURNEYS_PATH.open("a", newline="", encoding="utf-8") as file:
        # Create a CSV writer using the journey columns.
        writer = csv.DictWriter(file, fieldnames=fields)

        # Add column headings when creating the file.
        if file.tell() == 0:
            writer.writeheader()

        # Assemble the journey summary row.
        row = {
            "run_id": run_id,
            "date": datetime.now().isoformat(timespec="seconds"),
            "total_score": total,
            "average_score": round(average, 2) if average is not None else "",
        }

        # Store individual question scores and elapsed times.
        for index in range(7):
            row[f"q{index + 1}_score"] = (
                question_scores[index]
                if index < len(question_scores) and question_scores[index] is not None
                else ""
            )
            row[f"q{index + 1}_seconds"] = (
                round(question_times[index], 2)
                if index < len(question_times) and question_times[index] is not None
                else ""
            )

        # Write the completed journey.
        writer.writerow(row)


def print_journey_statistics(
    region: str,
    question_scores: list[int | None],
    question_times: list[float | None],
    current_run_id: str,
    final_total: int | None = None,
) -> None:
    """Print question scores, totals and historical comparison."""
    # Calculate known scores and use the final total when available.
    known_scores = [score for score in question_scores if score is not None]
    total = final_total if final_total is not None else sum(known_scores)
    average = total / 7 if len(known_scores) == 7 else None

    # Display each question's score and solving time.
    print("\n========== JOURNEY STATISTICS ==========")
    for index in range(7):
        score = question_scores[index] if index < len(question_scores) else None
        elapsed = question_times[index] if index < len(question_times) else None
        score_text = f"{score} miles" if score is not None else "not recorded"
        time_text = f"{elapsed:.2f} seconds" if elapsed is not None else "not recorded"
        print(f"Q{index + 1}: {score_text} | {time_text}")

    # Display the current journey summary.
    print(f"Total: {total} miles")
    print(f"Average question score: {average:.2f} miles per question" if average is not None else "Average question score: unavailable because earlier scores are missing.")

    # Query the database for all completed journeys in this edition.
    historical_average, historical_questions, historical_journeys = (
        db.historical_question_average(region)
    )

    # Query the ten most recent completed journeys for this edition.
    recent_average, recent_questions, recent_journeys = (
        db.historical_question_average(region, journey_limit=10)
    )

    # Display the historical average across every completed question.
    if historical_average is not None:
        print(
            f"Historical average (all): {historical_average:.2f} miles per question "
            f"across {historical_journeys} journeys ({historical_questions} questions)"
        )
    else:
        print("Historical average (all): not available yet.")

    # Display the rolling average across the latest ten completed journeys.
    if recent_average is not None:
        print(
            f"Historical average (last 10): {recent_average:.2f} miles per question "
            f"across {recent_journeys} journeys ({recent_questions} questions)"
        )
    else:
        print("Historical average (last 10): not available yet.")

    print("Solver performance (all recorded questions):")
    for stats in db.solver_performance_summary(region):
        score_text = f"{stats['average_question_score']:.1f}" if stats["average_question_score"] is not None else "n/a"
        ai_text = f"{stats['average_ai_seconds']:.2f}s" if stats["average_ai_seconds"] is not None else "n/a"
        retrieval_text = f"{stats['average_retrieval_seconds']:.3f}s" if stats["average_retrieval_seconds"] is not None else "n/a"
        print(f"  {stats['mode']}: {stats['questions']} Qs, {score_text} average, "
              f"100={stats['perfect_rate']:.1%}, 75+={stats['75_plus_rate']:.1%}, "
              f"unsuccessful={stats['unsuccessful_rate']:.1%}, code errors={stats['code_error_rate']:.1%}, "
              f"AI={ai_text}, retrieval={retrieval_text}, estimated cost=${stats['estimated_cost_usd']:.4f}")
    for stats in db.solver_journey_summary(region):
        avg_total = f"{stats['average_journey_score']:.1f}" if stats["average_journey_score"] is not None else "n/a"
        rates = stats["rates"]
        print(f"  {stats['mode']} completed journeys: {stats['journeys']}, average={avg_total}, "
              f"625/650/675/700+={rates[625]:.1%}/{rates[650]:.1%}/{rates[675]:.1%}/{rates[700]:.1%}")

    # Compare today's question average with the all-time question average.
    if average is not None and historical_average is not None:
        print(
            f"Today vs all-time: {average - historical_average:+.2f} "
            "miles per question"
        )


def sync_historical_archive(region: str, current_journey_number: str | int | None) -> None:
    """Best-effort archive maintenance after personal results are saved."""
    sync_setting = os.getenv("BOREEN_ARCHIVE_SYNC", "1").strip().casefold()
    if sync_setting in {"0", "false", "no", "off"}:
        print(f"Historical archive — {region}: automatic sync disabled.")
        return
    if current_journey_number is None:
        print(f"Historical archive — {region}: current journey number unavailable; sync skipped.")
        return
    try:
        from archive_scraper import sync_region_archives

        sync_region_archives(region, int(current_journey_number))
    except Exception as exc:
        # Archive network/storage failures must not turn a saved game result
        # into a failed gameplay run.
        print(f"Historical archive — {region}: update failed ({exc}). Will retry next run.")

    if os.getenv("BOREEN_DEFER_ARCHIVE_ANALYSIS", "0").strip() != "1":
        update_historical_analysis()


def update_historical_analysis() -> None:
    """Best-effort rebuild of derived archive tables after a regional sync."""
    try:
        from archive_analysis import run_analysis, summary_report

        result = run_analysis(print_summary=False)
        if result["rebuilt"]:
            summary_report()
    except Exception as exc:
        # Derived analysis is optional and cannot invalidate gameplay or archive data.
        print(f"Historical analysis update failed ({exc}). Will retry next run.")

def run_journey(
    boreen_url: str = BOREEN_URL,
    region: str = "England",
    private_session: bool = False,
    profile_name: str = "england",
    headless: bool = True,
    auto_start: bool = True,
) -> None:
    """Run a Boreen journey using a persistent or temporary Firefox session."""
    journey_completed = False
    completed_issue_number: str | None = None
    # Start Playwright's synchronous browser controller.
    with sync_playwright() as playwright:
        # Create the profile folder without deleting saved login data.
        DATA_DIR.mkdir(exist_ok=True)

        # Launch either a temporary private context or persistent profile.
        browser = None
        if private_session:
            # Launch a clean Firefox browser for this test.
            browser = playwright.firefox.launch(headless=headless)
            context = browser.new_context()
        else:
            # Preserve the existing England profile path for its login.
            profile_path = (
                FIREFOX_PROFILE
                if profile_name == "england"
                else DATA_DIR / "firefox-profiles" / profile_name
            )
            context = playwright.firefox.launch_persistent_context(
                user_data_dir=str(profile_path),
                headless=headless,
            )

        # Reuse the initial tab or create a new one.
        page = context.pages[0] if context.pages else context.new_page()

        # Open the selected regional Boreen in the configured browser mode.
        page.goto(boreen_url, wait_until="domcontentloaded")
        print(f"Opened: {page.title()}")
        print(f"Region: {region}")
        print(f"Browser mode: {'headless' if headless else 'visible'}")
        if private_session:
            print("This is a temporary private session; it will not retain login data.")
        else:
            print(f"This Firefox profile keeps its {region} login between runs.")

        # Create or locate today's record for this regional edition.
        journey_exists = db.ensure_journey(region)

        # Check whether this edition is already on its final results page.
        issue_text = safe_inner_text(page.locator(ISSUE_SELECTOR), 500)
        issue_match = re.search(r"#?(\d+)", issue_text)
        issue_number = issue_match.group(1) if issue_match else None
        copy_button = page.locator(COPY_RESULT_SELECTOR)
        copy_button_text = safe_inner_text(copy_button, 500) if copy_button.count() else ""
        final_total = page.locator(FINAL_TOTAL_SELECTOR)
        already_on_results = (
            copy_button.count()
            and copy_button.is_visible()
            and re.fullmatch(r"Copy result", copy_button_text, re.I) is not None
            and final_total.count()
            and final_total.is_visible()
        )

        # Store the quiz number whenever the page exposes it.
        if issue_number:
            db.save_issue_number(region, issue_number)
            print(f"Boreen quiz: #{issue_number}")

        # Record and skip an edition already showing its final result.
        if already_on_results:
            final_total_text = safe_inner_text(final_total, 1000)
            final_total_value = score_value(final_total_text)
            db.save_final_result(region, final_total_value, None)
            print(f"Journey already completed: {final_total_value} miles (quiz #{issue_number or 'unknown'}).")
            context.close()
            if browser is not None:
                browser.close()
            sync_historical_archive(region, issue_number)
            return

        # Start or continue the journey automatically.
        if auto_start:
            start_button = page.locator(START_SELECTOR)
            try:
                start_button.wait_for(state="visible", timeout=15000)
                start_button.click(timeout=3000)
                print("Journey started automatically.")
            except PlaywrightTimeoutError:
                print("Start button not found; checking whether a journey is already active.")

        # Re-read the quiz number after dynamic page content has loaded.
        issue_text = safe_inner_text(page.locator(ISSUE_SELECTOR), 1000)
        issue_match = re.search(r"#?(\d+)", issue_text)
        issue_number = issue_match.group(1) if issue_match else issue_number
        if issue_number:
            db.save_issue_number(region, issue_number)

        # Catch a final page that appeared during the start-button wait.
        completed_total = page.locator(FINAL_TOTAL_SELECTOR)
        completed_copy = page.locator(COPY_RESULT_SELECTOR)
        completed_copy_text = safe_inner_text(completed_copy, 500) if completed_copy.count() else ""
        if (
            completed_total.count()
            and completed_total.is_visible()
            and completed_copy.count()
            and completed_copy.is_visible()
            and re.fullmatch(r"Copy result", completed_copy_text, re.I)
        ):
            completed_value = score_value(safe_inner_text(completed_total, 1000))
            db.save_final_result(region, completed_value, None)
            print(f"Journey already completed: {completed_value} miles (quiz #{issue_number or 'unknown'}).")
            context.close()
            if browser is not None:
                browser.close()
            sync_historical_archive(region, issue_number)
            return

        # Detect an active question or an interrupted score screen.
        if not wait_for_question(page, timeout_seconds=8):
            # Check whether Boreen is showing a score screen with Next.
            checkpoint_button = page.locator(NEXT_SELECTOR)
            checkpoint_number = current_question_number(page)
            if (
                checkpoint_button.count()
                and checkpoint_button.is_visible()
                and checkpoint_number is not None
            ):
                # Read the completed question details where still available.
                checkpoint_question = safe_inner_text(
                    page.locator(QUESTION_SELECTOR), 500
                )
                checkpoint_rule = safe_inner_text(page.locator(RULE_SELECTOR), 300)
                checkpoint_score_text = visible_score(page)
                checkpoint_score = (
                    score_value(checkpoint_score_text)
                    if checkpoint_score_text
                    else 0
                )

                # Store this interrupted question as a code error.
                db.save_question(
                    region=region,
                    question_number=checkpoint_number,
                    question=checkpoint_question,
                    rule=checkpoint_rule,
                    answer="code_error",
                    score=checkpoint_score,
                    elapsed_seconds=None,
                    status="code_error",
                )
                print(
                    f"Found score screen for Q{checkpoint_number}: "
                    f"{checkpoint_score} miles; saved as code_error.",
                    flush=True,
                )

                # Advance from the existing score screen.
                try:
                    checkpoint_button.click(timeout=5000)
                except PlaywrightTimeoutError:
                    print("Could not click the existing Next question button.")
                else:
                    # Wait for the next question to become visible.
                    if not wait_for_question(page, checkpoint_question, 30):
                        print("Next question did not appear; skipping this region.")
                        context.close()
                        if browser is not None:
                            browser.close()
                        return
            else:
                # Report the page state when neither question nor checkpoint exists.
                print("No active question or score checkpoint detected; skipping this region.")
                context.close()
                if browser is not None:
                    browser.close()
                return

        # Read the current position from Boreen's question counter.
        start_question = current_question_number(page) or 1
        print(f"Resuming from question {start_question} of 7.")

        # Reconcile absent earlier questions after an interrupted run.
        if journey_exists:
            missing_questions = db.mark_missing_questions(region, start_question)
            for missing_number in missing_questions:
                print(f"Q{missing_number}: recorded as 0 miles (code_error).")
        elif start_question != 1:
            print("Warning: first database entry is not question 1.")

        # Create an identifier for this journey.
        run_id = str(uuid.uuid4())

        # Initialise earlier scores as unknown when resuming.
        question_scores = [None] * (start_question - 1)
        question_times = [None] * (start_question - 1)

        # Track the previous question to detect transitions.
        previous_question = ""

        # Process only the remaining questions.
        question_number = start_question
        while question_number <= 7:
            # Wait for the next question after advancing.
            if question_number > start_question:
                if not wait_for_question(page, previous_question):
                    print("Could not detect the next question; stopping safely.")
                    break

                # Trust the HUD if Boreen advanced unexpectedly.
                detected_number = current_question_number(page)
                if detected_number is not None and detected_number != question_number:
                    print(f"HUD shows question {detected_number}; adjusting position.")
                    question_number = detected_number

            # Read the current question and start its timer.
            details = read_current_question(page)
            question = details["question"]
            rule = details["rule"]
            previous_question = question
            question_started = time.monotonic()
            question_deadline = question_started + QUESTION_LIMIT_SECONDS

            # Print progress without requiring terminal input.
            print(f"\\n========== QUESTION {question_number}/7 ==========")
            print(f"Question: {question}")
            print(f"Rule: {rule or '[not detected]'}")
            print("Generating three ranked candidates...")
            category_match = re.search(r"(?:Category|Topic)\s*:\s*([^\n]+)", details["game_text"], re.I)
            try:
                active_journey = int(issue_number) if issue_number else None
            except (TypeError, ValueError):
                active_journey = None
            solver_result = solve_question(
                question, rule, region, remaining_seconds=max(0, question_deadline-time.monotonic()),
                category=category_match.group(1).strip() if category_match else None,
                active_journey=active_journey, cutoff_date=datetime.now().date().isoformat(),
            )
            candidates = solver_result.get("candidates", [])
            try:
                db.save_solver_run(solver_result, region, question_number)
            except Exception as exc:
                print(f"Solver metadata logging unavailable ({type(exc).__name__}); continuing.")
            if solver_result.get("error"):
                print(f"Solver fallback: {solver_result.get('fallback_behavior')} ({solver_result['error']})")

            # Print the candidate list for later review.
            for index, candidate in enumerate(candidates, start=1):
                print(
                    f"{index}. {candidate['answer']} "
                    f"[{candidate['popularity']}; "
                    f"confidence: {candidate['validity_confidence']}]"
                )

            # Track the last candidate and detected result.
            last_candidate = ""
            result_found = False
            submission_attempt_number = 0

            # Try candidates until accepted or time expires.
            for index, candidate in enumerate(candidates, start=1):
                # Stop submitting when the safety deadline is reached.
                if time.monotonic() >= question_deadline:
                    print("Question timer safety limit reached.")
                    break

                # Read the candidate answer.
                answer = candidate["answer"].strip()
                last_candidate = answer

                # Capture previous feedback to detect new rejection.
                old_feedback = ""
                feedback_locator = page.locator(FEEDBACK_SELECTOR)
                if feedback_locator.count() and feedback_locator.is_visible():
                    old_feedback = safe_inner_text(feedback_locator)

                # Fill and submit the candidate answer.
                page.locator(ANSWER_SELECTOR).fill(answer)
                page.locator(ANSWER_SELECTOR).press("Enter")
                submission_attempt_number += 1
                attempt_started = time.monotonic()

                # Allow time for Boreen to process the answer.
                response_deadline = min(
                    question_deadline,
                    time.monotonic() + RESPONSE_WAIT_SECONDS,
                )

                # Watch for rejection or score-screen transition.
                outcome = "pending"
                while time.monotonic() < response_deadline:
                    # Check for a new rejection message.
                    feedback = page.locator(FEEDBACK_SELECTOR)
                    if feedback.count() and feedback.is_visible():
                        feedback_text = safe_inner_text(feedback)
                        if feedback_text and feedback_text != old_feedback:
                            outcome = "rejected"
                            break

                    # Detect the score screen.
                    next_button = page.locator(NEXT_SELECTOR)
                    if next_button.count() and next_button.is_visible():
                        outcome = "checkpoint"
                        break

                    # Detect a hidden or removed question prompt.
                    prompt = page.locator(QUESTION_SELECTOR)
                    if not prompt.count() or not prompt.is_visible():
                        outcome = "checkpoint"
                        break

                    # Briefly wait before checking again.
                    page.wait_for_timeout(100)

                # Record rejected candidates for later analysis.
                if outcome == "rejected":
                    message = safe_inner_text(page.locator(FEEDBACK_SELECTOR))
                    print(f"Rejected {index}/3: {answer} — {message}")
                    _log_candidate_attempt(solver_result, submission_attempt_number, index, "model", answer, "rejected", message, time.monotonic()-attempt_started)
                    save_attempt(
                        question_number, question, rule, answer, "rejected"
                    )

                    # Check whether Boreen offers a suggested alternative.
                    suggestion = page.locator(".suggest-btn")
                    if suggestion.count() and suggestion.is_visible():
                        # Remember current feedback before selecting the suggestion.
                        suggestion_feedback = safe_inner_text(
                            page.locator(FEEDBACK_SELECTOR)
                        )

                        # Click Boreen's suggested alternative immediately.
                        suggestion.click(timeout=500)

                        # Give the suggested answer the same response window.
                        suggestion_deadline = min(
                            question_deadline,
                            time.monotonic() + RESPONSE_WAIT_SECONDS,
                        )
                        suggestion_outcome = "pending"

                        # Watch for acceptance, rejection or page transition.
                        while time.monotonic() < suggestion_deadline:
                            # Check whether Boreen rejected its own suggestion.
                            current_feedback = safe_inner_text(
                                page.locator(FEEDBACK_SELECTOR)
                            )
                            if (
                                current_feedback
                                and current_feedback != suggestion_feedback
                            ):
                                suggestion_outcome = "rejected"
                                break

                            # Detect the score-screen transition.
                            next_button = page.locator(NEXT_SELECTOR)
                            if next_button.count() and next_button.is_visible():
                                suggestion_outcome = "checkpoint"
                                break

                            # Detect removal of the question prompt.
                            prompt = page.locator(QUESTION_SELECTOR)
                            if not prompt.count() or not prompt.is_visible():
                                suggestion_outcome = "checkpoint"
                                break

                            # Briefly wait before checking again.
                            page.wait_for_timeout(100)

                        # Stop trying candidates when Boreen accepts its suggestion.
                        if suggestion_outcome == "checkpoint":
                            print("Boreen's suggested answer was accepted.")
                            last_candidate = f"Boreen suggestion for: {answer}"
                            result_found = True
                            _log_candidate_attempt(solver_result, submission_attempt_number, None, "boreen_suggestion", last_candidate, "accepted", "", time.monotonic()-attempt_started)
                            break

                        # Record a suggestion that Boreen also rejected.
                        if suggestion_outcome == "rejected":
                            print("Boreen's suggested answer was also rejected.")
                            save_attempt(
                                question_number,
                                question,
                                rule,
                                f"Boreen suggestion for: {answer}",
                                "suggestion_rejected",
                            )
                            _log_candidate_attempt(solver_result, submission_attempt_number, None, "boreen_suggestion", f"Boreen suggestion for: {answer}", "rejected", "", time.monotonic()-attempt_started)

                    # Try the next AI candidate if no suggestion was accepted.
                    continue

                # Stop candidate submission when the page advances.
                if outcome == "checkpoint":
                    print(f"Page transitioned after: {answer}")
                    _log_candidate_attempt(solver_result, submission_attempt_number, index, "model", answer, "accepted", "", time.monotonic()-attempt_started)
                    result_found = True
                    break

                # Avoid duplicate submissions when the response is unclear.
                print(f"No clear response after submitting: {answer}")
                _log_candidate_attempt(solver_result, submission_attempt_number, index, "model", answer, "unclear", "", time.monotonic()-attempt_started)
                break

            # Wait for the score screen, including timer expiry.
            if not result_found:
                remaining = max(0, question_deadline - time.monotonic())
                result_found = wait_for_result_screen(page, remaining + 8)

            # Stop safely if the score screen never appears.
            if not result_found:
                # Capture page state to diagnose missed score transitions.
                body_text = safe_inner_text(page.locator("body"), 1000)
                body_excerpt = " ".join(body_text.split())[:500]
                buttons = page.locator("button:visible")
                button_labels = [
                    safe_inner_text(buttons.nth(index), 200)
                    for index in range(min(buttons.count(), 8))
                ]
                print("Score screen was not detected; stopping automation.")
                print(f"Page text at timeout: {body_excerpt or '[empty]'}")
                print(f"Visible buttons at timeout: {button_labels}")
                break

            # Stop the solving timer when the result screen first appears.
            elapsed = time.monotonic() - question_started
            question_times.append(elapsed)

            # Record the answer timing for later analysis.
            print(f"Time to result: {elapsed:.2f} seconds")

            # Leave the score screen visible for its full update period.
            print(f"Waiting {SCORE_SCREEN_PAUSE_SECONDS} seconds for score update...")
            page.wait_for_timeout(SCORE_SCREEN_PAUSE_SECONDS * 1000)

            # Read the final score after its animation settles.
            score_text = visible_score(page)
            score_miles = score_value(score_text) if score_text else None
            question_scores.append(score_miles)

            # Treat the score as confirmed once Boreen shows its result screen.
            result_status = "confirmed" if score_text else "score_missing"

            # Store this question immediately in the daily database.
            db.save_question(
                region=region,
                question_number=question_number,
                question=question,
                rule=rule,
                answer=last_candidate,
                score=score_miles,
                elapsed_seconds=elapsed,
                status=result_status,
                solver_run_id=solver_result.get("run_id"),
            )
            try:
                db.finish_solver_run(solver_result["run_id"], last_candidate, score_miles, elapsed)
            except Exception as exc:
                print(f"Solver outcome logging unavailable ({type(exc).__name__}); continuing.")

            # Keep the legacy attempt log for candidate-level analysis.
            save_attempt(
                question_number,
                question,
                rule,
                last_candidate,
                result_status,
                score_text,
            )

            # Print the settled score before advancing.
            print(f"Q{question_number} score: {score_text or '[not detected]'}")

            # Handle the final question separately from normal advances.
            if question_number == 7:
                # Search visible buttons for the final journey action.
                buttons = page.locator("button:visible")
                final_button = None
                final_button_text = ""
                for button_index in range(buttons.count()):
                    # Read each button without waiting for missing elements.
                    candidate_button = buttons.nth(button_index)
                    candidate_text = safe_inner_text(candidate_button, 300)
                    if re.search(r"result|finish|journey|continue", candidate_text, re.I):
                        final_button = candidate_button
                        final_button_text = candidate_text
                        break

                # Open the final result when a suitable button exists.
                if final_button is not None:
                    print(f"Opening final journey result: {final_button_text}")
                    final_button.click(timeout=1000)
                    page.wait_for_timeout(1500)
                    print("\n========== FINAL JOURNEY RESULT ==========")
                    print(safe_inner_text(page.locator("body"), 1000))

                    # Read the final answer breakdown and popularity counts.
                    answer_blocks = page.locator(".answers .qa")
                    for answer_index in range(min(answer_blocks.count(), 7)):
                        # Read the number of other players choosing our answer.
                        block = answer_blocks.nth(answer_index)
                        others_text = safe_inner_text(block.locator(".qa-others"))
                        others_match = re.search(r"([\d,]+)\s+other players", others_text, re.I)

                        # Read the total number of accepted answers shown by Boreen.
                        toggle_text = safe_inner_text(block.locator(".qa-toggle"))
                        total_match = re.search(r"See all ([\d,]+) answers", toggle_text, re.I)

                        # Store popularity against the corresponding question.
                        db.save_answer_popularity(
                            region,
                            datetime.now().date().isoformat(),
                            answer_index + 1,
                            int(others_match.group(1).replace(",", "")) if others_match else None,
                            int(total_match.group(1).replace(",", "")) if total_match else None,
                        )
                else:
                    print("Final-result button not found; saving the seven-question scores.")

                # Read the cumulative final score from the final results screen.
                final_total_locator = page.locator(FINAL_TOTAL_SELECTOR)
                final_total_text = ""
                try:
                    final_total_locator.wait_for(state="visible", timeout=5000)
                    final_total_text = safe_inner_text(final_total_locator, 1000)
                except PlaywrightTimeoutError:
                    print("Final cumulative score was not detected.")

                # Derive question seven from the cumulative journey total.
                final_total = score_value(final_total_text) if final_total_text else None
                if final_total is not None:
                    # Derive Q7 only when all six earlier scores are known.
                    if question_scores[6] is None:
                        if all(score is not None for score in question_scores[:6]):
                            question_scores[6] = max(
                                0, final_total - sum(question_scores[:6])
                            )
                            db.save_question(
                                region=region,
                                question_number=7,
                                question=question,
                                rule=rule,
                                answer=last_candidate,
                                score=question_scores[6],
                                elapsed_seconds=elapsed,
                                status="inferred",
                                solver_run_id=solver_result.get("run_id"),
                            )
                            print(f"Q7 score: {question_scores[6]} miles")
                        else:
                            print("Q7 individual score unavailable after resuming mid-journey.")
                    print(f"Final journey total: {final_total} miles")

                # Compare the database's seven scores with Boreen's total.
                stored_scores = db.question_scores(region)
                all_scores_present = all(number in stored_scores for number in range(1, 8))
                stored_total = sum(stored_scores.values()) if all_scores_present else None
                scores_match = (
                    stored_total == final_total
                    if stored_total is not None and final_total is not None
                    else None
                )

                # Store the final total and score consistency result.
                db.save_final_result(region, final_total, scores_match)
                journey_completed = True
                completed_issue_number = issue_number

                # Report any discrepancy between local and Boreen totals.
                if scores_match is False:
                    print(
                        f"WARNING: database total {stored_total} does not match "
                        f"Boreen total {final_total}."
                    )
                elif scores_match is True:
                    print("Database question scores match Boreen's final total.")

                # Save the legacy journey summary for backwards compatibility.
                save_journey_summary(
                    run_id, question_scores, question_times, final_total=final_total
                )
                print_journey_statistics(
                    region,
                    question_scores,
                    question_times,
                    run_id,
                    final_total=final_total,
                )

                # Leave the final result visible briefly.
                page.wait_for_timeout(15000)
                break

            # Find the normal next-question button without long waits.
            button = page.locator(NEXT_SELECTOR)
            button_text = safe_inner_text(button, 500)
            if not button_text:
                print("Next-question button not found; stopping safely.")
                break

            # Click the next-question button.
            print(f"Automatically advancing: {button_text}")
            try:
                # Allow slower page transitions before timing out.
                button.click(timeout=5000)
            except PlaywrightTimeoutError:
                # Check whether the click advanced despite its timeout.
                print("Next-question click timed out; checking page state.")
                if not wait_for_question(page, previous_question):
                    print("The page did not advance; stopping safely.")
                    break

            # Move the loop to the next expected question.
            question_number += 1

        # Close the browser context after the journey.
        context.close()

        # Close the temporary browser when using private mode.
        if browser is not None:
            browser.close()

    # Archive requests run only after the timed journey and browser are closed.
    if journey_completed:
        sync_historical_archive(region, completed_issue_number)
