"""Step 5: why did turnaround time (TAT) go up?

Compares units shipped in the baseline period (Jan to May) with units shipped
in the recent period (Sep to Nov):
    1. Rule out volume: did more units come in?
    2. TAT bridge: which pieces of time grew? (same idea as a budget-to-actual walk)
    3. Pareto: which waits make up most of the idle time now?
    4. Drill into the two biggest drivers: PSU parts waits and the test queue.
Outputs: data/output/tat_bridge.csv, data/output/root_cause_summary.txt,
         docs/images/tat_trend.png, tat_bridge.png, idle_pareto.png
"""

import matplotlib
import matplotlib.dates

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from config import BASELINE, IMAGES, OUTPUT, RECENT, get_engine, period_of

IMAGES.mkdir(parents=True, exist_ok=True)
BASE, NOW = BASELINE[2], RECENT[2]
BLUE, ORANGE, GRAY, INK, INK2, GRID = "#257de0", "#f47230", "#9c9c9c", "#191919", "#666666", "#e6e6e6"
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.edgecolor": GRAY,
                     "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2,
                     "axes.spines.top": False, "axes.spines.right": False})

engine = get_engine()
with engine.connect() as conn:
    rep = pd.read_sql("SELECT * FROM repairs WHERE repair_state = 'Shipped'", conn)
    comp = pd.read_sql("""
        SELECT c.ticket_id, c.component, c.time_type, c.days, r.part_no, r.shipped_date
        FROM time_components c JOIN repairs r ON r.ticket_id = c.ticket_id
        WHERE r.repair_state = 'Shipped'""", conn)
    received = pd.read_sql("SELECT received_week, COUNT(*) AS n FROM repairs GROUP BY received_week", conn)
    weekly = pd.read_sql("SELECT * FROM weekly_kpis", conn)
    tests = pd.read_sql("""
        SELECT s.station, s.start_dn, r.is_nff, r.shipped_date
        FROM stage_times s JOIN repairs r ON r.ticket_id = s.ticket_id
        WHERE s.step_name = 'Test'""", conn)
    psu = pd.read_sql("""
        SELECT r.shipped_date, s.queue_days + s.stage_days AS wait_days
        FROM stage_times s JOIN repairs r ON r.ticket_id = s.ticket_id
        WHERE s.step_name = 'Parts Wait' AND r.part_no = 'PSU-3000W' AND r.repair_state = 'Shipped'""", conn)
    psu_units = pd.read_sql("""
        SELECT shipped_date, waited_for_parts FROM repairs
        WHERE part_no = 'PSU-3000W' AND repair_state = 'Shipped'""", conn)
    notes = pd.read_sql("""
        SELECT notes, COUNT(*) AS n FROM stg_tracker
        WHERE part_no = 'PSU-3000W' AND requested_date >= '2026-06-29' AND notes IS NOT NULL
        GROUP BY notes ORDER BY n DESC, notes""", conn)

rep["period"] = period_of(rep["shipped_date"])
comp["period"] = period_of(comp["shipped_date"])
units = rep.groupby("period").size()

# 1. Volume and headline KPIs ------------------------------------------------------------
def in_period(dates, period):
    start, end, _ = period
    return (dates >= start) & (dates <= end)


recv_per_week = {p[2]: received.loc[in_period(received["received_week"], p), "n"].mean()
                 for p in (BASELINE, RECENT)}
kpi = rep[rep["period"] != "Other"].groupby("period").agg(
    units_shipped=("ticket_id", "size"), avg_tat=("tat_days", "mean"), median_tat=("tat_days", "median"),
    sla=("sla_met", "mean"), nff=("is_nff", "mean"), fpy=("first_pass", "mean"),
    idle=("idle_days", "mean"), hands_on=("in_process_days", "mean"))
kpi["idle_share"] = kpi["idle"] / kpi["avg_tat"]
kpi["received_per_week"] = pd.Series(recv_per_week)
kpi = kpi.loc[[BASE, NOW]]


# 2. TAT bridge ----------------------------------------------------------------------------
def bridge_group(row):
    if row["component"] == "Parts wait":
        return "Parts wait: PSU-3000W" if row["part_no"] == "PSU-3000W" else "Parts wait: other parts"
    if row["component"] == "Queue before Test":
        return "Queue before Test"
    if row["component"] == "Test":
        return "Test run time (incl. retests)"
    if row["component"].startswith("Queue before"):
        return "Other queues"
    return "Hands-on work"


