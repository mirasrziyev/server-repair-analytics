# How the data would be collected if it did not exist yet

This analysis needs a timestamp every time a unit moves between steps. Many repair areas do not record that: status lives in people's heads, whiteboards and personal spreadsheets. This is how I would set up collection from nothing.

## 1. Map the process with the people who run it

Walk the repair area with a technician, a test engineer, QA and the materials planner. Write down every step, every place a unit waits, and every handoff. The map below is the result used in this project:

```mermaid
flowchart LR
    R[Check-in<br/>serial scanned] --> D[Diagnosis]
    D -->|fault found, part not in stock| P[Parts wait]
    D -->|fault found, part in stock| F[Repair]
    P --> F
    D -->|no fault found| T
    F --> T[Test / burn-in]
    T -->|fail| F
    T -->|pass| Q[QA]
    Q --> S[Pack and ship]
```

Each arrow is a place a unit can sit idle, so each one needs a start and an end time.

## 2. Decide what to capture at each step

| Step | Event to capture | Who records it | Fields |
|---|---|---|---|
| Check-in | Unit received | Receiving clerk | serial (scanned), product, model, time |
| Diagnosis | Start, end | Debug technician | serial, station, failure code (from a fixed list), time |
| Parts wait | Part requested, part received | Materials planner | serial, part number, quantity, time, reason for delay (fixed list) |
| Repair | Start, end | Repair technician | serial, station, action, part replaced, time |
| Test | Start, end, result | Test engineer | serial, test station, pass/fail, time |
| QA | Start, end, result | QA inspector | serial, result, time |
| Ship | Shipped | Shipping | serial, time |

## 3. Build validation into collection

Prevention is cheaper than cleanup:
- The serial is **scanned, never typed**, and must match the format, e.g. `G26` + 7 digits.
- Failure codes, delay reasons and statuses come from **drop-down lists**, not free text.
- Timestamps are **automatic**.
- An end time is never earlier than the start time.
- A unit cannot start a step until it has finished the previous one.

## 4. Pilot, compare, then scale

1. Pilot on one product line for two weeks.
2. Every day, compare the captured counts with a manual count of units on the floor, and fix gaps (missed scans, wrong codes) with the team.
3. Once the two counts agree, roll out to all lines and retire the manual trackers.

## 5. Stakeholders

| Who | Why they matter |
|---|---|
| Repair supervisor | Owns TAT and SLA; main user of the dashboard |
| Technicians, test engineers, QA | Record the events; collection only works if it adds little effort to their day |
| Materials planner | Owns parts waits and the reasons behind them |
| Quality engineer | Owns QMS records and failure analysis |
| IT or system admin | Sets up scan points, required fields and the data feed |
