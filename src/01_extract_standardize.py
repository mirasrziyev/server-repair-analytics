"""Step 1: read the raw extracts and standardize them.

Each source keeps every row, problems included, so the quality checks in
step 3 can find and report them. This step only makes the sources comparable:
    - snake_case column names
    - one serial number format (upper case, no "SN:" prefix, no spaces or dashes)
    - every date parsed to ISO text, plus an Excel serial day number
    - tracker statuses mapped to WAITING / RECEIVED
Output: data/staged/*.csv
"""

import numpy as np
import pandas as pd

from config import RAW, REFERENCE, REPORT_END, REPORT_START, SNAPSHOT, STAGED

STAGED.mkdir(parents=True, exist_ok=True)
EXCEL_EPOCH = pd.Timestamp("1899-12-30")


def excel_serial(ts):
    """Days since 1899-12-30, the same number Excel stores for a date."""
    return (ts - EXCEL_EPOCH) / pd.Timedelta(days=1)


def serial_cols(ts):
    """Excel serial (rounded to about one second) and the whole day number."""
    return excel_serial(ts).round(5), day_num(ts)


def day_num(ts):
    return np.floor(excel_serial(ts)).astype("Int64")


def clean_serial(raw):
    s = (raw.astype("string").str.upper()
         .str.replace(r"^\s*SN[:\-\s]*", "", regex=True)
         .str.replace(r"[\s\-]", "", regex=True))
    return s.where(s.str.len() > 0)


def serial_format_ok(serial):
    return serial.str.fullmatch(r"[GCSR]26\d{7}").fillna(False).astype(int)


def iso(ts, with_time=False):
    return ts.dt.strftime("%Y-%m-%d %H:%M" if with_time else "%Y-%m-%d")


# Repair system: tickets --------------------------------------------------------
t = pd.read_csv(RAW / "repair_tickets.csv", dtype=str)
t.columns = ["ticket_id", "serial_raw", "product_family", "model", "received_ts", "failure_code",
             "repair_action", "part_replaced", "current_status", "status_updated_ts", "shipped_ts"]
t["serial_number"] = clean_serial(t["serial_raw"])
t["serial_format_ok"] = serial_format_ok(t["serial_number"])
received = pd.to_datetime(t["received_ts"], format="%Y-%m-%d %H:%M")
shipped = pd.to_datetime(t["shipped_ts"], format="%Y-%m-%d %H:%M")
t["received_dn"], t["received_day"] = serial_cols(received)
t["shipped_dn"], t["shipped_day"] = serial_cols(shipped)
t.to_csv(STAGED / "stg_tickets.csv", index=False)

# Repair system: stage log ------------------------------------------------------
s = pd.read_csv(RAW / "repair_stage_log.csv", dtype=str)
s.columns = ["ticket_id", "step_seq", "step_name", "start_ts", "end_ts", "station", "result"]
s["step_seq"] = s["step_seq"].astype(int)
start = pd.to_datetime(s["start_ts"], format="%Y-%m-%d %H:%M")
end = pd.to_datetime(s["end_ts"], format="%Y-%m-%d %H:%M")
s["start_dn"] = serial_cols(start)[0]
s["end_dn"], s["end_day"] = serial_cols(end)
s.to_csv(STAGED / "stg_stage_log.csv", index=False)

# QMS -------------------------------------------------------------------------------
q = pd.read_csv(RAW / "qms_records.csv", dtype=str)
q.columns = ["qms_no", "serial_raw", "defect_code", "disposition", "qms_status",
             "open_date", "close_date", "ref_ticket"]
q["serial_number"] = clean_serial(q["serial_raw"])
q["serial_format_ok"] = serial_format_ok(q["serial_number"])
opened = pd.to_datetime(q["open_date"], format="%m/%d/%Y")
closed = pd.to_datetime(q["close_date"], format="%m/%d/%Y")
q["open_date"], q["open_day"] = iso(opened), day_num(opened)
q["close_date"], q["close_day"] = iso(closed), day_num(closed)
q.to_csv(STAGED / "stg_qms.csv", index=False)

# Manual parts tracker (Excel) ------------------------------------------------------
k = pd.read_excel(RAW / "parts_tracker.xlsx", sheet_name="Parts Waiting", dtype=object)
k.columns = ["serial_raw", "part_no", "qty", "requested_date", "eta_date", "parts_received_date",
             "status_raw", "notes"]
k.insert(0, "tracker_row", k.index + 2)           # row number in the Excel sheet
k["serial_number"] = clean_serial(k["serial_raw"])
k["serial_format_ok"] = serial_format_ok(k["serial_number"])

issues = pd.Series("", index=k.index)
for col in ["requested_date", "eta_date", "parts_received_date"]:
    raw = k[col]
    parsed = pd.to_datetime(raw, format="mixed", errors="coerce")
    bad = raw.notna() & parsed.isna()
    issues.loc[bad] = issues[bad] + col + "='" + raw[bad].astype(str) + "' "
    k[col] = iso(parsed)
    k[col.replace("_date", "_day")] = day_num(parsed)
k["date_issue"] = issues.str.strip().replace("", None)

status_map = pd.read_csv(REFERENCE / "tracker_status_map.csv")
k["status_key"] = k["status_raw"].astype("string").str.strip().str.lower()
k = k.merge(status_map, left_on="status_key", right_on="status_raw", how="left", suffixes=("", "_map"))
k = k.drop(columns=["status_key", "status_raw_map"])
k.to_csv(STAGED / "stg_tracker.csv", index=False)

# Calendar (date dimension) and run settings ------------------------------------------
days = pd.date_range("2025-10-01", "2026-12-31", freq="D")
cal = pd.DataFrame({
    "day_num": day_num(pd.Series(days)),
    "cal_date": days.strftime("%Y-%m-%d"),
    "week_start": (days - pd.to_timedelta(days.weekday, unit="D")).strftime("%Y-%m-%d"),
    "month_start": days.to_period("M").start_time.strftime("%Y-%m-%d"),
    "in_report_window": ((days >= REPORT_START) & (days <= REPORT_END)).astype(int),
})
cal.to_csv(STAGED / "ref_calendar.csv", index=False)

snap = pd.Timestamp(SNAPSHOT)
pd.DataFrame([{"snapshot_ts": SNAPSHOT, "snapshot_dn": round(excel_serial(snap), 5),
               "snapshot_day": int(np.floor(excel_serial(snap))),
               "report_start": REPORT_START, "report_end": REPORT_END}]
             ).to_csv(STAGED / "ref_run_settings.csv", index=False)

print(f"Staged: {len(t):,} tickets, {len(s):,} stage rows, {len(q):,} QMS rows, "
      f"{len(k):,} tracker rows ({int(k['date_issue'].notna().sum())} with date issues, "
      f"{int(k['status_clean'].isna().sum())} unmapped statuses)")
