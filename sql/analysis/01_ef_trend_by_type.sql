-- =====================================================================
-- 01_ef_trend_by_type.sql
-- Question: is my aerobic efficiency (watts per heartbeat) improving?
--
-- EF is only compared WITHIN a session type: a 2k and a UT2 piece sit at
-- very different HRs, so mixing them would be meaningless.
-- Compares the average of the first 3 sessions of each type with the
-- latest 3. With fewer than 6 sessions those two groups overlap, so the
-- change is flagged as not meaningful yet.
-- =====================================================================
WITH ranked AS (
    SELECT
        session_type,
        ef,
        ROW_NUMBER() OVER (PARTITION BY session_type ORDER BY start_utc)      AS nth_oldest,
        ROW_NUMBER() OVER (PARTITION BY session_type ORDER BY start_utc DESC) AS nth_newest,
        COUNT(*)     OVER (PARTITION BY session_type)                         AS n
    FROM v_erg_metrics
    WHERE ef IS NOT NULL
      AND session_type <> 'other'   -- 'other' is a catch-all (warm-ups, arms-only, ...), not a comparable group
)
SELECT
    session_type,
    any_value(n)                                           AS sessions_with_ef,
    round(avg(ef) FILTER (WHERE nth_oldest <= 3), 3)       AS ef_first_3,
    round(avg(ef) FILTER (WHERE nth_newest <= 3), 3)       AS ef_latest_3,
    round(100 * (ef_latest_3 / ef_first_3 - 1), 1)         AS change_pct,
    CASE WHEN any_value(n) < 6 THEN 'fewer than 6 sessions: not a trend yet' ELSE '' END AS caution
FROM ranked
GROUP BY session_type
ORDER BY session_type;
