-- =====================================================================
-- schema.sql: table definitions for fusion.duckdb
--
-- Six tables, loaded from the cleaned parquet files by build_db.py.
-- Conventions:
--   *_utc    TIMESTAMPTZ  the true moment, used for joining/matching
--   *_local  TIMESTAMP    wall-clock time where it happened, for display
--   *_date   DATE         the local calendar day
-- Primary/foreign keys double as data checks: a duplicate or an orphan
-- row makes the build fail loudly instead of silently double-counting.
-- Tables are created parents-first so foreign keys can resolve.
-- =====================================================================

-- ---------------------------------------------------------------------
-- Concept2: one row per logged erg session (from the Logbook export)
-- ---------------------------------------------------------------------
CREATE TABLE erg_sessions (
    concept2_id         BIGINT PRIMARY KEY,  -- Logbook "Log ID"
    start_utc           TIMESTAMPTZ,         -- derived: end - (work + rest)
    end_utc             TIMESTAMPTZ,         -- Concept2 "Date" is the END time
    start_local         TIMESTAMP,
    end_local           TIMESTAMP,
    local_tz            VARCHAR,
    session_date_local  DATE,
    has_clock_time      BOOLEAN,             -- FALSE for manual entries stored at 00:00
    description         VARCHAR,             -- e.g. '6x500m/3:00r row'
    n_reps              INTEGER,             -- parsed from description
    rep_distance_m      DOUBLE,
    rep_time_s          DOUBLE,
    planned_rest_s      DOUBLE,
    work_distance_m     INTEGER,
    rest_distance_m     DOUBLE,
    work_time_s         DOUBLE,
    rest_time_s         DOUBLE,
    pace_s_per_500m     DOUBLE,
    avg_watts           DOUBLE,
    watts_source        VARCHAR,             -- 'logged' or 'from_pace'
    stroke_rate_spm     DOUBLE,
    stroke_count        INTEGER,
    drag_factor         INTEGER,
    total_cal           INTEGER,
    c2_avg_hr           DOUBLE,              -- only if an HR strap/broadcast was paired
    is_manual_entry     BOOLEAN,
    has_stroke_data     BOOLEAN,
    quality_note        VARCHAR,             -- why a row was flagged at ingest
    keep                BOOLEAN              -- FALSE = duplicate/junk, excluded from analysis
);

-- One row per stroke, from the optional per-workout stroke files.
CREATE TABLE erg_strokes (
    concept2_id          BIGINT REFERENCES erg_sessions (concept2_id),
    stroke_no            INTEGER,
    rep_no               INTEGER,           -- interval number (1 for single pieces)
    interval_time_s      DOUBLE,            -- resets each rep
    interval_distance_m  DOUBLE,            -- resets each rep
    session_elapsed_s    DOUBLE,            -- approx. time since session start
    stroke_utc           TIMESTAMPTZ,
    pace_s_per_500m      DOUBLE,
    watts                DOUBLE,
    stroke_rate_spm      DOUBLE,
    c2_hr                DOUBLE,            -- per-stroke HR (needs HR broadcast/strap)
    is_rest_stroke       BOOLEAN,           -- paddling during rest, past the rep target
    PRIMARY KEY (concept2_id, stroke_no)
);

-- ---------------------------------------------------------------------
-- WHOOP
-- ---------------------------------------------------------------------
CREATE TABLE whoop_workouts (
    whoop_workout_id    VARCHAR PRIMARY KEY, -- UTC start, e.g. '20261212T1324Z'
    start_utc           TIMESTAMPTZ,
    end_utc             TIMESTAMPTZ,
    start_local         TIMESTAMP,
    end_local           TIMESTAMP,
    tz                  VARCHAR,             -- WHOOP 'Cycle timezone', e.g. 'UTC-05:00'
    workout_date_local  DATE,
    activity            VARCHAR,
    is_rowing           BOOLEAN,
    is_lift             BOOLEAN,
    duration_min        DOUBLE,
    strain              DOUBLE,              -- WHOOP activity strain, 0-21 (nonlinear!)
    avg_hr              DOUBLE,
    max_hr              DOUBLE,
    energy_cal          DOUBLE,
    zone1_pct           DOUBLE,              -- % of workout time in each HR zone
    zone2_pct           DOUBLE,
    zone3_pct           DOUBLE,
    zone4_pct           DOUBLE,
    zone5_pct           DOUBLE
);

