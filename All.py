"""Run every Boreen regional edition in sequence."""

from regions import REGIONS, run_region


def main() -> None:
    """Launch each regional edition, allowing an early exit."""
    # Keep the editions in the preferred running order.
    region_order = ["england", "wales", "scotland", "ireland", "usa"]

    # Run each edition using its persistent Firefox profile.
    for index, region_key in enumerate(region_order):
        # Retrieve the readable regional name.
        region_name = REGIONS[region_key]["name"]

        # Announce the next edition.
        print(f"\n{'=' * 50}")
        print(f"Starting {region_name} ({index + 1}/{len(region_order)})")
        print("The browser will open; start the journey manually.")

        # Launch this edition and wait for its journey workflow.
        run_region(region_key)

        # Stop after the final edition.
        if index == len(region_order) - 1:
            break

        # Allow the user to continue or quit.
        choice = input("\nPress Enter for the next edition, or Q to quit: ")
        if choice.strip().lower() == "q":
            print("Stopping the regional sequence.")
            break

    # Confirm that the sequence has ended.
    print("\nAll requested editions have been processed.")


if __name__ == "__main__":
    # Start the regional sequence.
    main()
