"""Boreen Cheater application entry point."""

from browser import run_journey_test


def main() -> None:
    """Launch the isolated Boreen journey test."""
    # Open a private-like Firefox session and run the test.
    run_journey_test()


if __name__ == "__main__":
    # Run the application entry point.
    main()
