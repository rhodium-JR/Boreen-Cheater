"""Boreen Cheater application entry point."""

from browser import test_archive_question


def main() -> None:
    """Run the archived-question inspection."""
    # Open Boreen without starting today's journey.
    test_archive_question()


if __name__ == "__main__":
    # Run the application entry point.
    main()
