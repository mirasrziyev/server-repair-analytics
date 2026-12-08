"""Generate simulated source extracts for a server repair center.

All data is simulated. Nothing here comes from a real company.
The script is seeded, and its output is committed in data/raw, so the
pipeline does not need to run it again.

Writes four files that mimic three source systems:
    repair_tickets.csv, repair_stage_log.csv   repair tracking system
    qms_records.csv                             quality management system (QMS)
    parts_tracker.xlsx                          planner's manual Excel tracker

The extracts contain the problems real extracts have: duplicate tickets,
missing and badly formatted serial numbers, conflicting statuses,
mixed date formats and typos.
"""

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
RAW.mkdir(parents=True, exist_ok=True)

rng = np.random.default_rng(42)

EXTRACT_START = pd.Timestamp("2025-11-03")      # first receipt in the extract
SNAPSHOT = pd.Timestamp("2026-11-29 23:59")     # extract date
VOLUME_UP = pd.Timestamp("2026-07-06")          # receipts rise about 6%
PSU_SHORTAGE = pd.Timestamp("2026-06-29")       # PSU-3000W supply problem starts
TEST_CUT = pd.Timestamp("2026-08-03")           # test station TS-03 stops running

FAMILIES = {
    "GPU Server": (0.35, ["GX-8U-A", "GX-8U-B"], "G"),
    "Compute Node": (0.35, ["CN-1U-A", "CN-2U-B"], "C"),
    "Storage Server": (0.18, ["ST-2U-A", "ST-4U-B"], "S"),
    "Server Cabinet": (0.12, ["RK-42U-A", "RK-48U-B"], "R"),
}

CODES = ["PSU failure", "GPU fault", "Memory error", "NIC link down", "BMC unresponsive",
         "Fan failure", "Drive failure", "Cabling issue", "No fault found"]
CODE_MIX = {
    "GPU Server":     [0.28, 0.22, 0.10, 0.08, 0.06, 0.06, 0.03, 0.04, 0.13],
    "Compute Node":   [0.22, 0.00, 0.20, 0.12, 0.10, 0.07, 0.05, 0.05, 0.19],
    "Storage Server": [0.20, 0.00, 0.10, 0.08, 0.07, 0.06, 0.30, 0.04, 0.15],
    "Server Cabinet": [0.30, 0.00, 0.00, 0.10, 0.05, 0.15, 0.00, 0.28, 0.12],
}
PART = {"PSU failure": "PSU-3000W", "GPU fault": "GPU-BRD-H", "Memory error": "DIMM-64G",
        "NIC link down": "NIC-400G", "BMC unresponsive": "MB-X13", "Fan failure": "FAN-80",
        "Drive failure": "SSD-7T6", "Cabling issue": "CBL-KIT", "No fault found": None}
ACTION = {"PSU failure": "Replace PSU", "GPU fault": "Replace GPU board",
          "Memory error": "Replace DIMM", "NIC link down": "Replace NIC",
          "BMC unresponsive": "Replace mainboard", "Fan failure": "Replace fan module",
          "Drive failure": "Replace drive", "Cabling issue": "Replace cable kit",
          "No fault found": "No action (NFF)"}
QMS_CODE = {"PSU failure": "D-PWR-01", "GPU fault": "D-GPU-02", "Memory error": "D-MEM-03",
            "NIC link down": "D-NET-04", "BMC unresponsive": "D-BMC-05", "Fan failure": "D-THM-06",
            "Drive failure": "D-STO-07", "Cabling issue": "D-CBL-08", "No fault found": "D-NFF-00"}

STAGE_NAME = {"DIAG": "Diagnosis", "PARTS": "Parts Wait", "REPAIR": "Repair",
              "TEST": "Test", "QA": "QA", "SHIP": "Shipping"}


def hours(median, sigma):
    """Lognormal duration in hours: most values near the median, a long right tail."""
    return pd.Timedelta(hours=float(median * np.exp(sigma * rng.standard_normal())))


def new_serial(prefix, used):
    while True:
        s = f"{prefix}26{rng.integers(0, 10**7):07d}"
        if s not in used:
            used.add(s)
            return s


