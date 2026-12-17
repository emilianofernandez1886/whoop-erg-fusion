-- =====================================================================
-- 05_lift_spillover.sql
-- Question: does lifting (earlier that day, or the day before) cost me
-- efficiency on the erg?
--
-- Steady pieces only. Descriptive comparison of mean EF by lifting
-- context, with the difference vs. no-lift days. Caveat: lifting days
-- are usually fixed in the week, so this can be confounded with which
-- steady session falls on which day.
-- =====================================================================
WITH by_context AS (
    SELECT lift_context, count(*) AS steady_sessions, avg(ef) AS mean_ef
    FROM v_erg_metrics
    WHERE session_type = 'steady' AND ef IS NOT NULL
    GROUP BY lift_context
)
SELECT
    lift_context,
    steady_sessions,
    round(mean_ef, 3)                                                        AS mean_ef,
    round(100 * (mean_ef / (SELECT mean_ef FROM by_context
                            WHERE lift_context = 'no lift in prior day') - 1), 1) AS vs_no_lift_pct,
    CASE WHEN steady_sessions < 5 THEN 'too few to compare' ELSE '' END       AS caution
FROM by_context
ORDER BY lift_context;
