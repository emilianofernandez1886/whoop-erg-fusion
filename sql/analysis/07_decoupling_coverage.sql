-- =====================================================================
-- 07_decoupling_coverage.sql
-- Question: for how many steady pieces could decoupling be measured, and
-- why not for the rest?
--
-- Being upfront about this matters: WHOOP's export has no heart-rate series
-- inside a workout, so decoupling only exists where HR was broadcast to the erg.
-- =====================================================================
SELECT
    decoupling_note        AS status,
    count(*)               AS steady_sessions
FROM session_metrics
WHERE session_type = 'steady'
GROUP BY decoupling_note
ORDER BY steady_sessions DESC;
