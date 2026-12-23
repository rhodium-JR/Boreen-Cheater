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
- Reads Boreen's question counter and resumes from the active question.
- Detects completed journeys and final cumulative scores.

## Setup (Windows PowerShell)

```powershell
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
```

Add your OpenAI API key to .env. Never share or commit this file.

If PowerShell blocks activation, use the environment's Python directly:

```powershell
# Install dependencies without activation.
.\\.venv\\Scripts\\python.exe -m pip install -r requirements.txt

# Run the default England edition.
.\\.venv\\Scripts\\python.exe UK.py
```

## Run a regional edition

```powershell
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
```

The first time a regional launcher is used, sign in if desired. Its Firefox profile is kept separately from the other editions. The test launcher does not use or alter those saved profiles. `All.py` runs Ireland, England, Scotland, USA and Wales automatically in release order. It starts each journey and runs Firefox headlessly, without opening a browser window or requiring terminal input. Each region still uses its saved Firefox profile.

## Statistics and data

Local data is stored in:

- data/archive.db — public historical answers collected by the independent archive scraper.
- data/boreen.db — personal journeys, solver metadata, candidate attempts and results.
- data/boreen_attempts.csv — candidate submissions and outcomes.
- data/boreen_journeys.csv — per-question scores, total scores and solving times.
- data/firefox-profile/ — existing England profile.
- data/firefox-profiles/ — other persistent regional profiles.

These files are excluded from Git.

## Configuration and limitations

- The solver returns three candidates after internally considering a wider set.
- Rarity and validity are AI estimates, not actual Boreen player statistics.
- The 24-second safety limit is a conservative cutoff.
- A question result is marked confirmed when Boreen displays its score screen; missing earlier questions on a resumed daily journey are recorded as `code_error`.
- The automated launcher clicks the homepage start/continue button when available. It reads the `.hud-q` question counter and uses the SQLite record for that region and date to recover missed questions. The final `.answers .qa` section is used to collect answer popularity and answer-count data. Headless mode requires each regional Firefox profile to already have a valid login if the site requires one.
- Changes to Boreen's website may require selector updates.
- Enhanced solving is the default (`BOREEN_SOLVER_MODE=enhanced`). Stage one uses
  the original prompt, GPT-6 Luna, low reasoning, Structured Outputs and a pool of
  ten diverse candidates. Stage two independently selects three candidates from
  that pool, with a five-second maximum evaluation window. It does not retrieve or
  include historical evidence. Set `BOREEN_SOLVER_MODE=legacy` for the exact
  original three-candidate call, or `BOREEN_SOLVER_MODE=historical` for the
  previously integrated Strategy E. The mode applies to every launcher and
  `All.py`.
- Enhanced pool size and evaluation timeout can be set with
  `BOREEN_ENHANCED_POOL_SIZE` (3–20; default 10) and
  `BOREEN_ENHANCED_EVALUATION_TIMEOUT` (1–10 seconds; default 5). The evaluator
  has its own 2,500-token conservative input preflight and 500-token output cap;
  generation has a 2,500-token input preflight and 1,800-token output cap.
- Historical-mode evidence is restricted to successful archives dated before the
  current game date and the active issue number is excluded. If the archive is
  missing, stale (no successful regional archive in the preceding seven days),
  or retrieval fails, the improved prompt runs without evidence. A failed request
  with evidence can receive one no-evidence retry only when the question timer
  still leaves at least eight seconds; API-level retries are disabled.
- Solver diagnostics are stored additively in `data/boreen.db` (`solver_runs` and
  `candidate_attempts`). Existing rows are preserved and appear under the
  `unknown` configuration in summaries. Enhanced rows include the full stage-one
  pool, original order, evaluator selection, final order, per-call duration/tokens/
  estimated cost, and evaluation status. The regional journey report and `All.py`
  show averages, answer rates, errors, timing and estimated API expenditure.
  Candidate/retrieval JSON includes historical provenance and all structured
  fields; API credentials are never stored.

Check Boreen's terms before using automated submissions on the live service.

## Historical answer archive

`archive_scraper.py` collects the public answer archive over HTTP. It uses
`requests` and BeautifulSoup, does not open Firefox, and does not call the AI
solver or change a live game journey. Its data is kept separately in
`data/archive.db`; the personal journey database at `data/boreen.db` is not
used or modified.

The initial collection range is journeys 1–41 across all five editions:

```powershell
# Collect journeys 1–41 for all editions. Successful journeys are skipped on reruns.
py archive_scraper.py

# Collect one edition or a custom range.
py archive_scraper.py --region england --start 1 --end 41

# Include newer journeys as they are published.
py archive_scraper.py --start 42 --end 45

# Refresh previously collected journeys.
py archive_scraper.py --force
```

The scraper validates that each page has seven numbered questions and at least
one answer for each question. It checks the count shown for collapsed answer
lists, stores every published scoring tier, and only marks a journey successful
after validation. Unavailable and malformed pages are recorded and retried on
later runs. The delay, timeout, and retry count can be adjusted with
`--delay`, `--timeout`, and `--retries`.

`archive_journeys` stores per-edition journey metadata and the calculated
maximum journey score. `archive_questions` stores each question's category,
wording, rule, maximum score, and answer count. `archive_answers` stores the
original answer text, a case-folded Unicode-normalised matching value, and its
score. `archive_scrape_attempts` retains failed attempts without erasing a
previously validated scrape.