def simulate(received, family, code):
    """Walk one unit through the repair flow. Returns a list of stage dicts."""
    stages, t = [], received

    def run(stage, q_med, q_sig, d_med, d_sig, station=None):
        nonlocal t
        start = t + hours(q_med, q_sig)
        end = start + hours(d_med, d_sig)
        stages.append({"stage": stage, "start": start, "end": end, "station": station, "result": None})
        t = end
        return stages[-1]

    nff = code == "No fault found"
    run("DIAG", 30, 0.6, 30 if nff else 20, 0.5, f"DBG-0{rng.integers(1, 5)}")

    def test_queue():
        return (115, 0.5) if t >= TEST_CUT else (36, 0.5)

    def run_test():
        q = test_queue()
        start_guess = t + hours(*q)
        stations = ["TS-01", "TS-02"] if start_guess >= TEST_CUT else ["TS-01", "TS-02", "TS-03"]
        stage = {"stage": "TEST", "start": start_guess, "end": start_guess + hours(52, 0.2),
                 "station": str(rng.choice(stations)), "result": "PASS"}
        stages.append(stage)
        return stage

    if not nff:
        part = PART[code]
        if part == "CBL-KIT":
            wait_p = 0.30
        elif part == "PSU-3000W" and t >= PSU_SHORTAGE:
            wait_p = 0.95
        else:
            wait_p = 0.72
        if rng.random() < wait_p:
            shortage = part == "PSU-3000W" and t >= PSU_SHORTAGE
            run("PARTS", 2, 0.5, 400 if shortage else 90, 0.45 if shortage else 0.6)
        run("REPAIR", 10, 0.6, 14, 0.5, f"RPR-0{rng.integers(1, 7)}")

    first = run_test()
    t = first["end"]
    if not nff and rng.random() < 0.07:
        first["result"] = "FAIL"
        run("REPAIR", 6, 0.6, 10, 0.5, f"RPR-0{rng.integers(1, 7)}")
        second = run_test()
        t = second["end"]

    run("QA", 8, 0.6, 4, 0.5, "QA-01")
    run("SHIP", 20, 0.6, 3, 0.4, "SHP-01")
    return stages


def status_at_snapshot(stages):
    """Repair system status at the extract date, plus the time of the last change."""
    for st in stages:
        name = STAGE_NAME[st["stage"]]
        if st["start"] > SNAPSHOT:
            label = "Awaiting Parts" if st["stage"] == "PARTS" else f"Awaiting {name}"
            return label, None
        if st["end"] > SNAPSHOT:
            label = "Awaiting Parts" if st["stage"] == "PARTS" else f"In {name}"
            return label, st["start"]
    return "Shipped", stages[-1]["end"]


# 1. Receipts ---------------------------------------------------------------
units, used = [], set()
for day in pd.date_range(EXTRACT_START, SNAPSHOT.normalize(), freq="D"):
    if day.weekday() == 6:
        continue
    lam = 13 if day.weekday() < 5 else 4
    if day >= VOLUME_UP:
        lam *= 1.06
    for _ in range(rng.poisson(lam)):
        fam = str(rng.choice(list(FAMILIES), p=[v[0] for v in FAMILIES.values()]))
        units.append({
            "received": day + pd.Timedelta(minutes=int(rng.integers(7 * 60, 19 * 60))),
            "family": fam,
            "model": str(rng.choice(FAMILIES[fam][1])),
            "serial": new_serial(FAMILIES[fam][2], used),
        })

tickets = []
for u in units:
    code = str(rng.choice(CODES, p=CODE_MIX[u["family"]]))
    tickets.append({**u, "code": code, "stages": simulate(u["received"], u["family"], code), "kind": "normal"})

# 2. Repeat returns: a shipped unit comes back with a new ticket --------------
for tk in list(tickets):
    ship = tk["stages"][-1]["end"]
    if ship > SNAPSHOT:
        continue
    p = 0.08 if tk["code"] == "No fault found" else 0.04
    if rng.random() < p:
        back = ship + pd.Timedelta(days=float(rng.uniform(3, 75)))
        if back > SNAPSHOT:
            continue
        code = tk["code"] if rng.random() < 0.5 else str(rng.choice(CODES, p=CODE_MIX[tk["family"]]))
        tickets.append({"received": back, "family": tk["family"], "model": tk["model"],
                        "serial": tk["serial"], "code": code,
                        "stages": simulate(back, tk["family"], code), "kind": "normal"})

