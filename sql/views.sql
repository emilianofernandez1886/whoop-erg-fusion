-- =====================================================================
-- views.sql: fused views on top of the base tables
--
--   v_daily_context  one row per day: recovery, last night's sleep,
--                    and training load over the prior 7 / 28 days
--   v_erg_fused      THE key view: one row per matched erg session with
--                    Concept2 output + WHOOP workout + that day's context
-- =====================================================================


-- ---------------------------------------------------------------------
-- v_daily_context
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_daily_context AS
WITH main_sleep AS (
    -- The night's main sleep: ignore naps; if WHOOP split a night in two,
    -- keep the longer piece.
    SELECT *
    FROM whoop_sleeps
    WHERE NOT is_nap
    QUALIFY ROW_NUMBER() OVER (PARTITION BY sleep_date ORDER BY asleep_min DESC) = 1
),
training_load AS (
    -- Rolling WHOOP day strain over the PRIOR 7 and 28 days. The window stops
    -- the day before, so a session's own strain doesn't count as "load coming
    -- into" that session. RANGE (not ROWS) means missing days stay missing
    -- instead of stretching the window; the day counts show how full it is.
    SELECT
        cycle_date,
        AVG(day_strain)   OVER w7  AS strain_avg_prior_7d,
        COUNT(day_strain) OVER w7  AS days_logged_prior_7d,
        AVG(day_strain)   OVER w28 AS strain_avg_prior_28d,
        COUNT(day_strain) OVER w28 AS days_logged_prior_28d
    FROM whoop_cycles
    WINDOW
        w7  AS (ORDER BY cycle_date RANGE BETWEEN INTERVAL 7 DAYS PRECEDING AND INTERVAL 1 DAY PRECEDING),
        w28 AS (ORDER BY cycle_date RANGE BETWEEN INTERVAL 28 DAYS PRECEDING AND INTERVAL 1 DAY PRECEDING)
)
SELECT
    c.cycle_date                    AS day,
    c.recovery_pct,
    c.recovery_band,
    c.hrv_ms,
    c.rhr_bpm,
    c.resp_rate_rpm,
    c.day_strain,
    s.asleep_hours                  AS sleep_hours,
    s.sleep_performance_pct,
    s.sleep_efficiency_pct,
    s.sleep_consistency_pct,
    s.sleep_debt_min,
    l.strain_avg_prior_7d,
    l.days_logged_prior_7d,
    l.strain_avg_prior_28d,
    l.days_logged_prior_28d,
    -- Recent vs. longer-term load. Only shown once the 28-day window is
    -- mostly filled, so early-history ratios don't mislead.
    CASE WHEN l.days_logged_prior_28d >= 21
         THEN l.strain_avg_prior_7d / NULLIF(l.strain_avg_prior_28d, 0)
    END                             AS strain_7d_vs_28d
FROM whoop_cycles c
LEFT JOIN main_sleep     s ON s.sleep_date = c.cycle_date
LEFT JOIN training_load  l ON l.cycle_date = c.cycle_date;


