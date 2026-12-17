-- =====================================================================
-- 03_zones_vs_output.sql
-- Question: where does each kind of session put my heart rate, and what
-- output do I get for it?
--
-- WHOOP zone % (share of workout time in each HR zone) next to Concept2
-- pace and watts. Steady work should sit mostly in zones 2-3; if it
-- creeps into 4+, the "easy" sessions aren't easy.
-- =====================================================================
SELECT
    session_type,
    count(*)                                                        AS sessions,
    round(avg(avg_watts))                                           AS avg_watts,
    printf('%d:%04.1f', floor(avg(pace_s_per_500m) / 60)::INTEGER,
           avg(pace_s_per_500m) % 60)                               AS avg_pace_500m,
    round(avg(whoop_avg_hr))                                        AS avg_hr,
    round(avg(zone1_pct)) AS z1_pct, round(avg(zone2_pct)) AS z2_pct, round(avg(zone3_pct)) AS z3_pct,
    round(avg(zone4_pct)) AS z4_pct, round(avg(zone5_pct)) AS z5_pct
FROM v_erg_metrics
WHERE hr_attributable
GROUP BY session_type
ORDER BY session_type;
