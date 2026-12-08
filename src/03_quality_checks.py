"""Step 3: automated data quality controls.

Two kinds of checks:
    Critical checks   must pass or the pipeline stops (nothing downstream is refreshed).
    Exception rules   flag records for a person to fix; the pipeline keeps going.

Outputs:
    dq_exceptions table in the database
    data/output/exception_report.xlsx   summary + every flagged record, with owner and action
    data/output/run_log.csv             one line per run, for monitoring
"""

import sys
from datetime import datetime, timezone

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from config import OUTPUT, get_engine

OUTPUT.mkdir(parents=True, exist_ok=True)
SNAP = "(SELECT snapshot_day FROM ref_run_settings)"

RULES = [
    # Repair system ---------------------------------------------------------------
    ("TKT-01", "Duplicate ticket: unit scanned in twice", "High", "Repair system", "Repair system admin",
     "Void the duplicate so it stops counting as backlog",
     """SELECT ticket_id AS record_id, serial_number,
               'Second ticket for the same unit on ' || received_ts AS detail
        FROM tickets_ranked WHERE visit_rank > 1"""),
    ("TKT-02", "Ship date is before the receipt date", "Medium", "Repair system", "Repair supervisor",
     "Correct the ship date (dashboard uses the Shipping step end meanwhile)",
     """SELECT ticket_id, serial_number,
               'Shipped ' || shipped_ts || ', received ' || received_ts
        FROM stg_tickets WHERE shipped_dn < received_dn"""),
    ("TKT-03", "Status is Shipped but the ship date is blank", "Medium", "Repair system", "Repair supervisor",
     "Fill in the ship date (dashboard uses the Shipping step end meanwhile)",
     """SELECT ticket_id, serial_number, 'Status updated ' || status_updated_ts
        FROM stg_tickets WHERE current_status = 'Shipped' AND shipped_ts IS NULL"""),
    ("TKT-04", "Serial number fails the format check", "High", "Repair system", "Repair system admin",
     "Fix the serial at check-in",
     """SELECT ticket_id, serial_raw, 'Serial as entered: ' || COALESCE(serial_raw, '(blank)')
        FROM stg_tickets WHERE serial_format_ok = 0"""),
    # QMS -----------------------------------------------------------------------------
    ("QMS-01", "QMS record has no serial number", "Medium", "QMS", "Quality engineer",
     "Add the serial in QMS",
     """SELECT qms_no, serial_number,
               CASE WHEN ticket_id IS NULL THEN 'Could not be matched to a repair'
                    ELSE 'Matched through ticket reference ' || ticket_id END
        FROM qms_matched WHERE serial_number IS NULL"""),
    ("QMS-02", "QMS record matches no repair ticket", "High", "QMS", "Quality engineer",
     "Check the serial for a typo and correct it",
     """SELECT qms_no, serial_number,
               'SN as entered: ' || COALESCE(serial_raw, '(blank)') || ', opened ' || open_date
        FROM qms_matched WHERE match_method = 'No match' AND serial_number IS NOT NULL"""),
    ("QMS-03", "Duplicate QMS record for the same defect", "Medium", "QMS", "Quality engineer",
     "Cancel the duplicate record",
     """SELECT qms_no, serial_number, 'Same serial, defect and open date as an earlier record'
        FROM (SELECT q.*, ROW_NUMBER() OVER (PARTITION BY serial_number, open_day, defect_code
                                             ORDER BY qms_no) AS rn
              FROM stg_qms q WHERE serial_number IS NOT NULL) d
        WHERE rn > 1"""),
    ("QMS-04", "Closed in QMS while the unit is still in repair", "High", "QMS", "Quality engineer",
     "Reopen the QMS record",
     """SELECT q.qms_no, q.serial_number,
               'QMS closed ' || q.close_date || ', repair status ' || r.current_status
        FROM qms_matched q JOIN repairs r ON r.ticket_id = q.ticket_id
        WHERE q.qms_status = 'CLOSED' AND r.repair_state = 'Open'"""),
    ("QMS-05", "Still open in QMS 14+ days after the unit shipped", "Low", "QMS", "Quality engineer",
     "Close the QMS record",
     f"""SELECT q.qms_no, q.serial_number, 'Unit shipped ' || r.shipped_date
        FROM qms_matched q
        JOIN repairs r ON r.ticket_id = q.ticket_id
        JOIN tickets_clean t ON t.ticket_id = q.ticket_id
        WHERE q.qms_status = 'OPEN' AND r.repair_state = 'Shipped'
          AND {SNAP} - t.shipped_day > 14"""),
    ("QMS-06", "QMS disposition conflicts with the repair result", "High", "QMS", "Quality engineer",
     "Agree the result with the repair team and correct one system",
     """SELECT q.qms_no, q.serial_number,
               'QMS says ' || q.disposition || ', repair system says ' || t.failure_code
        FROM qms_matched q JOIN tickets_clean t ON t.ticket_id = q.ticket_id
        WHERE (q.disposition = 'NFF' AND t.failure_code <> 'No fault found')
           OR (q.disposition = 'REPAIR' AND t.failure_code = 'No fault found')"""),
    ("QMS-07", "Diagnosed unit has no QMS record", "Medium", "QMS", "Quality engineer",
     "Open the missing QMS record",
     """SELECT t.ticket_id, t.serial_number, 'Failure code ' || t.failure_code
        FROM tickets_clean t LEFT JOIN qms_matched q ON q.ticket_id = t.ticket_id
        WHERE t.failure_code IS NOT NULL AND q.qms_no IS NULL"""),
    # Manual parts tracker --------------------------------------------------------------
    ("TRK-01", "Tracker row has no serial number", "Medium", "Parts tracker", "Materials planner",
     "Add the serial to the row",
     """SELECT 'Row ' || tracker_row, serial_number, 'Part ' || part_no || ', requested ' || requested_date
        FROM stg_tracker WHERE serial_number IS NULL"""),
    ("TRK-02", "Tracker row matches no repair ticket", "Medium", "Parts tracker", "Materials planner",
     "Check the serial for a typo",
     """SELECT 'Row ' || tracker_row, serial_number, 'SN as entered: ' || serial_raw
        FROM tracker_matched WHERE match_method = 'No match' AND serial_number IS NOT NULL"""),
    ("TRK-03", "Duplicate tracker row", "Low", "Parts tracker", "Materials planner",
     "Delete the copied row",
     """SELECT 'Row ' || tracker_row, serial_number, 'Copy of an earlier row'
        FROM (SELECT k.*, ROW_NUMBER() OVER (
                  PARTITION BY serial_raw, part_no, requested_date, eta_date, parts_received_date,
                               status_raw, notes
                  ORDER BY tracker_row) AS rn
              FROM stg_tracker k) d
        WHERE rn > 1"""),
    ("TRK-04", "Tracker says waiting, but parts arrived 7+ days ago", "Medium", "Parts tracker",
     "Materials planner", "Update the row to Received",
     f"""SELECT 'Row ' || m.tracker_row, m.serial_number,
               'Repair system shows parts received ' || substr(s.end_ts, 1, 10)
        FROM tracker_matched m
        JOIN stg_stage_log s ON s.ticket_id = m.ticket_id AND s.step_name = 'Parts Wait'
        WHERE m.status_clean = 'WAITING' AND s.end_day < {SNAP} - 7"""),
    ("TRK-05", "Tracker says received, but the unit is still waiting", "High", "Parts tracker",
     "Materials planner", "Confirm where the part is",
     """SELECT 'Row ' || m.tracker_row, m.serial_number,
               'Tracker received ' || m.parts_received_date || ', repair system still waiting'
        FROM tracker_matched m
        JOIN stg_stage_log s ON s.ticket_id = m.ticket_id AND s.step_name = 'Parts Wait'
        WHERE m.status_clean = 'RECEIVED' AND s.end_dn IS NULL"""),
    ("TRK-06", "Date column holds text that is not a date", "Low", "Parts tracker", "Materials planner",
     "Enter a real date or leave the cell blank",
     """SELECT 'Row ' || tracker_row, serial_number, date_issue
        FROM stg_tracker WHERE date_issue IS NOT NULL"""),
    ("TRK-07", "Status is not in the mapping table", "Medium", "Parts tracker", "Data analyst",
     "Add the new status to tracker_status_map.csv",
     """SELECT 'Row ' || tracker_row, serial_number, 'Status: ' || status_raw
        FROM stg_tracker WHERE status_clean IS NULL"""),
]

