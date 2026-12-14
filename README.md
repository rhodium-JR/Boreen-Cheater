# Boreen Cheater

An automated Python player for Boreen. It uses the OpenAI API to generate three concise, rarity-focused answers for each question, submits them through Playwright, advances through the journey, and records scores and timings.

## Regional editions

| Script | Edition |
|---|---|
| UK.py or main.py | England |
| Wales.py | Wales |
| Scot.py | Scotland |
| Ireland.py | Ireland |
| USA.py | USA |
| test.py | Choose any edition in a temporary private session |

Each regional launcher uses its own persistent Firefox profile, so logins are kept separate. The test launcher uses a temporary private context that is discarded when Firefox closes.

## What it does

- Opens the selected Boreen edition.
- Starts or continues an existing journey automatically in headless Firefox.
- Reads each question and its rule.
- Uses a regional prompt to brainstorm a wider pool of possible answers internally.
- Ranks three concise candidates, prioritising likely validity and lower popularity.
- Submits candidates and tries Boreen's suggested alternative after a rejection, when offered.
- Waits for the score animation, records scores and timings, then advances.
- Reads Boreen's question counter and resumes from the active question.\n- Detects completed journeys and final cumulative scores.

## Setup (Windows PowerShell)

\`\`\`powershell
# Create a virtual environment.
py -m venv .venv

# Activate the virtual environment.
.\\.venv\\Scripts\\Activate.ps1

# Install the Python dependencies.
py -m pip install -r requirements.txt

# Install Playwright's Firefox browser.
py -m playwright install firefox

# Create your private environment file.
Copy-Item .env.example .env
\`\`\`

Add your OpenAI API key to .env. Never share or commit this file.

If PowerShell blocks activation, use the environment's Python directly:

\`\`\`powershell
# Install dependencies without activation.
.\\.venv\\Scripts\\python.exe -m pip install -r requirements.txt

# Run the default England edition.
.\\.venv\\Scripts\\python.exe UK.py
\`\`\`

## Run a regional edition

\`\`\`powershell
# Launch England with its persistent Firefox profile.
py UK.py

# Launch Wales with its persistent Firefox profile.
py Wales.py

# Launch Scotland with its persistent Firefox profile.
py Scot.py

# Launch Ireland with its persistent Firefox profile.
py Ireland.py

# Launch the USA with its persistent Firefox profile.
py USA.py

# Choose an edition in a temporary private session.
py test.py
\`\`\`

The first time a regional launcher is used, sign in if desired. Its Firefox profile is kept separately from the other editions. The test launcher does not use or alter those saved profiles. `All.py` runs England, Wales, Scotland, Ireland and USA automatically in sequence. It starts each journey and runs Firefox headlessly, without opening a browser window or requiring terminal input. Each region still uses its saved Firefox profile.

## Statistics and data

Local data is stored in:

- data/boreen_attempts.csv — candidate submissions and outcomes.
- data/boreen_journeys.csv — per-question scores, total scores and solving times.
- data/firefox-profile/ — existing England profile.
- data/firefox-profiles/ — other persistent regional profiles.

These files are excluded from Git.

## Configuration and limitations

- The solver returns three candidates after internally considering a wider set.
- Rarity and validity are AI estimates, not actual Boreen player statistics.
- The 24-second safety limit is a conservative cutoff.
- The score screen can appear after an accepted answer or a timeout; accepted answers are not always independently confirmed.
- The automated launcher clicks the homepage start/continue button when available. It reads the `.hud-q` question counter to resume an interrupted journey and recognises the final `.total` score screen. Headless mode requires each regional Firefox profile to already have a valid login if the site requires one. Scores from questions completed before a resumed run are marked as unavailable unless they were captured in that run; the final cumulative total is still recorded.
- Changes to Boreen's website may require selector updates.

Check Boreen's terms before using automated submissions on the live service.
