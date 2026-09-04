# Argus

Argus crawls public company career pages, filters listings with a profile, and
writes only newly discovered jobs to local files.  It can also mirror new jobs
and crawl history to MySQL for the local dashboard.  MySQL is optional for CLI
crawls: file output remains the source of record when the database is absent.

## Quick start

Requires Python 3.9+.

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium

# Crawl the default profile.
python run_search.py

# Or choose a profile.
python run_search.py custom
```

`run_search.py` is the short profile runner.  For command-line options, use:

```bash
python search.py --profile default --timeout 60
python search.py --companies path/to/companies.yaml --titles path/to/titles.yaml \
  --output job_results/custom
```

Run the automated tests with:

```bash
./venv/bin/python -m unittest discover -s tests -q
# Or, when pytest is installed:
pytest
```

## Build and local installation

There is no frontend build step: the dashboard serves the files in
`frontend/` directly.  For an editable local package installation, run:

```bash
pip install -e .
```

To create distributable artifacts, install the standard build frontend and
run it from the repository root:

```bash
python -m pip install build
python -m build
```

Artifacts are written to `dist/`, which is ignored by Git.

## Configuration

Profiles live in `config/profiles/<profile>/`.  A profile requires
`titles.yaml` and normally has its own `companies.yaml`.  If that file is
missing, the runners fall back to `config/companies.yaml` when present.

`titles.yaml` controls title, location, seniority exclusions, and concurrency:

```yaml
max_workers: 4

titles:
  - Machine Learning Engineer
  - Research Scientist

locations:
  - California
  - Remote

exclude_levels:
  - principal
  - manager
```

Title matching is case-insensitive and configuration-driven.  A configured
phrase matches a title that contains the phrase or all of its words; fuzzy
matching is used only for small spelling or formatting variations.  Excluded
level tokens are checked first.

Locations are also profile-driven.  `Remote` explicitly enables remote roles.
Country values can match city-only listings through the optional local
GeoNames index (`geonamescache`); explicit countries on a job must not conflict
with the configured countries.

`companies.yaml` contains public careers endpoints:

```yaml
companies:
  - name: Example Company
    career_url: https://boards.greenhouse.io/example
    ats_type: greenhouse
```

Set `ats_type` to a supported adapter when known; `unknown`, `generic`, or
`custom` lets the detector select a public board or use the browser fallback.
The registry caches successfully validated board URLs in the gitignored
`companies_registry.json`. If a cached board later returns no jobs, the crawler
tries the original profile careers URL once so it can discover a replacement;
successful cached boards do not incur this extra request.

## Crawl flow and output

```text
profile YAML -> Orchestrator -> detector / ATS fetcher -> title filter
            -> location filter -> JobStore -> JSON + CSV
                                           -> MySQL (best effort)
```

Dedicated adapters currently cover Greenhouse, Lever, Ashby, Workday,
Eightfold, SuccessFactors, Workable, SmartRecruiters, Oracle, Recruitee,
Personio, BambooHR, Teamtailor, Pinpoint, TalentBrew, Salesforce, Phenom,
Amazon, Apple, Google, Meta, TikTok, and Uber. Teamtailor and Pinpoint use
lightweight public HTTP pages or feeds rather than Playwright. Other public
career pages use `GenericFetcher` with Playwright.

Results are written per profile, date, and company:

```text
job_results/
  default/
    2026-08-26/
      Example_Company/
        jobs.json
        jobs.csv
```

`JobStore` loads existing result files at startup and deduplicates by a
canonical job URL before writing.  This boundary is shared by concurrent
workers, so a job already saved in an earlier date folder is not written again.
File writes happen before best-effort MySQL persistence, ensuring a database
outage does not discard crawl output.

## Dashboard and MySQL

The dashboard needs a reachable MySQL schema.  Create it once with
`sql/jobsearch_schema.sql`, then configure either gitignored
`config/database.yaml` or these environment variables:

`MYSQL_URL`, `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, and
`MYSQL_DATABASE`.

```bash
./venv/bin/python web/server.py
# Open http://127.0.0.1:8787

ARGUS_PORT=9000 ./venv/bin/python web/server.py
```

The server binds to `127.0.0.1`.  It serves the static frontend and exposes
job, facet, and crawl-run APIs.  The dashboard reads `jobs`, `companies`, and
`crawl_runs`, and its only job mutation is `jobs.applied`; crawler upserts
preserve that field.  See [frontend/README.md](frontend/README.md) for the UI
module and API behavior.

### Unloaded company follow-up list

After manually applying the added `unloaded_companies` table definition from
`sql/jobsearch_schema.sql`, refresh the list with:

```bash
./venv/bin/python sync_unloaded_companies.py
```

The script reads the complete company set from gitignored
`companies_registry.json`, compares names case-insensitively with
`jobsearch.companies`, and writes the companies that have never been loaded
into `unloaded_companies`. Each row includes `name`, `career_url`, and an
`applied` checkbox for manual review or application. It clears and replaces
the table in one transaction each run, so companies loaded by a later batch
do not remain in the list, while retaining `applied` for companies that remain
unloaded. The dashboard provides the same refresh action in **Runs & Logs**;
the **Unloaded Companies** tab displays the resulting company names and
clickable Career URLs.

## Repository layout

```text
Argus/
  orchestrator.py              Concurrent crawl lifecycle and persistence flow
  orchestrator_profile.py      Profile parsing and validation
  filter.py, location.py       Title and location filtering
  models.py                    Company and Job domain models
  store.py, mysql_store.py     File output/deduplication and MySQL persistence
  registry.py                  Cached validated company board URLs
  ats/
    fetcher.py                 Shared fetcher lifecycle abstraction
    fetcher_registry.py        ATS type to adapter mapping
    detector*.py               ATS recognition and board URL resolution
    http_client.py             Retry and TLS fallback policy
    browser_utils.py           Shared Playwright operations
    generic*.py                Browser fallback and reusable parsing/navigation
    html_job_links.py          Order-independent HTML anchor parser
    <ats>.py                   ATS-specific adapters
config/profiles/               Per-profile crawler configuration
web/                           Local HTTP server, services, and run manager
frontend/                      Static dashboard modules and styles
sql/jobsearch_schema.sql       Manually provisioned MySQL schema
sync_unloaded_companies.py      Refreshes MySQL companies missing from the loaded set
tests/                         Deterministic unit and resilience tests
```

## Development notes

- Keep vendor-specific behavior in its ATS adapter; prefer existing shared
  helpers for HTTP, browser, parsing, and fetcher lifecycle behavior.
- Do not commit credentials, personal profiles, generated results, database
  dumps, or `companies_registry.json`.
- Crawling is read-only against public listings.  Respect target-site terms and
  applicable law.

All repository changes follow the project engineering standard in
`.codex/skills/jobsearch-engineering-standards/SKILL.md`.