CRITICAL = [
    ("Every stage-log row belongs to a ticket",
     """SELECT COUNT(*) FROM stg_stage_log s LEFT JOIN stg_tickets t ON t.ticket_id = s.ticket_id
        WHERE t.ticket_id IS NULL"""),
    ("Every failure code is in the mapping table",
     """SELECT COUNT(*) FROM stg_tickets t LEFT JOIN ref_defect_map m ON m.failure_code = t.failure_code
        WHERE t.failure_code IS NOT NULL AND m.failure_code IS NULL"""),
    ("Tickets: staged = clean visits + duplicates removed",
     """SELECT (SELECT COUNT(*) FROM stg_tickets)
             - (SELECT COUNT(*) FROM tickets_clean)
             - (SELECT COUNT(*) FROM tickets_ranked WHERE visit_rank > 1)"""),
    ("QMS: matching did not add or drop rows",
     "SELECT (SELECT COUNT(*) FROM stg_qms) - (SELECT COUNT(*) FROM qms_matched)"),
    ("Tracker: matching did not add or drop rows",
     "SELECT (SELECT COUNT(*) FROM stg_tracker) - (SELECT COUNT(*) FROM tracker_matched)"),
    ("No shipped unit has a negative turnaround time",
     "SELECT COUNT(*) FROM repairs WHERE repair_state = 'Shipped' AND tat_days < 0"),
    ("Time components add up to turnaround time for every shipped unit",
     """SELECT COUNT(*) FROM repairs r
        JOIN (SELECT ticket_id, SUM(days) AS total FROM time_components GROUP BY ticket_id) c
          ON c.ticket_id = r.ticket_id
        WHERE r.repair_state = 'Shipped' AND ABS(c.total - r.tat_days) > 0.01"""),
]

