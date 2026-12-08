-- Tables for the repair analytics database.
-- Written in plain SQL that runs on both SQLite and PostgreSQL.
-- Dates are ISO text. Columns ending in _dn hold Excel serial day numbers
-- (days since 1899-12-30, with the time of day as a fraction) and columns
-- ending in _day hold the whole day number. Subtracting two _dn values gives
-- a duration in days, so the same SQL works on both databases.

DROP TABLE IF EXISTS dq_exceptions;
DROP TABLE IF EXISTS stg_tickets;
DROP TABLE IF EXISTS stg_stage_log;
DROP TABLE IF EXISTS stg_qms;
DROP TABLE IF EXISTS stg_tracker;
DROP TABLE IF EXISTS ref_calendar;
DROP TABLE IF EXISTS ref_run_settings;
DROP TABLE IF EXISTS ref_defect_map;
DROP TABLE IF EXISTS ref_tracker_status;
DROP TABLE IF EXISTS ref_sla_targets;

-- Staging tables: every source row, standardized but not filtered --------------

CREATE TABLE stg_tickets (
    ticket_id          TEXT PRIMARY KEY,
    serial_raw         TEXT,
    product_family     TEXT,
    model              TEXT,
    received_ts        TEXT,
    failure_code       TEXT,
    repair_action      TEXT,
    part_replaced      TEXT,
    current_status     TEXT,
    status_updated_ts  TEXT,
    shipped_ts         TEXT,
    serial_number      TEXT,
    serial_format_ok   INTEGER,
    received_dn        DOUBLE PRECISION,
    received_day       INTEGER,
    shipped_dn         DOUBLE PRECISION,
    shipped_day        INTEGER
);

CREATE TABLE stg_stage_log (
    ticket_id   TEXT,
    step_seq    INTEGER,
    step_name   TEXT,
    start_ts    TEXT,
    end_ts      TEXT,
    station     TEXT,
    result      TEXT,
    start_dn    DOUBLE PRECISION,
    end_dn      DOUBLE PRECISION,
    end_day     INTEGER,
    PRIMARY KEY (ticket_id, step_seq)
);

CREATE TABLE stg_qms (
    qms_no            TEXT PRIMARY KEY,
    serial_raw        TEXT,
    defect_code       TEXT,
    disposition       TEXT,
    qms_status        TEXT,
    open_date         TEXT,
    close_date        TEXT,
    ref_ticket        TEXT,
    serial_number     TEXT,
    serial_format_ok  INTEGER,
    open_day          INTEGER,
    close_day         INTEGER
);

CREATE TABLE stg_tracker (
    tracker_row          INTEGER PRIMARY KEY,
    serial_raw           TEXT,
    part_no              TEXT,
    qty                  INTEGER,
    requested_date       TEXT,
    eta_date             TEXT,
    parts_received_date  TEXT,
    status_raw           TEXT,
    notes                TEXT,
    serial_number        TEXT,
    serial_format_ok     INTEGER,
    requested_day        INTEGER,
    eta_day              INTEGER,
    parts_received_day   INTEGER,
    date_issue           TEXT,
    status_clean         TEXT
);

-- Reference tables -----------------------------------------------------------------

CREATE TABLE ref_calendar (
    day_num           INTEGER PRIMARY KEY,
    cal_date          TEXT,
    week_start        TEXT,
    month_start       TEXT,
    in_report_window  INTEGER
);

CREATE TABLE ref_run_settings (
    snapshot_ts   TEXT,
    snapshot_dn   DOUBLE PRECISION,
    snapshot_day  INTEGER,
    report_start  TEXT,
    report_end    TEXT
);

CREATE TABLE ref_defect_map (
    failure_code     TEXT PRIMARY KEY,
    qms_defect_code  TEXT,
    part_no          TEXT,
    failure_group    TEXT
);

CREATE TABLE ref_tracker_status (
    status_raw    TEXT PRIMARY KEY,
    status_clean  TEXT
);

CREATE TABLE ref_sla_targets (
    product_family  TEXT PRIMARY KEY,
    sla_days        INTEGER
);

-- Output of the quality checks (step 3) -------------------------------------------

CREATE TABLE dq_exceptions (
    rule_id        TEXT,
    rule_name      TEXT,
    severity       TEXT,
    source_system  TEXT,
    owner          TEXT,
    record_id      TEXT,
    serial_number  TEXT,
    detail         TEXT,
    action         TEXT
);
