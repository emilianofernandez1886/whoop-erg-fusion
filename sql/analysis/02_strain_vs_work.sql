-- =====================================================================
-- 02_strain_vs_work.sql
-- Question: how much WHOOP strain does a unit of real work cost?
--
-- WHOOP strain is a saturating 0-21 scale: the 10th point is much harder
-- to earn than the 2nd. So strain per kJ is NOT constant; it falls as
-- sessions get bigger. Instead of one ratio we show the curve: average
-- strain in bands of work done, per session type.
-- =====================================================================
SELECT
    session_type,
    (floor(work_kj / 100) * 100)::INTEGER                  AS kj_band_from,
    (floor(work_kj / 100) * 100 + 100)::INTEGER            AS kj_band_to,
    count(*)                                               AS sessions,
    round(avg(whoop_strain), 1)                            AS avg_strain,
    round(avg(strain_per_kj) * 100, 2)                     AS strain_per_100kj
FROM v_erg_metrics
WHERE strain_per_kj IS NOT NULL
  AND session_type <> 'other'   -- 'other' is a catch-all (warm-ups, arms-only, ...), not a comparable group
GROUP BY ALL
ORDER BY session_type, kj_band_from;
