# Argus Architecture

## Purpose

Argus is a crawler for public job listings.  It discovers jobs from configured
company career pages, filters them using a profile, persists newly discovered
listings to files, and optionally records them in MySQL for the local
dashboard.  It does not submit applications, log in to job portals, or depend
on an LLM.

## Runtime architecture

```text
Profile configuration
  ├─ companies.yaml ──> Company / CompanyRegistry
  └─ titles.yaml ────> CrawlProfile -> JobFilter + LocationFilter
                                      |
                                      v
                               Orchestrator
                                      |
                  +-------------------+-------------------+
                  |                                       |
                  v                                       v
        ATSDetector -> ATSFetcherRegistry          GenericFetcher
                  |                                       |
                  +------------ CareerFetcher ------------+
                                      |
                                      v
                                     Job
                                      |
                                      v
                                  JobStore
                             ┌────────┴─────────┐
                             v                  v
                       JSON / CSV           MySQLStore
```

`Orchestrator` owns the crawl lifecycle: it loads configuration, resolves a
fetcher, applies title then location filtering, tracks outcomes, and hands
matching jobs to storage.  Companies run concurrently with the profile's
`max_workers` setting.  A stop event lets fetchers end cleanly after an
interruption.

## Core boundaries

| Layer | Responsibility |
| --- | --- |
| `Argus/models.py` | `Company` and `Job` domain data, including canonical job URL rules. |
| `Argus/orchestrator*.py` | Profile loading, concurrency, fetcher fallback, crawl outcomes. |
| `Argus/ats/` | Detection and vendor-specific retrieval/normalization. |
| `Argus/filter.py`, `location.py` | Profile-driven title and geography decisions. |
| `Argus/store.py` | Date-organized JSON/CSV output and process-safe URL deduplication. |
| `Argus/mysql_store.py` | Optional database writes and dashboard queries. |
| `web/` | Local HTTP API, background run state, and static-file serving. |
| `frontend/` | Browser-side API calls, state, rendering, and events. |

Fetchers implement the shared `CareerFetcher` lifecycle.  `ATSFetcherRegistry`
selects a dedicated adapter when possible; the browser-based generic fetcher
is the fallback for unknown or unsupported sites.  Shared HTTP retry/TLS,
browser, navigation, and HTML-link helpers prevent adapter duplication.

## Data flow and invariants

1. A runner selects `config/profiles/<name>/`; profile company configuration
   overrides the optional global company list.
2. The detector resolves corporate landing pages to public ATS boards.  The
   registry caches a board URL only after a fetcher returned jobs.
3. Adapters normalize listings into `Job` instances.  `JobFilter` runs before
   `LocationFilter`, preserving input order.
4. `JobStore` scans existing output at startup and uses canonical URLs to
   ensure each job is saved once.  Its lock makes this safe with parallel
   company crawls.
5. File output is committed before MySQL.  Database failures are logged and do
   not prevent JSON/CSV output.
6. MySQL upserts keep the dashboard-managed `jobs.applied` value unchanged.

The MySQL schema is provisioned manually from `sql/jobsearch_schema.sql`; no
runtime migration or schema creation is performed.

## Dashboard boundary

`web/server.py` builds the HTTP server with explicit `MySQLStore`, profile,
job, run, and frontend dependencies.  `RunManager` allows one background
crawl at a time and exposes in-memory progress/log state.  The frontend reads
database-backed jobs and runs; it does not read the crawler's JSON files.

The public local endpoints are:

| Endpoint | Purpose |
| --- | --- |
| `GET /api/bootstrap` | Initial jobs, profiles, runs, and active-run state. |
| `GET /api/jobs` | Paginated job list with filters. |
| `GET /api/facets` | Filter values for the current job scope. |
| `GET /api/runs` and `GET /api/runs/<id>` | Crawl history and active run state. |
| `POST /api/runs` | Start a crawl for a profile. |
| `PATCH /api/jobs/<id>/applied` | Update only a job's applied flag. |

## Operations

See [README.md](README.md) for installation, profile examples, CLI commands,
database configuration, dashboard startup, and test commands.  The supported
Python version is 3.9+; Playwright Chromium is required only for browser-based
career pages.
