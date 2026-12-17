-- =====================================================================
-- 08_same_effort_more_output.sql
-- Question: at the SAME effort, am I producing more power than I used to?
--
-- The plateau test. Strain and recovery can look flat for weeks while
-- fitness is still improving. Here "effort" is WHOOP's average heart rate
-- for the piece, grouped into 5-bpm bands. Inside each band the effort
-- is roughly the same, so if the watts go up, that's fitness, not trying
-- harder.
--
-- Steady pieces only (intervals average in their rests, so their HR isn't
-- comparable). The block is split in half by date: "earlier" vs "recent".
-- A band is only shown when it has 2+ sessions in BOTH halves; fewer than
-- 3 in either half is flagged as thin. Means only, no p-values.
-- =====================================================================
WITH steady AS (
    SELECT session_date_local, whoop_avg_hr, avg_watts
    FROM v_erg_metrics
    WHERE session_type = 'steady' AND ef IS NOT NULL      -- ef needs both watts and attributable WHOOP HR
),
span AS (
    SELECT min(session_date_local) AS first_day,
           min(session_date_local) + ((max(session_date_local) - min(session_date_local)) // 2)::INTEGER AS midpoint
    FROM steady
),
tagged AS (
    SELECT s.*,
           (floor(whoop_avg_hr / 5) * 5)::INTEGER                           AS hr_band_lo,
           CASE WHEN session_date_local < span.midpoint THEN 'earlier' ELSE 'recent' END AS period
    FROM steady s, span
),
by_band AS (
    SELECT
        hr_band_lo,
        hr_band_lo + 4                                                     AS hr_band_hi,
        count(*) FILTER (period = 'earlier')                               AS n_earlier,
        count(*) FILTER (period = 'recent')                                AS n_recent,
        avg(avg_watts) FILTER (period = 'earlier')                         AS watts_earlier,
        avg(avg_watts) FILTER (period = 'recent')                          AS watts_recent,
        avg(whoop_avg_hr) FILTER (period = 'earlier')                      AS hr_earlier,
        avg(whoop_avg_hr) FILTER (period = 'recent')                       AS hr_recent
    FROM tagged
    GROUP BY hr_band_lo
)
SELECT
    hr_band_lo, hr_band_hi, n_earlier, n_recent,
    round(watts_earlier, 1)                                                AS watts_earlier,
    round(watts_recent, 1)                                                 AS watts_recent,
    round(watts_recent - watts_earlier, 1)                                 AS watts_change,
    round(100 * (watts_recent / watts_earlier - 1), 1)                     AS pct_change,
    round(hr_earlier, 1)                                                   AS hr_earlier,   -- check: effort really matched?
    round(hr_recent, 1)                                                    AS hr_recent,
    least(n_earlier, n_recent) < 3                                         AS thin,
    (SELECT first_day FROM span)                                           AS first_day,
    (SELECT midpoint FROM span)                                            AS midpoint
FROM by_band
WHERE n_earlier >= 2 AND n_recent >= 2
ORDER BY hr_band_lo;