# Drop stages that start after the extract date; open stages lose their end time
for tk in tickets:
    tk["status"], tk["status_ts"] = status_at_snapshot(tk["stages"])
    kept = []
    for st in tk["stages"]:
        if st["start"] > SNAPSHOT:
            break
        if st["end"] > SNAPSHOT:
            st = {**st, "end": pd.NaT, "result": None}
        kept.append(st)
    tk["stages"] = kept
    if tk["status_ts"] is None:
        tk["status_ts"] = kept[-1]["end"] if kept else tk["received"]

# 3. Ghost tickets: a unit scanned in twice gets a second ticket nobody works -
window = [tk for tk in tickets if tk["received"] >= pd.Timestamp("2026-01-05")]
for i in rng.choice(len(window), size=30, replace=False):
    tk = window[int(i)]
    tickets.append({"received": tk["received"] + pd.Timedelta(minutes=int(rng.integers(2, 20))),
                    "family": tk["family"], "model": tk["model"], "serial": tk["serial"],
                    "code": None, "stages": [], "kind": "ghost",
                    "status": "Awaiting Diagnosis", "status_ts": None})

tickets.sort(key=lambda tk: tk["received"])
for i, tk in enumerate(tickets, start=1):
    tk["ticket_id"] = f"RT{100000 + i}"
    if tk["status_ts"] is None:
        tk["status_ts"] = tk["received"]


def fmt(ts):
    return "" if ts is None or pd.isna(ts) else ts.strftime("%Y-%m-%d %H:%M")


# 4. Repair system extract ----------------------------------------------------
rows, log = [], []
for tk in tickets:
    ship = tk["stages"][-1]["end"] if tk["status"] == "Shipped" else None
    diagnosed = tk["code"] is not None and tk["stages"] and pd.notna(tk["stages"][0]["end"])
    replaced = PART[tk["code"]] if diagnosed and tk["code"] != "No fault found" and any(
        s["stage"] == "REPAIR" and pd.notna(s["end"]) for s in tk["stages"]) else None
    rows.append({
        "Ticket ID": tk["ticket_id"], "Serial Number": tk["serial"],
        "Product Family": tk["family"], "Model": tk["model"],
        "Received Date": fmt(tk["received"]),
        "Failure Code": tk["code"] if diagnosed else "",
        "Repair Action": ACTION[tk["code"]] if replaced or (diagnosed and tk["code"] == "No fault found") else "",
        "Part Replaced": replaced or "",
        "Current Status": tk["status"], "Status Updated": fmt(tk["status_ts"]),
        "Shipped Date": fmt(ship),
    })
    for seq, st in enumerate(tk["stages"], start=1):
        log.append({"Ticket ID": tk["ticket_id"], "Step Seq": seq, "Step Name": STAGE_NAME[st["stage"]],
                    "Start Time": fmt(st["start"]), "End Time": fmt(st["end"]),
                    "Station": st["station"] or "", "Result": st["result"] or ""})

tix = pd.DataFrame(rows)
stage_log = pd.DataFrame(log)

shipped_2026 = tix.index[(tix["Current Status"] == "Shipped")
                         & tix["Received Date"].str.startswith("2026")
                         & (tix["Received Date"] < "2026-11")].to_numpy()
pick = rng.choice(shipped_2026, size=14, replace=False)
for i in pick[:6]:      # year typed wrong: ship date lands before the receipt
    tix.loc[i, "Shipped Date"] = tix.loc[i, "Shipped Date"].replace("2026-", "2025-", 1)
for i in pick[6:]:      # status says Shipped, ship date never filled in
    tix.loc[i, "Shipped Date"] = ""

tix.to_csv(RAW / "repair_tickets.csv", index=False)
stage_log.to_csv(RAW / "repair_stage_log.csv", index=False)

# 5. QMS extract ----------------------------------------------------------------
def mmddyyyy(ts):
    return "" if ts is None or pd.isna(ts) else ts.strftime("%m/%d/%Y")


def messy_serial(s):
    r = rng.random()
    if r < 0.15:
        return s.lower()
    if r < 0.23:
        return "SN:" + s
    if r < 0.28:
        return f" {s} "
    if r < 0.31:
        return f"{s[:3]}-{s[3:]}"
    return s


