# Boreen Cheater

An automated script to play (cheat at) Boreen. It uses the OpenAI API to generate three plausible, less-obvious answers for each daily question, submits them through Playwright, advances through the journey, and records scores and timings.

This is a personal automation project for experimenting with AI-assisted answers and analysing Boreen results.

## What it does

- Opens Boreen in a dedicated, persistent Firefox profile.
- Lets you sign in once and keeps that session between runs.
- Waits for you to start the daily journey manually.
- Reads each question and its rule.
- Uses the OpenAI API to suggest three concise answers, prioritising plausible but less obvious choices.
- Submits candidates automatically and detects the score screen.
- Waits ten seconds for the score animation to settle, records the score, then advances.
- Completes all seven questions and prints a journey summary.
- Records candidate outcomes, scores and solving times in local CSV files.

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

If PowerShell blocks activation, use the environment's Python directly:

```powershell
# Install dependencies without activation.
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Run without activating the environment.
.\.venv\Scripts\python.exe main.py
```

## Run

```powershell
# Start the automated Boreen player.
py main.py
```

The script opens a dedicated Firefox profile in normal (non-private) mode. Sign in to Boreen in that window once; the profile retains its login between runs. Start the daily journey manually in the browser. The script then detects the questions and handles the rest of the journey automatically.

## Statistics and data

At the end of a completed journey, the terminal reports:

- The score for each question (Q1–Q7).
- Total journey score and average score per question.
- Time from reading each question until the score screen appears.
- Comparison against the average score of previously recorded journeys.

Local data is stored in:

- `data/boreen_attempts.csv` — candidate submissions and outcomes.
- `data/boreen_journeys.csv` — per-question scores, total scores and solving times.
- `data/firefox-profile/` — persistent Firefox login session.

These files are excluded from Git.

## Configuration and limitations

- The solver currently requests three candidates per question.
- The 24-second safety limit is a conservative cutoff, not a reading of Boreen's actual countdown.
- The score screen can appear after either an accepted answer or a timeout; the score is recorded, but the accepted candidate is not always independently confirmed.
- Popularity and validity confidence are AI estimates, not actual Boreen player statistics.
- The script does not automatically click the homepage start button.
- Changes to Boreen's website may require selector updates.

Check Boreen's terms before using automated submissions on the live service.
