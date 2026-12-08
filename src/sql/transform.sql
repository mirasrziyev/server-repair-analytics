-- Transform step: build the clean tables and KPI tables from the staging tables.
-- Plain SQL that runs on both SQLite and PostgreSQL.
-- Each table is rebuilt from scratch on every run (staging -> clean -> KPIs),
-- so the dashboard always reads one consistent version of the data.

DROP TABLE IF EXISTS weekly_kpis;
DROP TABLE IF EXISTS tracker_matched;
DROP TABLE IF EXISTS qms_matched;
DROP TABLE IF EXISTS repairs;
DROP TABLE IF EXISTS time_components;
DROP TABLE IF EXISTS stage_times;
DROP TABLE IF EXISTS tickets_clean;
DROP TABLE IF EXISTS tickets_ranked;


-- 1. Rank tickets so a unit scanned in twice on the same day keeps one ticket.
--    The ticket with stage history wins; if neither has any, the earlier ticket wins.
CREATE TABLE tickets_ranked AS
SELECT t.*,
       CASE WHEN h.ticket_id IS NULL THEN 0 ELSE 1 END AS has_stage_history,
       ROW_NUMBER() OVER (
           PARTITION BY t.serial_number, t.received_day
           ORDER BY CASE WHEN h.ticket_id IS NULL THEN 1 ELSE 0 END, t.ticket_id
       ) AS visit_rank
FROM stg_tickets t
LEFT JOIN (SELECT DISTINCT ticket_id FROM stg_stage_log) h ON h.ticket_id = t.ticket_id;

-- 2. One row per real repair visit. A missing or impossible ship date
--    is replaced with the end of the Shipping step from the stage log.
CREATE TABLE tickets_clean AS
WITH ship_log AS (
    SELECT ticket_id, MAX(end_dn) AS ship_end_dn, MAX(end_day) AS ship_end_day
    FROM stg_stage_log
    WHERE step_name = 'Shipping' AND end_dn IS NOT NULL
    GROUP BY ticket_id
)
SELECT r.ticket_id, r.serial_number, r.product_family, r.model,
       r.received_ts, r.received_dn, r.received_day,
       r.failure_code, m.part_no, m.failure_group, r.part_replaced, r.current_status,
       CASE WHEN r.shipped_dn IS NULL OR r.shipped_dn < r.received_dn
            THEN s.ship_end_dn ELSE r.shipped_dn END AS shipped_dn,
       CASE WHEN r.shipped_dn IS NULL OR r.shipped_dn < r.received_dn
            THEN s.ship_end_day ELSE r.shipped_day END AS shipped_day,
       CASE WHEN r.shipped_dn < r.received_dn
              OR (r.shipped_dn IS NULL AND s.ship_end_dn IS NOT NULL)
            THEN 1 ELSE 0 END AS ship_date_fixed
FROM tickets_ranked r
LEFT JOIN ship_log s ON s.ticket_id = r.ticket_id
LEFT JOIN ref_defect_map m ON m.failure_code = r.failure_code
WHERE r.visit_rank = 1;

CREATE INDEX ix_tickets_clean_id ON tickets_clean (ticket_id);
CREATE INDEX ix_tickets_clean_serial ON tickets_clean (serial_number);

-- 3. Time per step: how long the unit waited before the step (queue) and how long the step took.
CREATE TABLE stage_times AS
SELECT s.ticket_id, s.step_seq, s.step_name, s.station, s.result, s.start_dn, s.end_dn,
       s.start_dn - COALESCE(LAG(s.end_dn) OVER (PARTITION BY s.ticket_id ORDER BY s.step_seq),
                             t.received_dn) AS queue_days,
       s.end_dn - s.start_dn AS stage_days
FROM stg_stage_log s
JOIN tickets_clean t ON t.ticket_id = s.ticket_id;

CREATE INDEX ix_stage_times_id ON stage_times (ticket_id);

-- 4. The same time in long format: one row per piece of turnaround time.
--    For a shipped unit the pieces add up exactly to its turnaround time.
CREATE TABLE time_components AS
SELECT ticket_id, step_seq,
       CASE WHEN step_name = 'Parts Wait' THEN 'Parts wait' ELSE 'Queue before ' || step_name END AS component,
       CASE WHEN step_name = 'Parts Wait' THEN 'Waiting for parts' ELSE 'Waiting in queue' END AS time_type,
       queue_days AS days
