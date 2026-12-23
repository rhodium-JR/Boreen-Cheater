"""Run every Boreen regional edition in sequence."""

import os

from regions import REGIONS, run_region
import database as db


def print_daily_summary() -> None:
    """Print the scores recorded today across all regional editions."""
    # Retrieve all saved editions for today's date.
    summaries = db.daily_summary()

    # Start the combined daily score.
    combined_total = 0
    combined_regions = 0

    # Print a clear heading for the daily report.
    print("\n" + "=" * 58)
    print("                    DAILY SCORE SUMMARY")
    print("=" * 58)

    # Follow the same order used to run the editions.
    region_order = ["ireland", "england", "scotland", "usa", "wales"]
    for region_key in region_order:
        # Retrieve the edition name and stored result.
        region_name = REGIONS[region_key]["name"]
        result = summaries.get(region_name)

        # Report editions that did not produce a database entry.
        if result is None:
            print(f"\n{region_name}: no result recorded")
            continue

        # Read the seven saved question scores.
        scores = result["scores"]
        score_values = [scores.get(number) for number in range(1, 8)]

        # Use the final Boreen total when available.
        final_total = result["final_total"]
        known_scores = [score for score in score_values if score is not None]
        total = final_total if final_total is not None else sum(known_scores)

        # Calculate the mean only when all seven scores are known.
        average = total / 7 if len(known_scores) == 7 else None

        # Print the edition's individual question scores.
        print(f"\n{region_name}")
        print(f"  Solver configuration: {result.get('solver_configuration', 'unknown')}")
        for solver_stats in db.solver_performance_summary(region_name):
            average_q = solver_stats["average_question_score"]
            average_text = f"{average_q:.1f}" if average_q is not None else "n/a"
            print(f"  {solver_stats['mode']} history: avg Q={average_text}, "
                  f"100={solver_stats['perfect_rate']:.1%}, 75+={solver_stats['75_plus_rate']:.1%}, "
                  f"unsuccessful={solver_stats['unsuccessful_rate']:.1%}, "
                  f"code-error={solver_stats['code_error_rate']:.1%}, "
                  f"cost=${solver_stats['estimated_cost_usd']:.4f}")
        for number, score in enumerate(score_values, start=1):
            score_text = f"{score} miles" if score is not None else "not recorded"
            print(f"  Q{number}: {score_text}")

        # Print the total and average for this edition.
        total_suffix = "" if result["completed"] else " (incomplete)"
        print(f"  Total: {total} miles{total_suffix}")
        if average is not None:
            print(f"  Average question score: {average:.2f} miles")
        else:
            print("  Average question score: unavailable (missing question scores)")

        # Add completed final totals to the combined daily score.
        if result["completed"] and final_total is not None:
            combined_total += final_total
            combined_regions += 1

        # Flag any disagreement with Boreen's displayed total.
        if result["score_matches"] == 0:
            print("  WARNING: recorded question scores do not match final total.")

    # Print the combined total across completed regional editions.
    print("\n" + "-" * 58)
    if combined_regions:
        print(
            f"Combined total: {combined_total} miles "
            f"across {combined_regions}/{len(region_order)} completed editions"
        )
    else:
        print("Combined total: no completed editions recorded")
    print("\nCombined solver performance:")
    for stats in db.solver_performance_summary():
        avg = f"{stats['average_question_score']:.1f}" if stats["average_question_score"] is not None else "n/a"
        print(f"  {stats['mode']}: {stats['questions']} Qs, {avg} average, "
              f"100={stats['perfect_rate']:.1%}, 75+={stats['75_plus_rate']:.1%}, "
              f"code errors={stats['code_error_rate']:.1%}, cost=${stats['estimated_cost_usd']:.4f}")
    for stats in db.solver_journey_summary():
        avg_total = f"{stats['average_journey_score']:.1f}" if stats["average_journey_score"] is not None else "n/a"
        rates = stats["rates"]
        print(f"  {stats['mode']} completed journeys: {stats['journeys']}, average={avg_total}, "
              f"625/650/675/700+={rates[625]:.1%}/{rates[650]:.1%}/{rates[675]:.1%}/{rates[700]:.1%}")
    print("=" * 58)


def update_archive_analysis() -> None:
    """Rebuild archive-derived tables once after the complete regional run."""
    try:
        from archive_analysis import run_analysis, summary_report

        result = run_analysis(print_summary=False)
        if result["rebuilt"]:
            summary_report()
    except Exception as exc:
        print(f"Historical analysis update failed ({exc}). Will retry next run.")


def main() -> None:
    """Launch all regional editions automatically in sequence."""
    # Follow the regional release order, keeping England second.
    region_order = ["ireland", "england", "scotland", "usa", "wales"]

    # Defer potentially expensive analysis until all regional archive updates
    # have finished, then restore the caller's previous environment setting.
    previous_defer_setting = os.environ.get("BOREEN_DEFER_ARCHIVE_ANALYSIS")
    os.environ["BOREEN_DEFER_ARCHIVE_ANALYSIS"] = "1"
    try:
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
    finally:
        if previous_defer_setting is None:
            os.environ.pop("BOREEN_DEFER_ARCHIVE_ANALYSIS", None)
        else:
            os.environ["BOREEN_DEFER_ARCHIVE_ANALYSIS"] = previous_defer_setting

    # Print all saved results after the regional sequence.
    print_daily_summary()

    # Rebuild derived archive statistics once, after all editions have synced.
    update_archive_analysis()

    # Confirm that the sequence has ended.
    print("\nAll requested editions have been processed.")


if __name__ == "__main__":
    # Start the regional sequence.
    main()