Run the local parser and database tests with:

```powershell
py -m unittest discover -s tests -v
```

### Automatic archive synchronisation

After a regional journey's personal result has been saved, the shared game
workflow checks older journey numbers for that region and collects missing
published archives through the same scraper and database code. It also runs
when Boreen opens an already completed result page. The current active journey
is never requested. The immediately preceding archive is checked each run;
older 404 pages are retried after a 20-hour cooldown. Network or archive errors
are reported without changing the saved gameplay result.

Automatic synchronisation is enabled by default. To disable it for a PowerShell
session, set:

```powershell
$env:BOREEN_ARCHIVE_SYNC = "0"
py All.py
```

Set it to `1`, or open a new PowerShell session, to enable synchronisation
again. The standalone `archive_scraper.py` command remains available.

## Historical knowledge analysis

`archive_analysis.py` builds rebuildable global and regional answer statistics,
answer associations, and repeated or related question records inside
`data/archive.db`. The original archive tables remain unchanged and are the
source for every rebuild. An archive-content fingerprint includes question and
answer values, so a refreshed journey is detected even if its record counts do
not change. An unchanged fingerprint skips the analytical rebuild.

Run the analysis independently, or force a rebuild / export CSV files:

```powershell
py archive_analysis.py
py archive_analysis.py --force
py archive_analysis.py --min-support 5 --export-dir data/archive-analysis
```

The global and per-region answer tables include score averages, population
standard deviation, score bands, first and most recent dates, and distinct
question-text and question/rule context counts. Repeated occurrences remain in
appearance-based score statistics, but versatility thresholds count each
normalised question and acceptance-rule context once. “Consistently perfect”
means at least five distinct contexts whose observed scores are all 100; the
90% threshold averages 100-point rates across distinct contexts.

Answer associations use distinct accepted-answer lists, a minimum support of
three distinct question/rule contexts, rare-anchor candidate filtering, and
the ten strongest stored neighbours per answer. They report support, Jaccard,
conditional co-occurrence and lift. Co-occurrence is supporting evidence, not
proof that answers mean the same thing. Question relationships use local
word-level TF-IDF, acceptance-rule similarity, category agreement and
answer-set Jaccard; exact and normalised repeated questions are kept distinct
from related-question candidates.

After automatic regional archive updates, an individual launcher rebuilds
analysis only if the archive revision changed. `All.py` defers that check until
all five regions finish, avoiding repeated expensive work. Analysis errors
leave the last successful derived tables in place and do not affect gameplay
or saved archive journeys. Optional exports include global/regional answer
statistics, associations, question links, and original answer text with score
and question context.

## Historical retrieval and offline benchmarking

`archive_retrieval.py` returns compact question matches, high and low scoring
answers, and a small set of associated candidates. It scans original archive
records with a strict `game_date < cutoff_date` condition; missing cutoffs return
no evidence. Benchmark calls also exclude the target journey. It deliberately
avoids global derived analysis tables, because those tables can contain future
information. Retrieval currently measures under 0.11 seconds for a 10-question
sample on the local archive.

Run the local, no-API benchmark dry run with:

```powershell
py benchmark_solver.py --questions 25 --seed 17
```

The initial four strategies are baseline, medium reasoning, historical evidence,
and their combined adaptive prompt. API execution requires `--execute`, an
explicit maximum call count, and a budget cap. Each API result is appended to
`data/benchmarks/results.jsonl`; completed question/strategy pairs are skipped
on resume. The default dry run reports the planned call count and worst-case
cost estimate using the command's input/output token caps and configured rates.
Question scoring uses the first accepted candidate and labels an archive miss as
unmatched, not confirmed invalid. `--questions` samples individual questions;
no complete-journey performance is inferred from question averages.

The production workflow defaults to the enhanced two-stage original-prompt mode.
Offline benchmark tools remain separate and do not change production settings.
Use `BOREEN_SOLVER_MODE=legacy` for the original single-call behavior or
`BOREEN_SOLVER_MODE=historical` for Strategy E.
Benchmark token caps default to 2,500 input tokens, 1,100 output tokens for low
reasoning, and 1,300 output tokens for medium reasoning. These exceed the saved
run's observed output maxima (846 low and 990 medium). The dry-run cost estimate
uses the effort-specific cap; `--max-output-tokens` remains an explicit override
for both efforts.

For offline investigation, the original retriever remains available beside an
experimental confidence-gated path in `retrieve_experimental`. The experimental
path carries question-level provenance, relevance-weights candidate scores and
returns no candidates below its development-selected 0.18 confidence threshold. It still uses strict
historical date cutoffs and excludes the benchmark target journey. The six
factor-separated benchmark profiles include `A`–`I` (original/improved prompt ×
low/medium reasoning, with retrieval enabled only for E/F). Run them explicitly
with `py benchmark_solver.py --strategies A B C D E F ...`; all six use
Structured Outputs, and the same call and budget safeguards apply. This is an
experimental benchmark path; the live workflow is unchanged.

`archive_matching.py` provides strict, conservative validated-equivalence, and
diagnostic matching modes for offline comparison. Diagnostic similarity never
awards a score. Investigation artifacts from the first paid benchmark are
saved separately under `data/benchmarks/investigation/` and are excluded from
Git with the other local benchmark data.