comp["group"] = comp.apply(bridge_group, axis=1)
per_unit = comp[comp["period"] != "Other"].groupby(["group", "period"])["days"].sum().unstack() / units
bridge = per_unit[[BASE, NOW]].copy()
bridge["change"] = bridge[NOW] - bridge[BASE]
bridge = bridge.sort_values("change", ascending=False)
bridge["share_of_increase"] = bridge["change"] / bridge["change"].sum()
assert abs(bridge[BASE].sum() - kpi.loc[BASE, "avg_tat"]) < 1e-6, "bridge does not tie to baseline TAT"
assert abs(bridge[NOW].sum() - kpi.loc[NOW, "avg_tat"]) < 1e-6, "bridge does not tie to recent TAT"
bridge.round(3).to_csv(OUTPUT / "tat_bridge.csv", index_label="component")

# 3. Pareto of idle time, recent period ---------------------------------------------------------
idle = comp[(comp["period"] == NOW) & (comp["time_type"] != "In process")].copy()
idle["reason"] = idle.apply(lambda r: f"Parts wait: {r['part_no']}" if r["component"] == "Parts wait"
                            else r["component"], axis=1)
pareto = (idle.groupby("reason")["days"].sum() / units[NOW]).sort_values(ascending=False).rename("days_per_unit")
pareto = pareto.to_frame()
pareto["share"] = pareto["days_per_unit"] / pareto["days_per_unit"].sum()
pareto["cumulative_share"] = pareto["share"].cumsum()

# 4. Drill-downs ------------------------------------------------------------------------------------
psu["period"] = period_of(psu["shipped_date"])
psu_units["period"] = period_of(psu_units["shipped_date"])
psu_wait = psu.groupby("period")["wait_days"].mean()
psu_share_waiting = psu_units.groupby("period")["waited_for_parts"].mean()

start = pd.Timestamp("1899-12-30") + pd.to_timedelta(tests["start_dn"], unit="D")
tests["week"] = start.dt.to_period("W-SUN")
tests["start_date"] = start.dt.strftime("%Y-%m-%d")
tests["test_period"] = period_of(tests["start_date"])
station_weekly = (tests[tests["test_period"] != "Other"].groupby(["test_period", "station"])
                  .apply(lambda g: len(g) / g["week"].nunique(), include_groups=False).unstack().fillna(0))
nff_test_share = tests[tests["test_period"] == NOW]["is_nff"].mean()
queue_test = per_unit.loc["Queue before Test"]

# Summary text -------------------------------------------------------------------------------------
b, n = kpi.loc[BASE], kpi.loc[NOW]
lines = [
    "TAT ROOT CAUSE SUMMARY (simulated data)",
    f"Periods by ship date: {BASE} vs {NOW}",
    "",
    f"Average TAT       {b.avg_tat:5.1f} -> {n.avg_tat:5.1f} days  (+{n.avg_tat - b.avg_tat:.1f}, "
    f"+{n.avg_tat / b.avg_tat - 1:.0%})",
    f"Median TAT        {b.median_tat:5.1f} -> {n.median_tat:5.1f} days",
    f"SLA compliance    {b.sla:5.0%} -> {n.sla:5.0%}  (target: shipped within 14 days)",
    f"Receipts per week {b.received_per_week:5.1f} -> {n.received_per_week:5.1f}  "
    f"(+{n.received_per_week / b.received_per_week - 1:.0%}: volume is not the main cause)",
    f"Time in process   {b.hands_on:5.1f} -> {n.hands_on:5.1f} days per unit (work + test run time; flat, so it is not technician speed)",
    f"Idle share of TAT {b.idle_share:5.0%} -> {n.idle_share:5.0%}",
    f"NFF rate          {b.nff:5.0%} -> {n.nff:5.0%};  first-pass yield {b.fpy:.0%} -> {n.fpy:.0%}",
    "",
    "TAT bridge (average days per shipped unit):",
    *[f"  {g:<32}{r[BASE]:6.2f} -> {r[NOW]:6.2f}   {r['change']:+6.2f}  ({r['share_of_increase']:.0%} of increase)"
      for g, r in bridge.iterrows()],
    f"  {'Total':<32}{bridge[BASE].sum():6.2f} -> {bridge[NOW].sum():6.2f}   {bridge['change'].sum():+6.2f}",
    "",
    f"Pareto of idle time, {NOW}: top reasons",
    *[f"  {g:<32}{r['days_per_unit']:5.2f} days/unit  {r['share']:4.0%}  cumulative {r['cumulative_share']:4.0%}"
      for g, r in pareto.head(6).iterrows()],
    "",
    "Driver 1: PSU-3000W parts waits",
    f"  Average PSU wait {psu_wait[BASE]:.1f} -> {psu_wait[NOW]:.1f} days; "
    f"PSU repairs that had to wait {psu_share_waiting[BASE]:.0%} -> {psu_share_waiting[NOW]:.0%}",
    "  Tracker notes on PSU requests since Jun 29: "
    + "; ".join(f"{r.notes} ({r.n})" for r in notes.head(5).itertuples()),
    "",
    "Driver 2: test queue",
    f"  Queue before Test {queue_test[BASE]:.1f} -> {queue_test[NOW]:.1f} days per unit",
    "  Tests started per week by station: "
    + "; ".join(f"{s} {station_weekly.loc[BASE, s]:.0f} -> {station_weekly.loc[NOW, s]:.0f}"
                for s in station_weekly.columns),
    f"  NFF units use {nff_test_share:.0%} of test runs in the recent period",
]
summary = "\n".join(lines)
(OUTPUT / "root_cause_summary.txt").write_text(summary + "\n", encoding="utf-8")
print(summary)


