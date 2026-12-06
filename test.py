"""Launch a temporary private Boreen session for experimentation."""

from regions import REGIONS, run_region


def main() -> None:
    """Ask which edition to test, then open a private session."""
    # Display the available regional editions.
    choices = list(REGIONS)
    print("Choose a Boreen edition to test:")
    for index, key in enumerate(choices, start=1):
        print(f"{index}. {REGIONS[key]['name']}")

    # Read the selected edition from the terminal.
    selection = input("Edition number: ").strip()

    # Validate the selected menu number.
    if not selection.isdigit() or not 1 <= int(selection) <= len(choices):
        print("Invalid selection.")
        return

    # Launch the selected edition in a temporary private session.
    run_region(choices[int(selection) - 1], private_session=True)


if __name__ == "__main__":
    # Run the test launcher.
    main()
