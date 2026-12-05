# Boreen Cheater

A local Python project for experimenting with Boreen browser automation, AI-assisted answer generation, and journey-score analytics.

## Planned workflow

1. Read the current Boreen question and its rule from the page.
2. Ask the OpenAI API for plausible, less-common answers.
3. Enter a chosen answer into the page.
4. Read the score from the result screen.
5. Save question, answer, category, and score to a local CSV file.

## Setup (Windows PowerShell)

```powershell
# Create and activate a virtual environment
py -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install dependencies
py -m pip install -r requirements.txt

# Install Playwright's Firefox browser
py -m playwright install firefox

# Create your local environment file
Copy-Item .env.example .env
```

Add your OpenAI API key to `.env`. Never commit this file.

## Development status

- [x] Repository and initial project structure
- [ ] Inspect and automate Boreen page controls
- [ ] Connect the OpenAI API
- [ ] Record question, answer, category, and score
- [ ] Complete an end-to-end journey
- [ ] Measure response latency and answer quality

## Notes

The project is experimental. Keep API keys private and check Boreen's terms before using automation on the live service.
