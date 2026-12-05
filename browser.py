"""Playwright workflow for testing Boreen in an isolated Firefox session."""

import csv
import time
import tempfile
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

from ai_solver import generate_candidates

# Selectors confirmed from the Boreen page inspection.
START_SELECTOR = ".landing-start"
QUESTION_SELECTOR = "#q-prompt"
RULE_SELECTOR = "#q-rule"
ANSWER_SELECTOR = "#answer"
FEEDBACK_SELECTOR = ".feedback-msg"
NEXT_SELECTOR = "button.btn.btn-primary.btn-next"
SCORE_SELECTOR = ".km-chip"

# Public Boreen homepage and local result storage.
BOREEN_URL = "https://boreen.co.uk/"
DATA_DIR = Path("data")
CSV_PATH = DATA_DIR / "boreen_attempts.csv"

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


def wait_for_question(page, previous_question: str = "") -> bool:
    """Wait for a question different from the previous one."""
    # Set a generous wait because the user starts the game manually.
    deadline = time.monotonic() + 300

    # Check the page until a new question appears.
    while time.monotonic() < deadline:
        # Read the question only when it is visible.
        locator = page.locator(QUESTION_SELECTOR)
        if locator.count() and locator.is_visible():
            # Ignore a question that has not changed yet.
            current = locator.inner_text().strip()
            if current and current != previous_question:
                return True

        # Avoid busy-waiting while the page updates.
        page.wait_for_timeout(250)

    # Report that no new question appeared.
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

    # Append the attempt without overwriting earlier results.
    with CSV_PATH.open("a", newline="", encoding="utf-8") as file:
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

        # Allow the page to update.
        page.wait_for_timeout(200)

    # Report that the result screen was not detected.
    return False


def run_journey_test() -> None:
    """Run a hands-off Boreen journey in isolated Firefox."""
    # Start Playwright's synchronous browser controller.
    with sync_playwright() as playwright:
        # Create a temporary Firefox profile for this run.
        with tempfile.TemporaryDirectory(prefix="boreen-private-") as profile_dir:
            # Launch Firefox with private browsing enabled.
            context = playwright.firefox.launch_persistent_context(
                user_data_dir=profile_dir,
                headless=False,
                firefox_user_prefs={"browser.privatebrowsing.autostart": True},
            )

            # Reuse the initial tab or create a new one.
            page = context.pages[0] if context.pages else context.new_page()

            # Open Boreen and wait for manual quiz start.
            page.goto(BOREEN_URL, wait_until="domcontentloaded")
            print(f"Opened: {page.title()}")
            print("Start the journey in Firefox; the script will detect it.")

            # Detect the first question without terminal interaction.
            if not wait_for_question(page):
                print("No question detected within five minutes.")
                context.close()
                return

            # Track the previous question to detect transitions.
            previous_question = ""

            # Process the seven questions in order.
            for question_number in range(1, 8):
                # Wait for the next question after advancing.
                if question_number > 1:
                    if not wait_for_question(page, previous_question):
                        print("Could not detect the next question; stopping.")
                        break

                # Read the current question and its rule.
                details = read_current_question(page)
                question = details["question"]
                rule = details["rule"]
                previous_question = question

                # Start the safety clock for this question.
                question_deadline = time.monotonic() + QUESTION_LIMIT_SECONDS

                # Print progress without requiring terminal input.
                print(f"\\n========== QUESTION {question_number}/7 ==========")
                print(f"Question: {question}")
                print(f"Rule: {rule or '[not detected]'}")
                print("Generating three rarity-focused candidates...")

                # Request three ranked AI candidates.
                candidates = generate_candidates(question, rule, count=3)

                # Print the candidate list for later review.
                for index, candidate in enumerate(candidates, start=1):
                    print(
                        f"{index}. {candidate['answer']} "
                        f"[{candidate['popularity']}; "
                        f"confidence: {candidate['validity_confidence']}]"
                    )

                # Track the most recent submitted candidate.
                last_candidate = ""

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
                        old_feedback = feedback_locator.inner_text().strip()

                    # Fill and submit the candidate answer.
                    page.locator(ANSWER_SELECTOR).fill(answer)
                    page.locator(ANSWER_SELECTOR).press("Enter")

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
                            feedback_text = feedback.inner_text().strip()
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
                        message = page.locator(FEEDBACK_SELECTOR).inner_text().strip()
                        print(f"Rejected {index}/3: {answer} — {message}")
                        save_attempt(
                            question_number, question, rule, answer, "rejected"
                        )
                        continue

                    # Stop candidate submission when the page advances.
                    if outcome == "checkpoint":
                        print(f"Page transitioned after: {answer}")
                        break

                    # Avoid duplicate submissions when the response is unclear.
                    print(f"No clear response after submitting: {answer}")
                    break

                # Wait for the score screen, including timer expiry.
                remaining = max(0, question_deadline - time.monotonic())
                result_found = wait_for_result_screen(page, remaining + 8)

                # Stop safely if the score screen never appears.
                if not result_found:
                    print("Score screen was not detected; stopping automation.")
                    break

                # Record the final submitted candidate as unconfirmed.
                score_text = visible_score(page)
                save_attempt(
                    question_number,
                    question,
                    rule,
                    last_candidate,
                    "result_unconfirmed",
                    score_text,
                )

                # Print score details without interrupting the browser.
                button = page.locator(NEXT_SELECTOR)
                button_text = button.inner_text().strip()
                print(f"Score: {score_text or '[not detected]'}")
                print(f"Automatically advancing in {SCORE_SCREEN_PAUSE_SECONDS} seconds: {button_text}")

                # Leave the score visible before advancing.
                page.wait_for_timeout(SCORE_SCREEN_PAUSE_SECONDS * 1000)

                # Click Next question or the final-result button.
                button.click()

                # Show the final journey result after question seven.
                if question_number == 7:
                    # Wait for the final result page to render.
                    page.wait_for_timeout(1500)
                    print("\\n========== FINAL JOURNEY RESULT ==========")
                    print(page.locator("body").inner_text())

                    # Leave the final result visible briefly.
                    page.wait_for_timeout(15000)
                    break

            # Close the isolated browser session.
            context.close()
