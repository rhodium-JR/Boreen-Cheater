"""Run every Boreen regional edition in sequence."""

from regions import REGIONS, run_region


def main() -> None:
    """Launch all regional editions automatically in sequence."""
    # Follow the regional release order, keeping England second.
    region_order = ["ireland", "england", "scotland", "usa", "wales"]

    # Run each edition using its persistent Firefox profile.
    for index, region_key in enumerate(region_order):
        # Retrieve the readable regional name.
        region_name = REGIONS[region_key]["name"]

        # Announce the next edition.
        print(f"\n{'=' * 50}")
        print(f"Starting {region_name} ({index + 1}/{len(region_order)})")
        print("The journey will start automatically in headless mode.")

        # Launch this edition and wait for its journey workflow.
        run_region(region_key)

        # Stop after the final edition.
        if index == len(region_order) - 1:
            break

    # Confirm that the sequence has ended.
    print("\nAll requested editions have been processed.")


if __name__ == "__main__":
    # Start the regional sequence.
    main()