qms = []
for tk in tickets:
    if tk["kind"] == "ghost" or not tk["stages"] or pd.isna(tk["stages"][0]["end"]):
        continue
    if rng.random() < 0.03:     # no QMS record was ever opened
        continue
    opened = tk["stages"][0]["end"]
    ship = tk["stages"][-1]["end"] if tk["status"] == "Shipped" else None
    closed = None
    if ship is not None:
        c = ship + pd.Timedelta(days=float(rng.uniform(0, 3)))
        closed = c if c <= SNAPSHOT else None
    qms.append({"serial": tk["serial"], "code": tk["code"], "opened": opened, "closed": closed,
                "ticket_id": tk["ticket_id"], "ship": ship})

qdf = pd.DataFrame(qms).sort_values("opened").reset_index(drop=True)
qdf["QMS_No"] = [f"Q{o:%y}-{i:05d}" for i, o in enumerate(qdf["opened"], start=1)]
qdf["SN"] = [messy_serial(s) for s in qdf["serial"]]
qdf["Defect_Code"] = qdf["code"].map(QMS_CODE)
qdf["Disposition"] = np.where(qdf["code"] == "No fault found", "NFF", "REPAIR")
qdf["QMS_Status"] = np.where(qdf["closed"].notna(), "CLOSED", "OPEN")
qdf["Open_Date"] = qdf["opened"].map(mmddyyyy)
qdf["Close_Date"] = qdf["closed"].map(mmddyyyy)
qdf["Ref_Ticket"] = np.where(rng.random(len(qdf)) < 0.70, qdf["ticket_id"], "")

idx = rng.permutation(len(qdf))
cursor = 0


def take(n, mask=None):
    """Pick n rows not used by an earlier planted problem."""
    global cursor
    out = []
    while len(out) < n and cursor < len(idx):
        i = idx[cursor]
        cursor += 1
        if mask is None or mask[i]:
            out.append(i)
    return out


for i in take(int(len(qdf) * 0.02)):                     # serial left blank
    qdf.loc[i, "SN"] = ""
for i in take(10):                                        # serial typed wrong
    s = qdf.loc[i, "serial"]
    qdf.loc[i, "SN"] = s[:-2] + s[-1] + s[-2] if s[-1] != s[-2] else s[:-1] + str((int(s[-1]) + 1) % 10)
    qdf.loc[i, "Ref_Ticket"] = ""
open_mask = qdf["ship"].isna().to_numpy()
for i in take(20, open_mask):                             # closed in QMS, unit still in repair
    qdf.loc[i, ["QMS_Status", "Close_Date"]] = ["CLOSED", mmddyyyy(qdf.loc[i, "opened"] + pd.Timedelta(days=2))]
old_ship = (qdf["ship"].notna() & (qdf["ship"] < SNAPSHOT - pd.Timedelta(days=30))).to_numpy()
for i in take(45, old_ship):                              # never closed after the unit shipped
    qdf.loc[i, ["QMS_Status", "Close_Date"]] = ["OPEN", ""]
rep = (qdf["code"] != "No fault found").to_numpy()
nff = ~rep
for i in take(12, rep):                                   # QMS says NFF, repair replaced a part
    qdf.loc[i, ["Disposition", "Defect_Code"]] = ["NFF", "D-NFF-00"]
for i in take(8, nff):                                    # QMS says repair, repair found nothing
    qdf.loc[i, "Disposition"] = "REPAIR"
dups = qdf.loc[take(10)].copy()                           # same defect logged twice
dups["QMS_No"] = [f"Q{o:%y}-{9000 + k:05d}" for k, o in enumerate(dups["opened"])]
qdf = pd.concat([qdf, dups]).sort_values("opened", kind="stable")

qdf[["QMS_No", "SN", "Defect_Code", "Disposition", "QMS_Status", "Open_Date", "Close_Date",
     "Ref_Ticket"]].to_csv(RAW / "qms_records.csv", index=False)

