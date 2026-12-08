"""Step 2: load the staged files into the database and build the clean tables.

SQLite by default (data/repair.db). Set DATABASE_URL in .env to load into
PostgreSQL instead; the same schema.sql and transform.sql run on both.
"""

import pandas as pd

from config import REFERENCE, SQL, STAGED, get_engine, run_sql_file

TABLES = {
    "stg_tickets": STAGED / "stg_tickets.csv",
    "stg_stage_log": STAGED / "stg_stage_log.csv",
    "stg_qms": STAGED / "stg_qms.csv",
    "stg_tracker": STAGED / "stg_tracker.csv",
    "ref_calendar": STAGED / "ref_calendar.csv",
    "ref_run_settings": STAGED / "ref_run_settings.csv",
    "ref_defect_map": REFERENCE / "defect_code_map.csv",
    "ref_tracker_status": REFERENCE / "tracker_status_map.csv",
    "ref_sla_targets": REFERENCE / "sla_targets.csv",
}
TEXT_COLS = {"ticket_id", "ref_ticket", "qms_no"}

engine = get_engine()
with engine.begin() as conn:
    run_sql_file(conn, SQL / "schema.sql")
    for table, path in TABLES.items():
        df = pd.read_csv(path, dtype={c: str for c in TEXT_COLS})
        df.to_sql(table, conn, if_exists="append", index=False, method="multi", chunksize=500)
        print(f"  {table:<20} {len(df):>6,} rows")
    run_sql_file(conn, SQL / "transform.sql")

with engine.connect() as conn:
    n = conn.exec_driver_sql("SELECT COUNT(*) FROM repairs").scalar()
print(f"Loaded into {engine.dialect.name}; the repairs table has {n:,} repair visits")
