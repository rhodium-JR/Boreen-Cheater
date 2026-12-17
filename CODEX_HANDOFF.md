# CODEX handoff

## Project
Boreen-Cheater is a Python automation tool for Boreen's five regional daily trivia editions. It generates rarity-focused answers with the OpenAI API, submits them using Playwright/Firefox, and records scores in SQLite.

## Repository snapshot
- Repository: https://github.com/rhodium-JR/Boreen-Cheater
- Default branch: `main`
- Inspected tip: `05593ef2366c74a7fb2db3d627f9c818b5fd702d`
- This handoff was added after inspecting that tip.
- The remote repository is visible, but the user's local checkout and working-tree status are not accessible in this session.

## Architecture
- Launchers: `All.py`, `UK.py`, `Ireland.py`, `Wales.py`, `Scot.py`, `USA.py`, `test.py`, `main.py`.
- `regions.py`: regional URL mapping and shared dispatch.
- `browser.py`: Playwright/Firefox journey workflow, answer submission, resume/recovery, score collection and CSV logging.
- `ai_solver.py`: OpenAI Responses API candidate generation.
- `database.py`: SQLite schema, journey/question persistence and historical queries.
- `README.md`: setup and usage.
- Dependencies in `requirements.txt`: `openai`, `playwright`, `python-dotenv`.

## Current functionality observed
- Five regional editions are configured.
- Each normal launcher uses a persistent regional Firefox profile; `test.py` uses a temporary private context.
- `All.py` runs Ireland, England, Scotland, USA and Wales sequentially and prints a daily score summary.
- The solver asks the configured OpenAI model for three concise, rarity-focused candidates.
- Browser automation starts/continues journeys, reads the HUD question counter, submits candidates, handles Boreen suggestions, waits for score screens and attempts recovery after interrupted runs.
- SQLite stores journeys, questions, scores, timings, answer popularity, completion state and score consistency.
- CSV files remain for candidate-attempt logs and legacy journey summaries.
- `data/boreen.db`, CSVs, Firefox profiles, `.env` and virtual environments are intended to remain local.

## Known limitations and risks
1. No automated test suite or CI workflow was present in the inspected repository tree.
2. Live browser behaviour depends on Boreen's current DOM selectors and timing; this has previously required recovery and timeout fixes.
3. `browser.py` is a large, monolithic workflow. Refactor only when a focused change justifies it.
4. Historical averages in `database.py` currently aggregate all non-NULL question scores from completed journeys. A stored zero with status `code_error` is included; missing scores are excluded. This can affect interpretation of averages.
5. The final cumulative total can be used to infer Q7 in memory, but the inspected Q7 flow should be checked to ensure any inferred score is also persisted to the SQLite question row.
6. `save_final_result` marks a journey completed even if the final total is unavailable; distinguish completion from confirmed score capture in future reporting.
7. Dependencies are not version-pinned in `requirements.txt`; reproducibility may vary as upstream packages change.
8. The README contains a literal escaped newline in one bullet and may need a small documentation tidy-up.
9. GitHub inspection cannot establish whether the user's local checkout has uncommitted changes or whether local data differs from the remote code.

## Development environment
Expected user environment is Windows PowerShell with Python, a project virtual environment, Firefox installed through Playwright, and a local `.env` containing `OPENAI_API_KEY`. Never request or expose the key.

Useful commands:
```powershell
# Activate the existing virtual environment.
.\.venv\Scripts\Activate.ps1

# Install dependencies.
py -m pip install -r requirements.txt

# Install Playwright Firefox.
py -m playwright install firefox

# Run all editions.
py All.py

# Compile-check the Python source.
py -m compileall -q .
```

## Recent work visible in repository
- Multi-edition sequential runner and per-edition daily score summary in `All.py`.
- SQLite daily summary and historical question-average query helpers in `database.py`.
- All-time and last-ten completed-journey question averages in `browser.py`.
- Latest inspected pre-onboarding commit: `05593ef`.

## Recommended next steps
1. On the user's Windows machine, inspect `git status --short --branch` before pulling or editing; preserve any local changes.
2. Run `py -m compileall -q .` after syncing the latest remote changes.
3. Add unit tests for database averages, especially missing scores, `code_error` rows, ordering of the last ten journeys and multi-region isolation.
4. Persist Q7's inferred score when it is derived from the final total, if the score was not already saved.
5. Decide and document whether `code_error` zeros should count in average question scores; avoid silently changing historical statistics.
6. Add a non-live test harness for database and reporting logic before altering browser automation.
7. Consider pinning dependency versions after checking the user's working environment.