-- One row per day (a WHOOP "cycle" runs from one sleep onset to the next;
-- cycle_date is the morning you woke up).
CREATE TABLE whoop_cycles (
    cycle_date          DATE PRIMARY KEY,
    cycle_start_utc     TIMESTAMPTZ,
    cycle_start_local   TIMESTAMP,
    tz                  VARCHAR,
    is_complete         BOOLEAN,             -- FALSE for the ongoing (latest) cycle
    recovery_pct        DOUBLE,
    recovery_band       VARCHAR,             -- green >= 67, yellow 34-66, red <= 33
    hrv_ms              DOUBLE,
    rhr_bpm             DOUBLE,
    resp_rate_rpm       DOUBLE,
    day_strain          DOUBLE,
    skin_temp_c         DOUBLE,
    spo2_pct            DOUBLE
);

CREATE TABLE whoop_sleeps (
    onset_utc               TIMESTAMPTZ PRIMARY KEY,
    wake_utc                TIMESTAMPTZ,
    onset_local             TIMESTAMP,
    wake_local              TIMESTAMP,
    sleep_date              DATE,            -- the morning you woke up
    is_nap                  BOOLEAN,
    asleep_hours            DOUBLE,
    asleep_min              DOUBLE,
    in_bed_min              DOUBLE,
    light_min               DOUBLE,
    deep_min                DOUBLE,
    rem_min                 DOUBLE,
    awake_min               DOUBLE,
    sleep_need_min          DOUBLE,
    sleep_debt_min          DOUBLE,
    sleep_performance_pct   DOUBLE,
    sleep_efficiency_pct    DOUBLE,
    sleep_consistency_pct   DOUBLE,
    resp_rate_rpm           DOUBLE
);

-- ---------------------------------------------------------------------
-- The link between the two worlds (built by match.py)
-- ---------------------------------------------------------------------
CREATE TABLE session_matches (
    concept2_id       BIGINT PRIMARY KEY REFERENCES erg_sessions (concept2_id),
    whoop_workout_id  VARCHAR REFERENCES whoop_workouts (whoop_workout_id),  -- NULL = unmatched
    matched           BOOLEAN,
    method            VARCHAR,     -- 'auto' or 'manual'
    score             DOUBLE,      -- 0-1 match score (NULL for manual)
    confidence        VARCHAR,     -- high / medium / low / manual
    overlap_pct       DOUBLE,
    start_gap_min     DOUBLE,
    duration_ratio    DOUBLE,
    n_candidates      INTEGER,
    n_erg_in_workout  INTEGER,     -- >1 when several erg pieces share one WHOOP workout
    note              VARCHAR
);

-- ---------------------------------------------------------------------
-- Metrics that need rules or stroke-level data (filled by metrics.py;
-- empty right after build_db). Simple arithmetic metrics live in the
-- v_erg_metrics view instead.
-- ---------------------------------------------------------------------
CREATE TABLE session_metrics (
    concept2_id         BIGINT PRIMARY KEY REFERENCES erg_sessions (concept2_id),
    session_type        VARCHAR,   -- steady / intervals / test / other
    type_source         VARCHAR,   -- 'rules' or 'manual' (override file)
    type_note           VARCHAR,   -- reason for a manual override, e.g. 'arms only (injury rehab)'
    decoupling_pct      DOUBLE,    -- Pa:HR, steady pieces with per-stroke HR only
    ef_first_half       DOUBLE,
    ef_second_half      DOUBLE,
    decoupling_minutes  DOUBLE,    -- minutes of the piece the calculation used
    decoupling_note     VARCHAR    -- 'ok' or why it was skipped
);
