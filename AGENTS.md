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

There is currently no committed automated test suite or configured CI workflow. Do not describe compile checks as behavioural tests.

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

## Git and change management
- Inspect current branch and working-tree status in the user's local checkout before editing locally.
- Never discard or overwrite uncommitted work.
- Fetch the latest file version/SHA before GitHub content updates.
- Do not rewrite history or delete project files without approval.
- Run relevant static checks and tests where available; state clearly what was and was not tested.
