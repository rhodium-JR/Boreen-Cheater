# Project instructions

## Purpose
Boreen-Cheater automates daily Boreen trivia journeys across England, Wales, Scotland, Ireland and the USA. It uses the OpenAI API to propose concise, rarity-oriented answers, Playwright to interact with Boreen in Firefox, and SQLite to store results.

## Technology and architecture
- Python application; use the standard library wherever practical.
- `browser.py` owns the shared Playwright journey workflow and browser/profile lifecycle.
- `ai_solver.py` owns OpenAI candidate generation.
- `regions.py` owns regional URLs and dispatches to the shared browser workflow.
- `database.py` owns SQLite schema creation, migrations and data access.
- Root-level launcher scripts select one edition or run all editions.
- Persistent Firefox profiles are local state; the test launcher uses a temporary private context.

## Important files
- `All.py`: sequential multi-edition run and end-of-day summary.
- `browser.py`: selectors, start/resume logic, answer submission, score capture and legacy CSV logging.
- `ai_solver.py`: OpenAI Responses API prompt and candidate parsing.
- `database.py`: journeys/questions tables and statistical queries.
- `regions.py`: edition names and URLs.
- `archive_scraper.py` and `archive_database.py`: independent public historical archive collector and its `data/archive.db` store.
- `archive_analysis.py`: rebuildable statistics and sparse associations derived from the archive tables.
- `README.md`: setup and user-facing usage.
- `.env.example`: required environment variable template.

## Development commands (Windows PowerShell)
```powershell
# Create and activate the virtual environment.
py -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install Python dependencies.
py -m pip install -r requirements.txt

# Install the Firefox browser used by Playwright.
py -m playwright install firefox

# Run one edition or all editions.
py UK.py
py Ireland.py
py All.py

# Compile-check all Python modules without running a journey.
py -m compileall -q .
```

Lightweight `unittest` coverage is in `tests/`; there is no configured CI workflow. Keep compile checks distinct from behavioural tests.

## Coding conventions
- Keep changes focused and compatible with the existing module boundaries.
- Use descriptive names, docstrings for public functions and short comments for non-obvious operations.
- Keep region-specific behaviour in `regions.py` or configuration, not duplicated across launchers.
- Keep database SQL and schema changes in `database.py`.
- Prefer standard-library solutions over new dependencies.
- Preserve the existing Windows PowerShell workflow and `py` launcher commands.

## Data and security
- Never read, print, commit or request the contents of `.env`; it contains the OpenAI API key.
- Keep API keys in environment variables loaded through python-dotenv.
- Never commit SQLite databases, CSV logs, Firefox profiles, virtual environments or browser state.
- Treat `data/boreen.db` as user data. Never delete, reset or migrate it destructively.
- Keep `data/archive.db` separate from `data/boreen.db`; the archive scraper must never open or alter the personal journey database.
- Keep original archive journey/question/answer rows as the source of truth; derived analysis must be rebuildable and update atomically.
- Analysis revision checks must detect changed refreshed content even when row counts stay the same; preserve the last successful analysis if rebuilding fails.
- Keep association candidates sparse and support-filtered. Treat co-occurrence and answer-set overlap as evidence, not semantic equivalence.
- Keep archive collection read-only against Boreen, with a delay, timeout, limited retries, and validation before successful persistence.
- Automatic archive sync must run only after personal results are saved and the timed question workflow is finished; catch sync failures so gameplay success is preserved.
- Use Boreen's current issue number for that edition and never request the active journey. Retry the immediate predecessor each run and cool down older 404s.
- `BOREEN_ARCHIVE_SYNC=0` disables automatic sync; the standalone archive CLI must remain usable.
- Defer analysis during the five-edition `All.py` sequence and rebuild once after it; individual launchers may rebuild after their own changed archive sync.
- Back up local data before any schema migration that could alter stored records.
- Do not expose session cookies, profile contents, credentials or private player information in logs.