FROM stage_times
UNION ALL
SELECT ticket_id, step_seq,
       CASE WHEN step_name = 'Parts Wait' THEN 'Parts wait' ELSE step_name END,
       CASE WHEN step_name = 'Parts Wait' THEN 'Waiting for parts' ELSE 'In process' END,
       stage_days
FROM stage_times
WHERE stage_days IS NOT NULL;

-- 5. One row per repair visit with every KPI input (the table the dashboard uses).
CREATE TABLE repairs AS
WITH steps AS (
    SELECT ticket_id,
           SUM(CASE WHEN step_name <> 'Parts Wait' THEN queue_days ELSE 0 END) AS queue_days,
           SUM(CASE WHEN step_name = 'Parts Wait'
                    THEN queue_days + COALESCE(stage_days, 0) ELSE 0 END) AS parts_wait_days,
           SUM(CASE WHEN step_name <> 'Parts Wait' THEN COALESCE(stage_days, 0) ELSE 0 END) AS in_process_days,
           MAX(CASE WHEN step_name = 'Parts Wait' THEN 1 ELSE 0 END) AS waited_for_parts,
           MAX(CASE WHEN result = 'FAIL' THEN 1 ELSE 0 END) AS failed_test
    FROM stage_times
    GROUP BY ticket_id
),
prior_visit AS (
    SELECT ticket_id,
           received_dn - LAG(shipped_dn) OVER (PARTITION BY serial_number ORDER BY received_dn)
               AS days_since_last_ship
    FROM tickets_clean
)
SELECT t.ticket_id, t.serial_number, t.product_family, t.model,
       t.failure_code, t.failure_group, t.part_no,
       rc.cal_date AS received_date, rc.week_start AS received_week,
       sc.cal_date AS shipped_date, sc.week_start AS shipped_week, sc.month_start AS shipped_month,
       CASE WHEN t.shipped_dn IS NULL THEN 'Open' ELSE 'Shipped' END AS repair_state,
       t.current_status,
       t.shipped_dn - t.received_dn AS tat_days,
       CASE WHEN t.shipped_dn IS NULL
            THEN (SELECT snapshot_dn FROM ref_run_settings) - t.received_dn END AS open_age_days,
       sla.sla_days,
       CASE WHEN t.shipped_dn IS NULL THEN NULL
            WHEN t.shipped_dn - t.received_dn <= sla.sla_days THEN 1 ELSE 0 END AS sla_met,
       CASE WHEN t.failure_code = 'No fault found' THEN 1 ELSE 0 END AS is_nff,
       COALESCE(st.waited_for_parts, 0) AS waited_for_parts,
       CASE WHEN t.shipped_dn IS NULL THEN NULL
            WHEN st.failed_test = 1 THEN 0 ELSE 1 END AS first_pass,
       CASE WHEN p.days_since_last_ship <= 30 THEN 1 ELSE 0 END AS is_repeat_30d,
       CASE WHEN t.shipped_dn IS NULL THEN NULL ELSE st.queue_days END AS queue_days,
       CASE WHEN t.shipped_dn IS NULL THEN NULL ELSE st.parts_wait_days END AS parts_wait_days,
       CASE WHEN t.shipped_dn IS NULL THEN NULL ELSE st.in_process_days END AS in_process_days,
       CASE WHEN t.shipped_dn IS NULL THEN NULL
            ELSE st.queue_days + st.parts_wait_days END AS idle_days,
       t.ship_date_fixed
FROM tickets_clean t
LEFT JOIN steps st ON st.ticket_id = t.ticket_id
LEFT JOIN prior_visit p ON p.ticket_id = t.ticket_id
LEFT JOIN ref_calendar rc ON rc.day_num = t.received_day
LEFT JOIN ref_calendar sc ON sc.day_num = t.shipped_day
LEFT JOIN ref_sla_targets sla ON sla.product_family = t.product_family;

CREATE INDEX ix_repairs_id ON repairs (ticket_id);