-- ---------------------------------------------------------------------
-- v_erg_fused
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_erg_fused AS
WITH matched AS (
    SELECT
        e.*,
        m.whoop_workout_id,
        m.method              AS match_method,
        m.confidence          AS match_confidence,
        m.n_erg_in_workout,
        epoch(e.end_utc - e.start_utc) AS erg_duration_s   -- work + rest, seconds
    FROM erg_sessions e
    JOIN session_matches m USING (concept2_id)
    WHERE m.matched AND e.keep
),
shares AS (
    -- When several erg pieces sit inside one WHOOP workout (warm-up + main set),
    -- WHOOP's HR and strain describe all of them together. We attribute WHOOP's
    -- numbers only to a piece that makes up >= 80% of the erg time in that
    -- workout; the rest get hr_attributable = FALSE and are left out of HR metrics.
    SELECT
        *,
        erg_duration_s / SUM(erg_duration_s) OVER (PARTITION BY whoop_workout_id) AS share_of_whoop_workout
    FROM matched
)
SELECT
    -- identity & timing
    s.concept2_id,
    s.whoop_workout_id,
    s.session_date_local,
    s.start_local,
    s.start_utc,
    s.description,
    s.n_reps,
    s.rep_distance_m,
    s.rep_time_s,
    s.planned_rest_s,

    -- Concept2 output (what you actually did)
    s.work_distance_m,
    s.work_time_s,
    s.rest_time_s,
    s.pace_s_per_500m,
    s.avg_watts,
    s.watts_source,
    s.stroke_rate_spm,
    s.stroke_count,
    s.drag_factor,
    s.has_stroke_data,
    s.c2_avg_hr,

    -- WHOOP workout (what it cost you)
    w.activity                       AS whoop_activity,
    w.duration_min                   AS whoop_duration_min,
    w.avg_hr                         AS whoop_avg_hr,
    w.max_hr                         AS whoop_max_hr,
    w.strain                         AS whoop_strain,
    w.energy_cal                     AS whoop_energy_cal,
    w.zone1_pct, w.zone2_pct, w.zone3_pct, w.zone4_pct, w.zone5_pct,

    -- match quality
    s.match_method,
    s.match_confidence,
    s.n_erg_in_workout,
    round(s.share_of_whoop_workout, 2) AS share_of_whoop_workout,
    s.share_of_whoop_workout >= 0.80   AS hr_attributable,

    -- that day's physiology & the run-up to it
    d.recovery_pct,
    d.recovery_band,
    d.hrv_ms,
    d.rhr_bpm,
    d.resp_rate_rpm,
    d.sleep_hours                    AS prev_night_sleep_hours,
    d.sleep_performance_pct          AS prev_night_sleep_performance_pct,
    d.sleep_efficiency_pct           AS prev_night_sleep_efficiency_pct,
    d.sleep_consistency_pct          AS prev_night_sleep_consistency_pct,
    d.sleep_debt_min                 AS prev_night_sleep_debt_min,
    d.strain_avg_prior_7d,
    d.days_logged_prior_7d,
    d.strain_avg_prior_28d,
    d.days_logged_prior_28d,
    d.strain_7d_vs_28d,

    -- lifting context (for the lift-day spillover question)
    EXISTS (
        SELECT 1 FROM whoop_workouts l
        WHERE l.is_lift
          AND l.workout_date_local = s.session_date_local
          AND l.end_utc <= s.start_utc
    )                                AS lifted_earlier_same_day,
    EXISTS (
        SELECT 1 FROM whoop_workouts l
        WHERE l.is_lift
          AND l.workout_date_local = s.session_date_local - 1
    )                                AS lifted_previous_day
FROM shares s
JOIN whoop_workouts w       USING (whoop_workout_id)
LEFT JOIN v_daily_context d ON d.day = s.session_date_local;


-- ---------------------------------------------------------------------
-- v_erg_metrics: v_erg_fused + session type + the per-session metrics.
-- The arithmetic here mirrors the reference functions in metrics.py
-- (metrics.main checks they agree). WHOOP-based metrics are only filled
-- when WHOOP's numbers belong to this piece (hr_attributable).
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_erg_metrics AS
SELECT
    f.*,
    m.session_type,
    m.type_source,
    m.type_note,

    -- 1. Efficiency Factor: watts per bpm. Higher = more output per heartbeat.
    CASE WHEN f.hr_attributable THEN f.avg_watts / NULLIF(f.whoop_avg_hr, 0) END   AS ef,

    -- 2. Mechanical work done, kJ
    f.avg_watts * f.work_time_s / 1000                                              AS work_kj,

    -- 3. WHOOP strain per kJ of work (nonlinear; compare like with like)
    CASE WHEN f.hr_attributable
         THEN f.whoop_strain / NULLIF(f.avg_watts * f.work_time_s / 1000, 0) END    AS strain_per_kj,

    -- 4. Aerobic decoupling (from metrics.py)
    m.decoupling_pct,
    m.decoupling_minutes,
    m.decoupling_note,
    CASE WHEN m.decoupling_pct IS NULL THEN NULL
         WHEN m.decoupling_pct < 5      THEN 'durable (<5%)'
         ELSE 'drifting (>=5%)' END                                                 AS decoupling_verdict,

    -- 5. Zone profile: share of the WHOOP workout at zone 3 or above
    CASE WHEN f.hr_attributable THEN f.zone3_pct + f.zone4_pct + f.zone5_pct END   AS pct_zone3_plus,

    -- 8. Lifting context as one label
    CASE WHEN f.lifted_earlier_same_day THEN 'lifted earlier same day'
         WHEN f.lifted_previous_day     THEN 'lifted previous day'
         ELSE 'no lift in prior day' END                                            AS lift_context
FROM v_erg_fused f
JOIN session_metrics m USING (concept2_id);
