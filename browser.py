"""Boreen browser interaction helpers."""

from playwright.sync_api import sync_playwright

# Selectors inspected manually in Firefox Developer Tools.
START_SELECTOR = ".landing-start"
QUESTION_SELECTOR = "#q-prompt"
RULE_SELECTOR = "#q-rule"
ANSWER_SELECTOR = "#answer"
NEXT_SELECTOR = ".btn-next"
SCORE_SELECTOR = ".km-chip"

# Boreen's public game page.
BOREEN_URL = "https://boreen.co.uk/"


def extract_score(score_text: str) -> int:
    """Extract miles from text such as '+75 miles'."""
    # Remove the unit and plus sign.
    cleaned = score_text.lower().replace("miles", "").replace("+", "").strip()

    # Convert the remaining number to an integer.
    return int(cleaned)


def read_current_question(page) -> dict[str, str]:
    """Read the visible question and its explanatory rule."""
    # Read the main question heading.
    question = page.locator(QUESTION_SELECTOR).inner_text().strip()

    # Read the explanatory rule when it is present.
    rule_locator = page.locator(RULE_SELECTOR)
    rule = rule_locator.inner_text().strip() if rule_locator.count() else ""

    # Capture visible game text for later category detection.
    game_locator = page.locator(".play")
    game_text = game_locator.inner_text().strip() if game_locator.count() else ""

    # Return the extracted page information.
    return {"question": question, "rule": rule, "game_text": game_text}


def test_archive_question() -> None:
    """Open Boreen and inspect an archived quiz selected manually."""
    # Start Playwright's synchronous browser controller.
    with sync_playwright() as playwright:
        # Launch a separate visible Firefox instance.
        browser = playwright.firefox.launch(headless=False)

        # Create a clean browser tab.
        page = browser.new_page()

        # Open the Boreen homepage without starting a journey.
        page.goto(BOREEN_URL, wait_until="domcontentloaded")

        # Wait until the homepage start button appears.
        page.locator(START_SELECTOR).wait_for(state="visible", timeout=15000)

        # Print the page title and start-button text.
        print(f"Page title: {page.title()}")
        print(f"Start button: {page.locator(START_SELECTOR).inner_text().strip()}")

        # Ask the user to navigate to an archived quiz.
        input("\\nNavigate to an archived quiz's play screen in Firefox.")
        input("When the question is visible, press Enter here...")

        # Check whether the archived question is visible.
        question_locator = page.locator(QUESTION_SELECTOR)

        # Read the question only when the selector exists.
        if question_locator.count() and question_locator.is_visible():
            # Extract the current question and rule.
            details = read_current_question(page)

            # Print the question and explanatory rule.
            print("\\n--- ARCHIVED QUESTION ---")
            print(f"Question: {details['question']}")
            print(f"Rule: {details['rule'] or '[not found]'}")

            # Print visible game text for category inspection.
            print("\\n--- VISIBLE GAME TEXT ---")
            print(details["game_text"])
        else:
            # Explain that the expected question was not detected.
            print("No question found. Check that the archived play screen is open.")

        # Keep Firefox open for further manual inspection.
        input("\\nPress Enter to close Firefox...")

        # Close the browser cleanly.
        browser.close()
