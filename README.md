# Boreen Cheater

A local Python project for testing AI-assisted answers in Boreen using an isolated Firefox session.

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

The program opens a fresh, isolated Firefox context. It does not automatically start the quiz: start it manually in the browser, then press Enter in the terminal.

For each of the seven questions, it:
1. Reads the question and rule.
2. Requests ten ranked candidate answers from the OpenAI API.
3. Submits candidates one at a time, stopping at an explicit rejection limit, page transition, or a 24-second safety deadline.
4. Waits for the score screen and asks you to classify the outcome.
5. Waits for your confirmation before clicking the next-question button.

After question seven, it clicks the final button only after your confirmation and prints the final result page.

## Important limitations

- Firefox's new Playwright context is isolated and temporary, similar to a private session. Boreen may still enforce limits server-side.
- The 24-second limit is a conservative safety cutoff, not a reading of Boreen's actual countdown.
- The score screen can appear after either an accepted answer or a timeout. The program therefore asks you to confirm the outcome manually.
- Popularity and validity confidence are AI estimates, not Boreen statistics.
- The category is not yet extracted automatically.
- If the page layout changes or an unexpected state appears, stop and inspect the browser rather than forcing the next action.

## Data

Candidate outcomes are appended to `data/boreen_attempts.csv`. The CSV is local and excluded from Git.

## Safety

The script never clicks the homepage start button. You start the journey manually. It also never advances from a score screen without terminal confirmation.

Check Boreen's terms before using automated submissions on the live service.