RECON = {
    "Repair tickets": (
        "SELECT COUNT(*) FROM stg_tickets",
        "SELECT COUNT(*) FROM tickets_clean",
        "SELECT COUNT(*) FROM tickets_ranked WHERE visit_rank > 1",
        "Used as repair visits", "Duplicates removed"),
    "QMS records": (
        "SELECT COUNT(*) FROM stg_qms",
        "SELECT COUNT(*) FROM qms_matched WHERE match_method <> 'No match'",
        "SELECT COUNT(*) FROM qms_matched WHERE match_method = 'No match'",
        "Matched to a repair visit", "Unmatched"),
    "Parts tracker rows": (
        "SELECT COUNT(*) FROM stg_tracker",
        "SELECT COUNT(*) FROM tracker_matched WHERE match_method <> 'No match'",
        "SELECT COUNT(*) FROM tracker_matched WHERE match_method = 'No match'",
        "Matched to a repair visit", "Unmatched"),
}


def scalar(conn, sql):
    return conn.exec_driver_sql(sql).scalar()


engine = get_engine()
started = datetime.now(timezone.utc)

with engine.connect() as conn:
    failed = []
    print("Critical checks:")
    for name, sql in CRITICAL:
        bad = scalar(conn, sql)
        print(f"  {'PASS' if bad == 0 else 'FAIL'}  {name}" + ("" if bad == 0 else f" ({bad})"))
        if bad != 0:
            failed.append(name)

    recon = []
    for source, (total_sql, used_sql, other_sql, used_label, other_label) in RECON.items():
        total, used, other = (scalar(conn, s) for s in (total_sql, used_sql, other_sql))
        recon.append({"Source": source, "Rows in extract": total, "Used or matched": used,
                      "Removed or unmatched": other, "What 'used' means": used_label,
                      "What 'removed' means": other_label, "Ties out": "Yes" if total == used + other else "NO"})

    frames, summary = [], []
    for rule_id, name, severity, source, owner, action, sql in RULES:
        df = pd.read_sql(sql, conn)
        df.columns = ["record_id", "serial_number", "detail"]
        df.insert(0, "rule_id", rule_id)
        df.insert(1, "rule_name", name)
        df.insert(2, "severity", severity)
        df.insert(3, "source_system", source)
        df.insert(4, "owner", owner)
        df["action"] = action
        frames.append(df)
        summary.append({"Rule ID": rule_id, "Rule": name, "Source": source, "Severity": severity,
                        "Records": len(df), "Owner": owner, "Action": action})