## Browser automation safety
- Boreen's DOM selectors and page flow are external dependencies and can change.
- Verify selectors against the current site before changing them.
- Keep question timer handling bounded; avoid duplicate answer submissions when the outcome is uncertain.
- Preserve per-edition persistent profiles and the temporary private test mode.
- Do not run live journeys as a test without the user's explicit request.

## Database and statistics
- SQLite is the primary structured record; CSV files are supplementary logs/exports.
- Preserve existing records and use additive, guarded schema migrations.
- Be explicit about how incomplete journeys and `code_error` scores affect averages.
- Keep edition identity and game date in every journey/question query.

## Production and historical retrieval
- Production defaults to the enhanced two-stage original-prompt profile via `BOREEN_SOLVER_MODE=enhanced`. Preserve `legacy` for the original single-call solver and `historical` for the evaluated Strategy E profile.
- Enhanced stage one generates a configurable pool (default 10) with the original prompt, low reasoning and Structured Outputs; stage two independently selects three pool positions. Do not send historical evidence in enhanced mode.
- Bound evaluation with `BOREEN_ENHANCED_EVALUATION_TIMEOUT` (default 5 seconds) and the remaining question timer. On evaluator failure or insufficient time, submit the first-stage top three. Keep API retries disabled.
- Keep production retrieval at the evaluated 0.18 confidence threshold and retain the model's candidate order. Do not introduce ranking or prompt changes without an explicit request.
- Enhanced mode uses GPT-6 Luna, low reasoning, a 10-candidate structured pool (1,800 output-token cap) and structured evaluator (500 output-token cap); both have a conservative 2,500-token input preflight. Historical mode uses the evaluated 1,100-token output cap.
- Enforce `game_date < target_date` and exclude the active issue in every retrieval. If archive data is missing/outdated or retrieval fails, solve without evidence. Do not run archive analysis during timed gameplay.
- Disable API retries. Any single no-evidence fallback is allowed only after an evidence-backed request failure and only when enough question time remains.
- Persist solver settings, retrieval provenance, full candidate pool/order, evaluator selection, final order, per-call durations/tokens/cost, submissions and outcomes in the personal database. Logging errors must not break gameplay. Historical old rows stay classified as unknown.
- Benchmark API work is separate from gameplay; never make paid benchmark calls or run live journeys as tests without explicit authorization.
- Enforce `game_date < target_date` and exclude the target journey in every retrieval evaluation. Never use target answers when constructing or ranking retrieval candidates.
- Preserve retrieval provenance and report abstentions separately from unmatched generated answers.
- Strict archive answer matching remains the benchmark default. Validated gameplay-equivalent rules require regression tests; diagnostic approximate matches must never award points.
- Treat missing published answers as uncertain evidence, not proof that a generated answer is invalid.
- Do not make paid API calls or run live journeys unless the user explicitly authorises them for the current task.
- Historical archive records must retain original answer text and store a separate normalised form; use all score tiers and include collapsed answer lists.

## Git and change management
- Inspect current branch and working-tree status in the user's local checkout before editing locally.
- Never discard or overwrite uncommitted work.
- Fetch the latest file version/SHA before GitHub content updates.
- Do not rewrite history or delete project files without approval.
- Run relevant static checks and tests where available; state clearly what was and was not tested.

## Retrieval and benchmark notes
- `archive_retrieval.py` uses only source archive rows strictly earlier than the requested game date. If the date is missing, it returns no historical evidence. It does not query unrestricted answer statistics or association tables, preventing future-data leakage.
- `benchmark_solver.py` is dry-run by default, uses a seeded regional/category/answer-list stratified sample and saves completed API rows for resume. API work requires `--execute`, `--max-calls`, `--max-budget`, and explicit or default token pricing assumptions.
- Benchmark candidate scoring uses the first accepted candidate. An archive miss is unmatched, not proof of invalidity. The target answer list is accessed by the scoring function only after generation.
- Experimental prompt additions and reasoning settings remain available for saved benchmark tools; the shared production wrapper selects the requested mode and preserves the exact evaluated E settings by default.
