# Boreen Cheater

A local Python project for testing AI-assisted answers in Boreen using a persistent Playwright Firefox profile.

## Setup (Windows PowerShell)

```powershell
# Create a virtual environment.
py -m venv .venv

# Activate the virtual environment.
.\.venv\Scripts\Activate.ps1

# Install the Python dependencies.
py -m pip install -r requirements.txt

# Install Playwright's Firefox browser.
py -m playwright install firefox

# Create your private environment file.
Copy-Item .env.example .env
```

Add your OpenAI API key to `.env`. Never share or commit this file.

If PowerShell blocks activation, run commands using the environment's Python directly:
```powershell
# Install dependencies without activating the environment.
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Run the application without activating the environment.
.\.venv\Scripts\python.exe main.py
```

## Run

```powershell
# Start the Boreen test workflow.
py main.py
```

The program opens a dedicated, persistent Firefox profile in normal (non-private) mode. Sign in to Boreen in that window once; the profile retains its login between runs. It does not automatically start the quiz: start it manually in the browser.

For each of the seven questions, it:
1. Reads the question and rule.
2. Starts a timer when the question is read and requests three rarity-focused candidate answers.
3. Submits candidates one at a time, stopping at an explicit rejection, page transition, or a 24-second safety deadline.
4. Stops the solving timer when the score screen appears, waits ten seconds for the score to settle, then records the score.
5. Automatically clicks the next-question button and repeats through all seven questions.

After question seven, it prints the final result and journey statistics, including individual scores, total, per-question average, solving times, and comparison with previous completed journeys.

## Important limitations

- The dedicated Playwright Firefox profile is stored locally in `data/firefox-profile/` and is excluded from Git. It is separate from your everyday Firefox profile.
- The 24-second limit is a conservative safety cutoff, not a reading of Boreen's actual countdown.
- The score screen can appear after either an accepted answer or a timeout, so the recorded score does not by itself prove which candidate was accepted.
- Popularity and validity confidence are AI estimates, not Boreen statistics.
- The category is not yet extracted automatically.
- If the page layout changes or an unexpected state appears, stop and inspect the browser rather than forcing the next action.

## Data

Candidate outcomes are appended to `data/boreen_attempts.csv`. Completed journey scores and solving times are stored in `data/boreen_journeys.csv`. Both CSV files and the persistent Firefox profile are local and excluded from Git. Historical averages are calculated from completed journeys recorded by this version onwards.

## Safety

The script never clicks the homepage start button. You start the journey manually. It then advances automatically after reading each score.

Check Boreen's terms before using automated submissions on the live service.