exceptions = pd.concat(frames, ignore_index=True)
summary = pd.DataFrame(summary)
recon = pd.DataFrame(recon)

with engine.begin() as conn:
    conn.exec_driver_sql("DELETE FROM dq_exceptions")
    exceptions.to_sql("dq_exceptions", conn, if_exists="append", index=False, method="multi", chunksize=500)


# Excel exception report ----------------------------------------------------------------
def style_sheet(ws, header_row, widths):
    for row in ws.iter_rows():
        for cell in row:
            cell.font = Font(name="Arial", size=10, bold=cell.row == header_row or cell.font.bold)
            cell.alignment = Alignment(vertical="top", wrap_text=False)
    for cell in ws[header_row]:
        cell.fill = PatternFill("solid", fgColor="D9D9D9")
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w


report = OUTPUT / "exception_report.xlsx"
with pd.ExcelWriter(report, engine="openpyxl") as xw:
    summary.to_excel(xw, sheet_name="Summary", index=False, startrow=3)
    recon.drop(columns=["What 'used' means", "What 'removed' means"]).to_excel(
        xw, sheet_name="Reconciliation", index=False)
    exceptions.to_excel(xw, sheet_name="Exceptions", index=False)

    ws = xw.sheets["Summary"]
    style_sheet(ws, 4, [9, 50, 15, 10, 9, 20, 66])
    ws["A1"] = "Repair data quality report"
    ws["A1"].font = Font(name="Arial", size=12, bold=True)
    ws["A2"] = (f"Run {started:%Y-%m-%d %H:%M} UTC on {engine.dialect.name}. "
                f"{len(exceptions):,} records flagged; critical checks "
                f"{'all passed' if not failed else 'FAILED: ' + '; '.join(failed)}.")
    ws["A2"].font = Font(name="Arial", size=10)
    ws.freeze_panes = "A5"

    style_sheet(xw.sheets["Reconciliation"], 1, [20, 16, 16, 20, 10])

    ws = xw.sheets["Exceptions"]
    style_sheet(ws, 1, [9, 46, 10, 15, 20, 14, 13, 60, 58])
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

# Run log (one line per run) --------------------------------------------------------------
log_path = OUTPUT / "run_log.csv"
entry = pd.DataFrame([{
    "run_at_utc": f"{started:%Y-%m-%d %H:%M:%S}", "database": engine.dialect.name,
    "tickets_in": int(recon.loc[0, "Rows in extract"]), "repair_visits": int(recon.loc[0, "Used or matched"]),
    "qms_in": int(recon.loc[1, "Rows in extract"]), "tracker_in": int(recon.loc[2, "Rows in extract"]),
    "exceptions": len(exceptions), "high_severity": int((exceptions["severity"] == "High").sum()),
    "critical_checks": "passed" if not failed else "failed",
}])
entry.to_csv(log_path, mode="a", header=not log_path.exists(), index=False)

print("\nReconciliation:")
print(recon[["Source", "Rows in extract", "Used or matched", "Removed or unmatched", "Ties out"]]
      .to_string(index=False))
print("\nExceptions by rule:")
print(summary[["Rule ID", "Severity", "Records", "Rule"]].to_string(index=False))
print(f"\n{len(exceptions):,} records flagged. Report: {report.relative_to(OUTPUT.parents[1])}")

if failed:
    sys.exit("Critical check failed, pipeline stopped: " + "; ".join(failed))
