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
- `archive_scraper.py` and `archive_database.py`: independent HTTP/BeautifulSoup historical collector with a separate SQLite store at `data/archive.db`.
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

## Current local development work
- The local checkout was fast-forwarded to `275fbe3`, which added this handoff and `AGENTS.md`.
- Database regression tests were added under `tests/`; Q7's inferred score is now persisted when directly missing, and journey statistics receive their region argument.
- The archive collector validates raw HTML archive pages from all five editions, stores answers in a separate database, skips successful journeys by default, and records unsuccessful attempts for recovery.
- Archive scraping must not touch `data/boreen.db`, browser profiles, live gameplay, or the AI solver.
- The initial collection default is journeys 1–41. Some regions may not publish every journey number; unavailable pages are recorded and reported.
- A local `data/archive.db` is generated by collection and is excluded from Git.
- Automatic archive synchronisation runs after completed results through `browser.py`, including pages that were already complete when opened; it uses the issue number observed for that edition and only considers older numbers.
- The sync coordinator calls the existing `archive_scraper.py` parser/fetch/save path. It checks the immediate predecessor each run, retries older 404s after 20 hours, and suppresses duplicate requests in one Python process.
- Set `BOREEN_ARCHIVE_SYNC=0` to disable automatic updates. Sync failures are caught after personal results are saved.
- Synchronisation tests cover several missing journeys, regional numbering, stale 404 recovery, network failure, completed-result pages and `All.py` dispatch.

## Recommended next steps
1. Run `py -m unittest discover -s tests -v` and `py -m compileall -q .` after code changes.
2. Observe the automatic archive update after each completed edition and review recurring unavailable pages.
3. Keep the archive scraper and database independent from the AI solver and answer-selection logic.
4. Decide and document whether `code_error` zeros should count in existing personal historical averages; do not silently change that calculation.
5. Consider dependency version pinning after checking the user's installed environment.
