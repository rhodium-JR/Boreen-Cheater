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
    cleaned = score_text.lower().replace("miles", "").replace("+", "").strip()
    return int(cleaned)


def read_current_question(page) -> dict[str, str]:
    """Read the visible question and its explanatory rule."""
    # Read the main question heading.
    question = page.locator(QUESTION_SELECTOR).inner_text().strip()

    # Read the explanatory rule when it is present.
    rule_locator = page.locator(RULE_SELECTOR)
    rule = rule_locator.inner_text().strip() if rule_locator.count() else ""

    # Capture visible game text to help identify the category.
    game_locator = page.locator(".play")
    game_text = game_locator.inner_text().strip() if game_locator.count() else ""

    # Return the extracted page information.
    return {"question": question, "rule": rule, "game_text": game_text}


def test_read_question() -> None:
    """Open Boreen, start a journey, and read its first question."""
    # Start Playwright's synchronous browser controller.
    with sync_playwright() as playwright:
        # Launch a separate visible Firefox instance.
        browser = playwright.firefox.launch(headless=False)

        # Create a clean browser tab.
        page = browser.new_page()

        # Open the Boreen homepage.
        page.goto(BOREEN_URL, wait_until="domcontentloaded")

        # Wait until the journey start button appears.
        page.locator(START_SELECTOR).wait_for(state="visible", timeout=15000)

        # Print the page title.
        print(f"Page title: {page.title()}")

        # Start today's journey.
        page.locator(START_SELECTOR).click()

        # Wait until the first question is visible.
        page.locator(QUESTION_SELECTOR).wait_for(state="visible", timeout=15000)

        # Extract the current question and rule.
        details = read_current_question(page)

        # Print the question and explanatory rule.
        print("\n--- FIRST QUESTION ---")
        print(f"Question: {details['question']}")
        print(f"Rule: {details['rule'] or '[not found]'}")

        # Print visible game text to locate the category label.
        print("\n--- VISIBLE GAME TEXT ---")
        print(details["game_text"])

        # Keep Firefox open for manual inspection.
        input("\nReading successful. Press Enter to close Firefox...")

        # Close the browser cleanly.
        browser.close()