# Charts -------------------------------------------------------------------------------------------
def finish(ax, title, path):
    ax.set_title(title, loc="left", fontsize=12, color=INK, pad=12)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    plt.tight_layout()
    plt.savefig(path, dpi=160)
    plt.close()


weekly["week_start"] = pd.to_datetime(weekly["week_start"])
fig, ax = plt.subplots(figsize=(9, 4.2))
ax.plot(weekly["week_start"], weekly["avg_tat_days"], color=BLUE, linewidth=2)
ax.axhline(14, color=GRAY, linestyle="--", linewidth=1)
ax.text(weekly["week_start"].iloc[0], 14.3, "SLA: 14 days", color=INK2, fontsize=9)
for date, label, side in (("2026-06-29", "PSU-3000W shortage starts ", "right"),
                          ("2026-08-03", " Test station TS-03 stops", "left")):
    ax.axvline(pd.Timestamp(date), color=GRAY, linewidth=1, linestyle=":")
    ax.text(pd.Timestamp(date), 25.6, label, color=INK2, fontsize=8.5, va="top", ha=side)
ax.set_ylim(0, 26)
ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%b"))
ax.set_ylabel("Average TAT (days)")
finish(ax, "Average turnaround time by ship week, 2026 (simulated data)", IMAGES / "tat_trend.png")

fig, ax = plt.subplots(figsize=(9, 4.6))
labels, bottoms, heights, colors = [BASE.replace(" (", "\n(")], [0], [b.avg_tat], [GRAY]
running = b.avg_tat
small = bridge["change"].abs() < 0.2          # fold tiny moves into one bar so the chart stays readable
steps = bridge.loc[~small, ["change"]]
if small.any():
    steps.loc["All other time"] = bridge.loc[small, "change"].sum()
for g, r in steps.iterrows():
    labels.append(g.replace(": ", ":\n").replace(" (", "\n("))
    bottoms.append(running if r["change"] >= 0 else running + r["change"])
    heights.append(abs(r["change"]))
    colors.append(ORANGE if r["change"] >= 0 else BLUE)
    running += r["change"]
labels.append(NOW.replace(" (", "\n("))
bottoms.append(0)
heights.append(n.avg_tat)
colors.append(GRAY)
ax.bar(range(len(labels)), heights, bottom=bottoms, color=colors, width=0.62)
for i, (bt, h) in enumerate(zip(bottoms, heights)):
    value = h if i in (0, len(labels) - 1) else steps["change"].iloc[i - 1]
    text = f"{value:.1f}" if i in (0, len(labels) - 1) else f"{value:+.1f}"
    ax.text(i, bt + h + 0.25, text, ha="center", color=INK, fontsize=9)
ax.set_xticks(range(len(labels)), labels, fontsize=8)
ax.set_ylabel("Average days per shipped unit")
ax.set_ylim(0, n.avg_tat * 1.15)
finish(ax, "What added to turnaround time (simulated data)", IMAGES / "tat_bridge.png")

top = pareto.head(8).iloc[::-1]
fig, ax = plt.subplots(figsize=(9, 4.4))
ax.barh(top.index, top["days_per_unit"], color=BLUE, height=0.6)
for y, (val, cum) in enumerate(zip(top["days_per_unit"], top["cumulative_share"])):
    ax.text(val + 0.08, y, f"{val:.1f} days   cumulative {cum:.0%}", va="center", color=INK, fontsize=9)
ax.set_xlabel("Average idle days per shipped unit")
ax.set_xlim(0, top["days_per_unit"].max() * 1.45)
ax.grid(axis="x", color=GRID, linewidth=0.8)
ax.set_title(f"Where units sit idle, {NOW} (simulated data)", loc="left", fontsize=12, color=INK, pad=12)
ax.set_axisbelow(True)
plt.tight_layout()
plt.savefig(IMAGES / "idle_pareto.png", dpi=160)
plt.close()
print("\nCharts saved to docs/images")
