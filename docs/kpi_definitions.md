# KPI definitions

Every number on the dashboard comes from the `repairs` and `weekly_kpis` tables (`src/sql/transform.sql`).
A **repair visit** is one stay of one unit in the repair center: from check-in to shipment. If a unit comes back, its return is a new visit.

| KPI | Definition | Formula | Counted when | Target |
|---|---|---|---|---|
| Turnaround time (TAT) | Days from check-in to shipment | ship time - receipt time | Week the unit shipped | 14 days or less |
| SLA compliance | Share of shipped units that met the SLA | units with TAT <= 14 / units shipped | Ship week | Higher is better |
| Throughput | Units completed | count of units shipped | Ship week | At least the receipts, or the backlog grows |
| Units received | Units checked in | count of receipts | Receipt week | (demand, not a target) |
| Backlog (WIP) | Units in the building | received by week end and not shipped by week end | End of each week | Stable or falling |
| Backlog past SLA | Open units already older than the SLA | open units with age > 14 days at week end | End of each week | Close to zero |
| Idle time | Days a unit waited with nobody working on it | queue time between steps + parts wait | Ship week | Lower is better |
| Idle share of TAT | How much of TAT is waiting | total idle days / total TAT days | Ship week | Lower is better |
| NFF rate | Share of units where no fault was found | units with failure code "No fault found" / units shipped | Ship week | Lower is better |
| First-pass yield | Share of units that passed their first test | units with no failed test / units shipped | Ship week | Higher is better |
| 30-day repeat rate | Share of receipts that are a return within 30 days of a previous shipment | returns within 30 days / units received | Receipt week | Lower is better |
| Open unit age | Days an open unit has been in the building | extract time - receipt time | Extract date | Under 14 days |

## Choices behind the definitions

- **TAT is measured on shipped units, by ship week.** A unit's TAT is only known once it ships. Slow units still open would make recent weeks look better than they are, so the dashboard also shows open unit age and backlog past SLA.
- **Average and median.** TAT has a long right tail (a few units wait weeks for parts), so the mean sits above the median. The dashboard shows the average because the SLA bridge adds up in averages, and reports the median next to it.
- **Time pieces add up to TAT.** Each shipped unit's TAT is split into queue time before each step, time in each step, and parts wait. The pieces add up exactly to TAT, and that is checked on every run. This is what makes the TAT bridge possible.
- **SLA targets live in a table** (`data/reference/sla_targets.csv`). A target can change by product family without touching code.
- **Duplicates are removed before counting.** A unit scanned in twice would otherwise count twice in receipts and stay in the backlog forever.
