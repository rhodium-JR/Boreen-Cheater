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
    """Run a manually started Boreen journey in isolated Firefox."""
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

            # Open Boreen without starting a journey.
            page.goto(BOREEN_URL, wait_until="domcontentloaded")

            # Print the page title for confirmation.
            print(f"Opened: {page.title()}")

            # Wait for the user to start today's quiz manually.
            input("\nStart the quiz manually in Firefox, then press Enter here.")

            # Wait for the first question to become visible.
            if not wait_for_question(page):
                print("No question detected. Check the browser page and try again.")
                context.close()
                return

            # Track the previous question to detect transitions.
            previous_question = ""

            # Process the seven questions in order.
            for question_number in range(1, 8):
                # Wait for the next question when required.
                if question_number > 1:
                    if not wait_for_question(page, previous_question):
                        print("Could not detect the next question.")
                        input("Inspect Firefox, then press Enter to stop...")
                        break

                # Read the current question and its rule.
                details = read_current_question(page)
                question = details["question"]
                rule = details["rule"]
                previous_question = question

                # Start the 24-second safety clock immediately.
                question_deadline = time.monotonic() + QUESTION_LIMIT_SECONDS

                # Display the question before requesting suggestions.
                print(f"\n========== QUESTION {question_number}/7 ==========")
                print(f"Question: {question}")
                print(f"Rule: {rule or '[not detected]'}")

                # Generate three ranked AI candidates.
                print("\nGenerating three rarity-focused candidates...")
                candidates = generate_candidates(question, rule, count=3)

                # Display the ranked candidates for transparency.
                for index, candidate in enumerate(candidates, start=1):
                    print(
                        f"{index:2}. {candidate['answer']} "
                        f"[popularity: {candidate['popularity']}; "
                        f"confidence: {candidate['validity_confidence']}]"
                    )

                # Track the most recent candidate submitted.
                last_candidate = ""

                # Submit candidates until rejection, transition or timeout.
                for index, candidate in enumerate(candidates, start=1):
                    # Stop submitting when the safety deadline is reached.
                    if time.monotonic() >= question_deadline:
                        print("Question timer safety limit reached.")
                        break

                    # Read the candidate answer.
                    answer = candidate["answer"].strip()
                    last_candidate = answer

                    # Capture old feedback to avoid stale rejections.
                    old_feedback = ""
                    feedback_locator = page.locator(FEEDBACK_SELECTOR)
                    if feedback_locator.count() and feedback_locator.is_visible():
                        old_feedback = feedback_locator.inner_text().strip()

                    # Fill the answer box with the candidate.
                    page.locator(ANSWER_SELECTOR).fill(answer)

                    # Submit the answer using the Enter key.
                    page.locator(ANSWER_SELECTOR).press("Enter")

                    # Wait briefly for rejection or score-screen transition.
                    response_deadline = min(
                        question_deadline,
                        time.monotonic() + RESPONSE_WAIT_SECONDS,
                    )

                    # Watch for the rejection message or result button.
                    outcome = "pending"
                    while time.monotonic() < response_deadline:
                        # Check for Boreen's explicit rejection message.
                        feedback = page.locator(FEEDBACK_SELECTOR)
                        if feedback.count() and feedback.is_visible():
                            # Ignore feedback left over from the previous guess.
                            feedback_text = feedback.inner_text().strip()
                            if feedback_text and feedback_text != old_feedback:
                                outcome = "rejected"
                                break

                        # Check whether the score screen has appeared.
                        next_button = page.locator(NEXT_SELECTOR)
                        if next_button.count() and next_button.is_visible():
                            outcome = "checkpoint"
                            break

                        # Check whether the question has changed.
                        prompt = page.locator(QUESTION_SELECTOR)
                        if not prompt.count() or not prompt.is_visible():
                            outcome = "checkpoint"
                            break

                        # Briefly wait before checking again.
                        page.wait_for_timeout(100)

                    # Record and report an explicit rejection.
                    if outcome == "rejected":
                        message = page.locator(FEEDBACK_SELECTOR).inner_text().strip()
                        print(f"Rejected {index}/3: {answer} — {message}")
                        save_attempt(
                            question_number, question, rule, answer, "rejected"
                        )
                        continue

                    # Pause candidate submission when the page transitions.
                    if outcome == "checkpoint":
                        print(f"Page transitioned after: {answer}")
                        break

                    # Avoid rapid duplicate submissions when the response is unclear.
                    print(f"No clear response after submitting: {answer}")
                    break

                # Wait for the score screen after the question ends.
                remaining = max(0, question_deadline - time.monotonic())
                result_found = wait_for_result_screen(page, remaining + 8)

                # Pause indefinitely for human inspection at the checkpoint.
                print("\n========== SCORE SCREEN ==========")
                print(f"Visible score: {visible_score(page) or '[not detected]'}")
                if result_found:
                    button_text = page.locator(NEXT_SELECTOR).inner_text().strip()
                    print(f"Next button: {button_text}")
                else:
                    button_text = ""
                    print("Score button not detected; inspect the browser manually.")

                # Ask the user to classify the outcome manually.
                accepted = input(
                    "Was the last submitted answer accepted? "
                    "[y]es / [n]o / [t]imeout / [u]nknown: "
                ).strip().lower()

                # Store the manually confirmed outcome.
                if accepted == "y":
                    save_attempt(
                        question_number,
                        question,
                        rule,
                        last_candidate,
                        "accepted",
                        visible_score(page),
                    )
                elif accepted == "t":
                    save_attempt(
                        question_number, question, rule, "", "timeout", visible_score(page)
                    )
                else:
                    save_attempt(
                        question_number,
                        question,
                        rule,
                        last_candidate,
                        "manual_review",
                        visible_score(page),
                    )

                # Stop if the score screen button is missing.
                if not result_found:
                    input("Resolve the page manually, then press Enter to stop...")
                    break

                # Require confirmation before advancing the journey.
                input(f"Press Enter to click '{button_text}' and continue...")

                # Click the visible next or final-result button.
                page.locator(NEXT_SELECTOR).click()

                # Handle the final result screen after question seven.
                if question_number == 7:
                    # Wait for the final journey result to render.
                    page.wait_for_timeout(1000)

                    # Print visible page text for final-result inspection.
                    print("\n========== FINAL JOURNEY RESULT ==========")
                    print(page.locator("body").inner_text())

                    # Save a final manual confirmation checkpoint.
                    input("\nJourney complete. Press Enter to close Firefox...")
                    break

            # Close the isolated browser session.
            context.close()
