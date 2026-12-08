"""Step 4: export the dashboard feeds for Tableau.

Tableau reads these CSV files. Re-running the pipeline overwrites them,
and a refresh in Tableau picks up the new numbers.
Output: data/tableau/*.csv
"""

import pandas as pd

from config import REPORT_START, TABLEAU, get_engine, period_of

TABLEAU.mkdir(parents=True, exist_ok=True)
EXCEL_EPOCH = pd.Timestamp("1899-12-30")

QUERIES = {
    "repairs": f"""
        SELECT * FROM repairs
        WHERE repair_state = 'Open' OR shipped_date >= '{REPORT_START}'
        ORDER BY ticket_id""",
    "time_components": f"""
        SELECT c.ticket_id, r.product_family, r.shipped_date, r.shipped_week, r.shipped_month,
               c.component, c.time_type,
               CASE WHEN c.component = 'Parts wait' THEN 'Parts wait: ' || r.part_no
                    ELSE c.component END AS delay_reason,
               CASE WHEN c.component = 'Parts wait' AND r.part_no = 'PSU-3000W' THEN 'Parts wait: PSU-3000W'
                    WHEN c.component = 'Parts wait' THEN 'Parts wait: other parts'
                    WHEN c.component = 'Queue before Test' THEN 'Queue before Test'
                    WHEN c.component = 'Test' THEN 'Test run time'
                    WHEN c.component LIKE 'Queue before%' THEN 'Other queues'
                    ELSE 'Hands-on work' END AS bridge_group,
               c.days
        FROM time_components c
        JOIN repairs r ON r.ticket_id = c.ticket_id
        WHERE r.repair_state = 'Shipped' AND r.shipped_date >= '{REPORT_START}'
        ORDER BY c.ticket_id, c.step_seq, c.time_type DESC""",
    "weekly_kpis": "SELECT * FROM weekly_kpis",
    "dq_exceptions": "SELECT * FROM dq_exceptions",
    "test_station_log": """
        SELECT ticket_id, station, start_dn, result
        FROM stage_times WHERE step_name = 'Test'""",
}

engine = get_engine()
with engine.connect() as conn:
    frames = {name: pd.read_sql(sql, conn) for name, sql in QUERIES.items()}

repairs = frames["repairs"]
for col in ["sla_met", "first_pass"]:          # 1/0 flags, blank while the unit is open
    repairs[col] = repairs[col].astype("Int64")
repairs["period"] = period_of(repairs["shipped_date"].fillna(""))
frames["time_components"]["period"] = period_of(frames["time_components"]["shipped_date"])

# Tests started per station per week (shows when a test station stopped running)
tests = frames.pop("test_station_log")
start = EXCEL_EPOCH + pd.to_timedelta(tests["start_dn"], unit="D")
tests["week_start"] = (start.dt.normalize() - pd.to_timedelta(start.dt.weekday, unit="D")).dt.strftime("%Y-%m-%d")
frames["test_station_weekly"] = (
    tests[tests["week_start"] >= REPORT_START]
    .groupby(["week_start", "station"]).size().rename("tests_started").reset_index())

for name, df in frames.items():
    df.round(3).to_csv(TABLEAU / f"{name}.csv", index=False)
    print(f"  {name + '.csv':<26} {len(df):>7,} rows")
