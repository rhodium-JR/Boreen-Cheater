"""Boreen Cheater application entry point."""

from ai_solver import generate_candidates


def main() -> None:
    """Run a terminal-only test of AI answer generation."""
    # Ask for the question text.
    question = input("Enter the Boreen question: ").strip()

    # Ask for the explanatory rule.
    rule = input("Enter the question rule: ").strip()

    # Ask for the optional category.
    category = input("Enter the category (optional): ").strip()

    # Stop if no question was entered.
    if not question:
        print("A question is required.")
        return

    # Generate ten ranked candidate answers.
    print("\nGenerating candidate answers...")
    candidates = generate_candidates(question, rule, category, count=10)

    # Display each candidate and its estimated popularity.
    print("\n--- RANKED CANDIDATES ---")
    for index, candidate in enumerate(candidates, start=1):
        print(f"\n{index}. {candidate['answer']}")
        print(f"   Popularity estimate: {candidate['popularity']}")
        print(f"   Validity confidence: {candidate['validity_confidence']}")
        print(f"   Reason: {candidate['reason']}")

    # Remind the user that estimates are not measured game data.
    print("\nPopularity is an AI estimate, not Boreen's actual answer data.")


if __name__ == "__main__":
    # Run the application entry point.
    main()
