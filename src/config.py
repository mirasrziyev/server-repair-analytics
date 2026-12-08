"""Shared paths and settings for the pipeline."""

import os
from pathlib import Path

from sqlalchemy import create_engine

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
REFERENCE = ROOT / "data" / "reference"
STAGED = ROOT / "data" / "staged"
OUTPUT = ROOT / "data" / "output"
TABLEAU = ROOT / "data" / "tableau"
SQL = ROOT / "src" / "sql"
IMAGES = ROOT / "docs" / "images"

SNAPSHOT = "2026-11-29 23:59"       # extract date of the source files
REPORT_START = "2026-01-05"         # first Monday shown in the weekly KPIs
REPORT_END = "2026-11-29"           # last Sunday shown in the weekly KPIs

# Periods compared in the root-cause analysis (by ship date)
BASELINE = ("2026-01-01", "2026-05-31", "Baseline (Jan to May)")
RECENT = ("2026-09-01", "2026-11-29", "Recent (Sep to Nov)")


def period_of(dates):
    """Label each ship date (ISO text) with its comparison period."""
    import pandas as pd
    label = pd.Series("Other", index=dates.index)
    for start, end, name in (BASELINE, RECENT):
        label[(dates >= start) & (dates <= end)] = name
    return label

# SQLite by default. To use PostgreSQL, put a line like this in .env:
# DATABASE_URL=postgresql+psycopg2://user:password@localhost:5432/repair
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{ROOT / 'data' / 'repair.db'}")


def get_engine():
    return create_engine(DATABASE_URL)


def run_sql_file(conn, path):
    """Run every statement in a .sql file (statements end with a semicolon)."""
    text = Path(path).read_text(encoding="utf-8")
    lines = [ln for ln in text.splitlines() if not ln.strip().startswith("--")]
    for stmt in "\n".join(lines).split(";"):
        if stmt.strip():
            conn.exec_driver_sql(stmt)