-- 6. Match QMS records to repair visits: serial number plus a date window first,
--    then the ticket number typed in QMS when the serial does not match.
CREATE TABLE qms_matched AS
SELECT q.qms_no, q.serial_raw, q.serial_number, q.defect_code, q.disposition, q.qms_status,
       q.open_date, q.open_day, q.close_date, q.ref_ticket,
       COALESCE(a.ticket_id, b.ticket_id) AS ticket_id,
       CASE WHEN a.ticket_id IS NOT NULL THEN 'Serial + date window'
            WHEN b.ticket_id IS NOT NULL THEN 'Ticket reference'
            ELSE 'No match' END AS match_method
FROM stg_qms q
LEFT JOIN tickets_clean a
       ON a.serial_number = q.serial_number
      AND q.open_day >= a.received_day
      AND q.open_day <= COALESCE(a.shipped_day, 999999)
LEFT JOIN tickets_clean b
       ON a.ticket_id IS NULL
      AND b.ticket_id = q.ref_ticket;

-- 7. Match tracker rows to repair visits the same way.
CREATE TABLE tracker_matched AS
SELECT k.tracker_row, k.serial_raw, k.serial_number, k.part_no, k.requested_date, k.requested_day,
       k.parts_received_date, k.parts_received_day, k.status_raw, k.status_clean, k.notes, k.date_issue,
       t.ticket_id,
       CASE WHEN t.ticket_id IS NULL THEN 'No match' ELSE 'Serial + date window' END AS match_method
FROM stg_tracker k
LEFT JOIN tickets_clean t
       ON t.serial_number = k.serial_number
      AND k.requested_day >= t.received_day
      AND k.requested_day <= COALESCE(t.shipped_day, 999999);

-- 8. Weekly KPIs. Backlog = units received by the end of the week and not yet shipped.
CREATE TABLE weekly_kpis AS
WITH weeks AS (
    SELECT week_start, MIN(day_num) AS week_start_day, MAX(day_num) AS week_end_day
    FROM ref_calendar
    WHERE in_report_window = 1
    GROUP BY week_start
),
received AS (
    SELECT received_week AS week_start, COUNT(*) AS units_received,
           AVG(CAST(is_repeat_30d AS DOUBLE PRECISION)) AS repeat_rate_30d
    FROM repairs
    GROUP BY received_week
),
shipped AS (
    SELECT shipped_week AS week_start, COUNT(*) AS units_shipped,
           AVG(tat_days) AS avg_tat_days,
           AVG(CAST(sla_met AS DOUBLE PRECISION)) AS sla_compliance,
           AVG(CAST(is_nff AS DOUBLE PRECISION)) AS nff_rate,
           AVG(CAST(first_pass AS DOUBLE PRECISION)) AS first_pass_yield,
           AVG(idle_days) AS avg_idle_days,
           SUM(idle_days) / SUM(tat_days) AS idle_share_of_tat
    FROM repairs
    WHERE repair_state = 'Shipped'
    GROUP BY shipped_week
),
backlog AS (
    SELECT w.week_start,
           COUNT(t.ticket_id) AS backlog_units,
           SUM(CASE WHEN w.week_end_day - t.received_day > sla.sla_days THEN 1 ELSE 0 END) AS backlog_past_sla
    FROM weeks w
    LEFT JOIN tickets_clean t
           ON t.received_day <= w.week_end_day
          AND (t.shipped_day IS NULL OR t.shipped_day > w.week_end_day)
    LEFT JOIN ref_sla_targets sla ON sla.product_family = t.product_family
    GROUP BY w.week_start
)
SELECT w.week_start,
       COALESCE(r.units_received, 0) AS units_received,
       COALESCE(s.units_shipped, 0) AS units_shipped,
       s.avg_tat_days, s.sla_compliance, s.nff_rate, s.first_pass_yield,
       s.avg_idle_days, s.idle_share_of_tat, r.repeat_rate_30d,
       b.backlog_units, COALESCE(b.backlog_past_sla, 0) AS backlog_past_sla
FROM weeks w
LEFT JOIN received r ON r.week_start = w.week_start
LEFT JOIN shipped s ON s.week_start = w.week_start
LEFT JOIN backlog b ON b.week_start = w.week_start
ORDER BY w.week_start;
