-- =====================================================================
-- 00_data_coverage.sql
-- Question: how much usable data do we have each month?
--
-- Read this before trusting any other analysis: it shows how many erg
-- sessions were logged, how many could be linked to WHOOP, and how many
-- carry the extras some metrics need (WHOOP HR we can attribute,
-- per-stroke data, per-stroke heart rate).
-- =====================================================================
WITH per_session AS (
    SELECT
        e.concept2_id,
        date_trunc('month', e.session_date_local)          AS month,
        e.work_distance_m,
        COALESCE(m.matched, FALSE)                          AS matched,
        COALESCE(f.hr_attributable, FALSE)                  AS hr_attributable,
        e.has_stroke_data,
        EXISTS (SELECT 1 FROM erg_strokes s
                WHERE s.concept2_id = e.concept2_id AND s.c2_hr IS NOT NULL) AS has_stroke_hr
    FROM erg_sessions e
    LEFT JOIN session_matches m USING (concept2_id)
    LEFT JOIN v_erg_fused     f USING (concept2_id)
    WHERE e.keep
)
SELECT
    strftime(month, '%Y-%m')                     AS month,
    count(*)                                     AS erg_sessions,
    sum(work_distance_m)::BIGINT                 AS meters,
    count(*) FILTER (WHERE matched)              AS matched_to_whoop,
    count(*) FILTER (WHERE hr_attributable)      AS with_usable_whoop_hr,
    count(*) FILTER (WHERE has_stroke_data)      AS with_stroke_data,
    count(*) FILTER (WHERE has_stroke_hr)        AS with_stroke_hr
FROM per_session
GROUP BY month
ORDER BY month;
