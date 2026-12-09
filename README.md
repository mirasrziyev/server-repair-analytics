# Server Repair Operations Analytics

This is an end-to-end analytics project on a server repair center. Data from three messy source systems is combined into one clean dataset. Automated data quality controls catch the problems, a root-cause analysis explains why repair turnaround time went up, and a Tableau dashboard tracks the KPIs.

> **All data is simulated.** `src/00_generate_data.py` creates it with planted problems: duplicates, missing serial numbers, conflicting statuses and mixed date formats. No real company data is used.

**Tableau dashboard:** [Server Repair Operations Dashboard](https://public.tableau.com/views/ServerRepairOperationsDashboard/RepairKPIs)
**Exception report:** [`data/output/exception_report.xlsx`](data/output/exception_report.xlsx)
**KPI definitions:** [`docs/kpi_definitions.md`](docs/kpi_definitions.md)
**How the data would be collected:** [`docs/data_collection_plan.md`](docs/data_collection_plan.md)

---

## The question

Between the first five months of 2026 and September to November:

- Average turnaround time (TAT) rose from **12.1 to 19.5 days** (+61%).
- On-time performance against the 14-day SLA fell from **73% to 32%**.

Why did this happen, and what should change?

## Key findings

1. **Volume did not cause it.** Receipts stayed at about 76 units a week, and time spent in process (work plus test run time) stayed at 4.3 days per unit. The extra time is all waiting: idle time rose from 64% of TAT to 78%.
2. **Two waits explain 98% of the increase.** The TAT bridge below breaks the +7.4 days into pieces:
   - **Queue before Test: +4.1 days (56%).** Test station TS-03 stopped logging tests on Aug 3. TS-01 and TS-02 took on its load, going from about 27 to about 40 tests a week each, and the queue to get into test tripled from 1.8 to 5.9 days per unit.
   - **Parts wait for one part, PSU-3000W: +3.1 days (42%).** The average PSU wait went from 4.5 to 17.5 days, and 95% of PSU repairs now wait for parts (72% before). The planner's tracker notes say why: "Allocated to production line", "Supplier backorder", "Production has priority on PSU".
3. **The backlog shows the same thing.** Open units went from about 120 to about 210. Units open past the SLA went from about 7 to about 64. At the extract date, 136 of the 218 open units (62%) were waiting for parts or for test.
4. **The raw data overstated the backlog.** 30 units had been scanned in twice, and each duplicate ticket stayed open forever. Without the duplicate check, the backlog would read 248 instead of 218, 14% too high.

| Average TAT by ship week | What added to TAT |
|---|---|
| ![TAT trend](docs/images/tat_trend.png) | ![TAT bridge](docs/images/tat_bridge.png) |

![Idle time Pareto](docs/images/idle_pareto.png)

## Recommendations

1. **Test capacity.** Bring TS-03 back or add a test shift. Until then:
   - Pull from the test queue oldest-first, ranked by SLA risk.
   - Give No Fault Found (NFF) units a shorter confirmation test. NFF units use 15% of test runs.
2. **PSU-3000W supply.** Agree a set aside of PSUs for repair with production planning, and track the supplier backorder date weekly. The tracker quoted 7 days for PSU arrival, but the actual wait averaged 17.5 days, so the tracker's ETA cannot be used for planning.
3. **Aging alert.** Send a daily list of open units older than 10 days to the repair supervisor, so units are caught before they miss the 14-day SLA.
4. **Fix the data at the source.**
   - Void the 30 duplicate tickets.
   - Make the serial a required scan in QMS and the parts tracker.
   - Replace the manual parts tracker with a parts status field in the repair system.

## How it works

```mermaid
flowchart LR
    A[Repair system<br/>tickets + stage log<br/>CSV] --> S
    B[QMS<br/>quality records<br/>CSV] --> S
    C[Parts tracker<br/>manual Excel] --> S
    S[1. Extract and standardize<br/>Python / pandas] --> D[(2. Load + transform<br/>SQL: SQLite or PostgreSQL)]
    D --> Q[3. Quality checks<br/>critical checks + 18 exception rules]
    Q -->|any critical check fails| X[Stop: dashboard not refreshed]
    Q --> E[Exception report<br/>Excel, with owner per issue]
    Q --> T[4. Tableau feeds<br/>CSV]
    T --> V[Tableau dashboard]
    D --> R[5. Root-cause analysis<br/>TAT bridge, Pareto, charts]
```

One command runs everything: `python run_pipeline.py`. Each step runs only if the previous one succeeded, so bad data never reaches the dashboard. Scheduling that one command (for example with Windows Task Scheduler) automates the refresh.

### Layers

| Layer | What it holds | Where |
|---|---|---|
| Raw | Source extracts exactly as exported | `data/raw/` |
| Staging | Every row, standardized: one serial format, ISO dates, mapped statuses | `stg_*` tables |
| Clean | Duplicates removed, ship dates fixed, records matched across systems | `tickets_clean`, `stage_times`, `qms_matched`, `tracker_matched` |
| KPI | One row per repair visit, and weekly KPIs | `repairs`, `weekly_kpis`, `time_components` |
| Reference | Code mappings, SLA targets, a calendar table | `ref_*` tables, `data/reference/` |

The SQL is plain enough to run unchanged on **SQLite and PostgreSQL**. Both were tested and give identical outputs. Two design choices make that possible:
- Dates are stored as Excel serial day numbers, so subtracting two dates works the same way in both databases.
- Weeks and months come from a calendar table.

## Data sources and their problems

| Source | Rows | Problems found |
|---|---|---|
| Repair system: tickets | 4,289 | 30 duplicate tickets (unit scanned in twice), 6 ship dates before the receipt date, 8 shipped units with no ship date |
| Repair system: stage log | 23,036 | One row per step (diagnosis, parts wait, repair, test, QA, shipping) with start and end times. Used to rebuild ship dates and measure every wait |
| QMS | 4,132 | Serials in lower case, with `SN:` prefixes, spaces or dashes; 82 with no serial; 10 typos; 10 duplicate records; 20 closed while the unit is still in repair; 45 left open after shipping; 20 dispositions that conflict with the repair result |
| Parts tracker (Excel) | 2,654 | Dates typed as text in two formats; 10 spellings of two statuses; 106 rows with no serial; 77 copied rows; 30 rows never updated after parts arrived; 10 rows marked received while the unit was still waiting |

**How records are matched.** The serial number is normalized first (upper case, prefix and separators removed). A QMS or tracker row then matches the repair visit with that serial whose receipt-to-ship window contains the row's date. A unit that comes back later gets a new visit, so the serial alone is not a unique key. When a QMS record has no usable serial, the ticket number typed in QMS is used as a fallback. That recovered 63 records.

## Data quality controls

**Critical checks.** The pipeline stops if any of these fails:
- Every stage-log row belongs to a ticket.
- Every failure code is in the mapping table.
- Row counts tie out: staged tickets = clean visits + duplicates removed, and matching adds or drops no rows.
- No shipped unit has a negative TAT.
- The pieces of time add up exactly to TAT for every shipped unit.

**Exception rules.** There are 18 rules. Each flagged record gets a severity, an owner and a suggested action. The last run flagged **660 records**:

| Area | Examples |
|---|---|
| Repair system | Duplicate tickets, ship date before receipt, shipped with no ship date |
| QMS | Missing serial, no matching ticket, duplicate record, status conflicts, disposition conflicts, diagnosed unit with no QMS record |
| Parts tracker | Missing serial, no matching ticket, copied rows, stale status, received but still waiting, text in date columns |

**Reconciliation.**

| Source | In extract | Used or matched | Removed or unmatched |
|---|---|---|---|
| Repair tickets | 4,289 | 4,259 | 30 duplicates |
| QMS records | 4,132 | 4,103 | 29 unmatched |
| Parts tracker rows | 2,654 | 2,523 | 131 unmatched |

Every run adds a line to `data/output/run_log.csv` (row counts, exceptions, check status), so a sudden change in volume or errors is easy to spot.

## KPIs on the dashboard

Turnaround time, SLA compliance, throughput, backlog, backlog past SLA, idle time and idle share of TAT, NFF rate, first-pass yield, and 30-day repeat repair rate. [`docs/kpi_definitions.md`](docs/kpi_definitions.md) has exact definitions and formulas.

## How to run

```bash
pip install -r requirements.txt
python run_pipeline.py
```

- By default the data loads into SQLite (`data/repair.db`).
- To use PostgreSQL instead:
  1. Run `pip install psycopg2-binary`.
  2. Create an empty database.
  3. Add `DATABASE_URL=postgresql+psycopg2://user:password@localhost:5432/repair` to a `.env` file.
- The raw files are committed, and the numbers in this README come from them. `python src/00_generate_data.py` rebuilds the raw files, but results can differ slightly across numpy versions.

## Project structure

```
run_pipeline.py              one command for the whole pipeline
src/
  00_generate_data.py        simulated source extracts (already run; output in data/raw)
  01_extract_standardize.py  raw -> staged CSVs (serials, dates, statuses)
  02_load_sql.py             staged CSVs -> database, then runs transform.sql
  03_quality_checks.py       critical checks, exception rules, exception report, run log
  04_export_tableau.py       database -> Tableau CSV feeds
  05_root_cause.py           TAT bridge, Pareto, drill-downs, charts
  config.py                  paths, dates, database connection
  sql/schema.sql             staging and reference tables
  sql/transform.sql          clean tables and KPI tables
data/
  raw/                       source extracts (simulated)
  reference/                 code mappings, status mapping, SLA targets
  staged/                    standardized files
  output/                    exception report, TAT bridge, root-cause summary, run log
  tableau/                   dashboard feeds
docs/                        KPI definitions, data collection plan, charts
```

## Tools

Python (pandas, SQLAlchemy, matplotlib, openpyxl), SQL (SQLite, PostgreSQL), Tableau Public, Excel, Git.

---
Miras Rziyev
