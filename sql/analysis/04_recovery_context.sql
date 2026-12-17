-- =====================================================================
-- 04_recovery_context.sql
-- Question: am I more efficient on green-recovery days than on yellow/red?
--
-- Steady pieces only (comparable intensity). Descriptive only: n, mean
-- and range per band. No p-values: with this little data a "significant"
-- result would mostly be noise. Bands with fewer than 5 sessions are flagged.
-- =====================================================================
SELECT
    recovery_band,
    count(*)                                          AS steady_sessions,
    round(avg(ef), 3)                                 AS mean_ef,
    round(min(ef), 3)                                 AS min_ef,
    round(max(ef), 3)                                 AS max_ef,
    round(avg(recovery_pct))                          AS mean_recovery_pct,
    CASE WHEN count(*) < 5 THEN 'too few to compare' ELSE '' END AS caution
FROM v_erg_metrics
WHERE session_type = 'steady' AND ef IS NOT NULL AND recovery_band IS NOT NULL
GROUP BY recovery_band
ORDER BY CASE recovery_band WHEN 'green' THEN 1 WHEN 'yellow' THEN 2 ELSE 3 END;