# 6. Manual parts tracker (Excel) -------------------------------------------------
WAITING = ["Waiting", "waiting parts", "WAITING ON PARTS", "Backorder", "back order", "Ordered"]
RECEIVED = ["Received", "rcvd", "RECEIVED", "Closed", "recieved"]
SHORT_NOTES = ["Supplier backorder", "Allocated to production line", "Expedite requested",
               "No stock, supplier backorder", "Production has priority on PSU"]
NORMAL_NOTES = ["", "", "", "Ordered", "Local stock low", "Ordered from hub"]


def excel_or_text(ts):
    """Most cells hold real Excel dates; some were typed in as text."""
    if ts is None or pd.isna(ts):
        return None
    r = rng.random()
    if r < 0.12:
        return f"{ts.month}/{ts.day}/{ts.year}"
    if r < 0.18:
        return ts.strftime("%Y-%m-%d")
    return ts.normalize().to_pydatetime().date()


trk = []
for tk in tickets:
    for st in tk["stages"]:
        if st["stage"] != "PARTS":
            continue
        part = PART[tk["code"]]
        shortage = part == "PSU-3000W" and st["start"] >= PSU_SHORTAGE
        got = st["end"] if pd.notna(st["end"]) else None
        trk.append({
            "serial": tk["serial"], "part": part, "requested": st["start"], "got": got,
            "eta": st["start"] + pd.Timedelta(days=int(7 if shortage else rng.integers(3, 5))),
            "status": str(rng.choice(RECEIVED if got is not None else WAITING)),
            "notes": str(rng.choice(SHORT_NOTES if shortage else NORMAL_NOTES)),
            "qty": int(rng.choice([2, 4])) if part == "DIMM-64G" else 1,
        })

tdf = pd.DataFrame(trk).sort_values("requested").reset_index(drop=True)
tdf["SN"] = tdf["serial"]

t_idx = rng.permutation(len(tdf))
stale = (tdf["got"].notna() & (tdf["got"] < SNAPSHOT - pd.Timedelta(days=7))).to_numpy()
still_waiting = tdf["got"].isna().to_numpy()
t_cursor = 0


def t_take(n, mask=None):
    global t_cursor
    out = []
    while len(out) < n and t_cursor < len(t_idx):
        i = t_idx[t_cursor]
        t_cursor += 1
        if mask is None or mask[i]:
            out.append(i)
    return out


for i in t_take(30, stale):                  # planner never updated the row
    tdf.loc[i, "got"] = None
    tdf.loc[i, "status"] = str(rng.choice(WAITING[:3]))
for i in t_take(10, still_waiting):          # marked received, unit is still waiting
    tdf.loc[i, "got"] = tdf.loc[i, "requested"] + pd.Timedelta(days=3)
    tdf.loc[i, "status"] = "Received"
for i in t_take(int(len(tdf) * 0.04)):       # serial left blank
    tdf.loc[i, "SN"] = None
for i in t_take(int(len(tdf) * 0.01)):       # serial typed wrong
    s = tdf.loc[i, "serial"]
    tdf.loc[i, "SN"] = s[:4] + s[5] + s[4] + s[6:] if s[4] != s[5] else s[:-1] + "0"

tdf["Requested"] = [excel_or_text(ts) for ts in tdf["requested"]]
tdf["ETA"] = [excel_or_text(ts) for ts in tdf["eta"]]
tdf["Received"] = [excel_or_text(ts) for ts in tdf["got"]]
for i in rng.choice(len(tdf), size=int(len(tdf) * 0.01), replace=False):
    tdf.loc[int(i), "ETA"] = "TBD"

out = tdf.rename(columns={"part": "Part #", "qty": "Qty", "status": "Status", "notes": "Notes"})
out = out[["SN", "Part #", "Qty", "Requested", "ETA", "Received", "Status", "Notes"]]
copies = out.loc[rng.choice(len(out), size=int(len(out) * 0.03), replace=False)]
out = pd.concat([out, copies]).sort_index(kind="stable").reset_index(drop=True)

with pd.ExcelWriter(RAW / "parts_tracker.xlsx", engine="openpyxl", date_format="m/d/yyyy") as xw:
    out.to_excel(xw, sheet_name="Parts Waiting", index=False)

print(f"Tickets: {len(tix):,}  stage rows: {len(stage_log):,}  QMS rows: {len(qdf):,}  tracker rows: {len(out):,}")
