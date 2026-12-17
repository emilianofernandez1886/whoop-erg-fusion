-- =====================================================================
-- 06_decoupling.sql
-- Question: does my heart rate stay coupled to my output through long
-- steady pieces (aerobic durability), and is that improving?
--
-- Only steady pieces with per-stroke HR (WHOOP broadcasting to the erg)
-- can be measured. Uses Concept2 data only, so it also works for
-- sessions that didn't match a WHOOP workout.
-- See 07_decoupling_coverage.sql for why the rest were skipped.
-- =====================================================================
SELECT
    e.session_date_local,
    e.description,
    round(e.avg_watts)                  AS avg_watts,
    m.decoupling_minutes                AS minutes_used,
    m.decoupling_pct,
    CASE WHEN m.decoupling_pct < 5 THEN 'durable (<5%)' ELSE 'drifting (>=5%)' END AS verdict
FROM session_metrics m
JOIN erg_sessions e USING (concept2_id)
WHERE m.decoupling_pct IS NOT NULL
ORDER BY e.start_utc;
