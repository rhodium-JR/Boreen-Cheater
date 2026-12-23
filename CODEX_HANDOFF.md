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
- `archive_analysis.py`: rebuildable global/regional answer statistics and sparse answer/question associations stored in derived tables in `data/archive.db`.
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
- Analysis tests cover score/frequency statistics, distinct-question counting, thresholds, repeated-question score changes, association support, unchanged skips, same-count refreshes and atomic recovery after a failed rebuild.
- `All.py` defers derived analysis until all regional syncs finish; a single-region launcher analyses after its sync. `analysis_metadata` records version, source-content revision, settings, completion time, runtime and storage estimate.
- Benchmark on the current 157-journey, 397,618-answer archive: full rebuild about 43 seconds, unchanged revision check about 2.3 seconds, database about 128.7 MiB, and derived-table logical payload about 102.5 MB. Answer-pair generation is capped by rare anchors and per-answer top-ten retention; question relatedness is sparse TF-IDF plus answer-set Jaccard.

## Recommended next steps
1. Run `py -m unittest discover -s tests -v` and `py -m compileall -q .` after code changes.
2. Observe automatic archive and analysis refreshes after completed editions; the five-edition runner performs analysis once at the end.
3. Review top answer associations and related-question candidates before treating them as retrieval signals; overlap does not establish semantic meaning.
4. Rebuild or export manually with `py archive_analysis.py --force` or `--export-dir` when inspecting results.
5. Decide and document whether `code_error` zeros should count in existing personal historical averages; do not silently change that calculation.

## Historical retrieval and benchmark work
- Added `archive_retrieval.py` with date-cutoff filtering against original archive rows, exact/normalised question matches, lightweight token similarity, regional context, score-ranked candidates, low-score evidence, and bounded co-occurrence expansion. Missing cutoff means no evidence. Benchmark retrieval excludes its target journey.
- Added `benchmark_solver.py`: reproducible stratified question sampling, first-accepted candidate scoring, JSONL resume, question-level metrics, and dry-run call/cost estimates. No paid calls were launched. API execution is explicit and bounded by calls, budget and token caps.
- `ai_solver.generate_candidates` gained opt-in experimental reasoning/evidence/prompt/model/usage options; its default path is unchanged.
- Local dry-run sample: 10 questions × 4 strategies = 40 planned calls; observed retrieval average 0.053s and max 0.102s. At configured caps of 3,000 input and 500 output tokens per call, GPT-6 Luna standard pricing ($0.10/$0.50 per million) estimates a $0.022 worst case. This is a conservative token-cap estimate; actual use may be lower. Pricing reference: https://developers.openai.com/api/docs/models/gpt-6-luna.
- Starting benchmark recommendation: 25 questions, seed 17, all five regions and all four strategies; review the planned call count and cost, then obtain explicit user approval before adding `--execute`. This is a question sample, not complete-journey evidence.

## Benchmark investigation follow-up
- The first paid run is preserved at `data/benchmarks/first-paid-20-journeys/`. A separate investigation output is under `data/benchmarks/investigation/` and is local/ignored.
- `archive_matching.py` separates strict scoring from conservative punctuation/article/qualifier/plural equivalence; approximate diagnostic matching always returns score zero.
- `archive_retrieval.retrieve_experimental` keeps source provenance, weights answer evidence by source relevance, uses cutoff-only IDF and abstains below its configurable threshold. It is an experiment; the original function remains intact.
- Benchmark profile names A–F separate prompt version, reasoning effort and confidence-gated retrieval. Profiles use opt-in structured response output; the live workflow is unchanged.
- Benchmark API caps now default to 2,500 input tokens, 1,100 output tokens for low reasoning and 1,300 for medium reasoning. Dry-run cost estimates are strategy-specific; `--max-output-tokens` is an explicit compatibility override for both.
- `ai_solver.generate_candidates` now checks completion/refusal and candidate shapes, and can request Structured Outputs when explicitly enabled. Historical failed records did not preserve response body/status/usage, so the cause of the 28 JSON parse failures in that run cannot be established from local artifacts.
- Local same-date/live/archive comparison found 202 exact-question overlaps. Strict answer matching recognized 114 and agreed on score for 115. A conservative validated-equivalence diagnostic recognized more, but still left 31 positive live answers unmatched; inspect `live_archive_discrepancies.csv` before treating any rule as ground truth.
- No API calls or live journeys were made during this follow-up. Run the full unittest suite and compile check before future edits.
- Verification for this follow-up: 45 unittest tests passed; `compileall -q .`, `git diff --check`, and benchmark CLI help all completed successfully.

## Production integration (current local work)
- The user authorised promotion of Strategy E only; no further benchmark calls or live journeys are in scope.
- `production_solver.py` is the shared timer-aware wrapper. Historical mode is the default and uses GPT-6 Luna, low effort, the existing improved prompt, threshold 0.18 experimental retrieval, three candidates, Structured Outputs, 1,100 output tokens, and a 2,500-token conservative input preflight. It retains generated order. `BOREEN_SOLVER_MODE=legacy` selects the original prompt path.
- Retrieval uses the current date as a strict cutoff, explicitly excludes the active issue, and currently falls back without evidence when no successful regional archive has a prior game date within seven days or retrieval raises. A failed evidence-backed generation can get one no-evidence attempt only if at least eight seconds remain. API retries are disabled.
- `browser.py` connects this wrapper to every regional workflow, records full structured candidates and evidence/provenance, records submissions/outcomes, then links question rows to solver runs. Candidate logging failures are caught.
- `database.py` adds `questions.solver_run_id`, `solver_runs`, and `candidate_attempts` through guarded additive creation/migration. Existing personal records remain intact; old rows are reported as `unknown`.
- Regional and combined daily reports show configuration and observed question score/rate/error/time/cost summaries. Cost is an estimate based on saved token usage and the benchmark pricing assumption.
- Local checks: `\.venv\Scripts\python.exe -m compileall -q .` and `\.venv\Scripts\python.exe -m unittest discover -s tests -v`. Do not invoke a launcher for testing because that starts gameplay.
- Known limitation: Boreen category is passed only when the existing visible `.play` text contains a `Category:` or `Topic:` label; no new DOM selector was introduced. A seven-day archive freshness window is an operational fallback guard, not a server publication guarantee.

## Enhanced solver update
- The latest user request changes the production default to `BOREEN_SOLVER_MODE=enhanced`; earlier Strategy E default notes above are superseded. `legacy` is the exact original single-call path; `historical` retains Strategy E.
- Enhanced stage one reuses the original prompt with explicit ten-candidate diversity instructions (pool size configurable 3–20), GPT-6 Luna low reasoning and Structured Outputs. It uses 1,800 output tokens and a 2,500-token input preflight.
- Stage two independently selects three one-based pool positions using Structured Outputs, low reasoning, no historical evidence, 500 output tokens and the same 2,500-token input preflight. It has a configurable 1–10 second deadline, default five seconds, further bounded by remaining question time. Failed/skipped evaluation preserves the first-stage top-three order.
- API retries are disabled. The database migration adds candidate pool, original/evaluator/final order, per-call usage/cost/timing and evaluation-status fields while preserving prior run rows.
- Added local tests for pool prompt, structured evaluator position validation, default mode, two-stage ordering, timer skips and evaluator fallback. Run the entire `unittest` suite and compile check after this update; no API or live-game activity is in scope.
