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


def test_firefox_connection() -> None:
    """Open Boreen and verify that its start button is detectable."""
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

        # Print the page title and detected button.
        print(f"Page title: {page.title()}")
        print(f"Start button: {page.locator(START_SELECTOR).inner_text()}")

        # Keep Firefox open until the user presses Enter.
        input("Connection successful. Press Enter to close Firefox...")

        # Close the browser cleanly.
        browser.close()
