"""Boreen Cheater application entry point."""

from browser import test_firefox_connection


def main() -> None:
    """Run the Firefox connection test."""
    test_firefox_connection()


if __name__ == "__main__":
    main()
