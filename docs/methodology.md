# Methodology

How every number in this project is produced: the formula, why it matters, and where it can mislead.
The code is in `src/fusion/metrics.py` (Python) and `sql/views.sql` → `v_erg_metrics` (SQL). The two
implement the same arithmetic, and `metrics.py` checks that they agree on every run.

## Ground rules

- **WHOOP is the source of truth for heart rate.** Concept2 only has HR if a strap was paired or the
  WHOOP was broadcasting HR to the erg. In that case it is the same WHOOP sensor, just recorded per stroke.
- **n = 1, small sample.** This is one athlete with a few dozen sessions at most. Everything is
  descriptive: means, ranges and individual points. **No p-values and no fitted models.** With this
  little data, a "statistically significant" result would mostly reflect noise and confounding.
- **Metrics are only computed when the data honestly supports them.** Where it doesn't, the output
  says so (e.g. `decoupling_note = "no in-session HR"`) rather than approximating.
- **Compare like with like.** Efficiency is compared only within one session type.

## Joining the two data sources

| Step | Rule | Why |
|---|---|---|
| Timestamps | Everything converted to UTC; local time kept for display | Concept2 writes local time with no zone; WHOOP gives a per-row UTC offset. Handles travel and daylight saving. |
| Concept2 `Date` | Treated as the **end** of the workout; start = end − (work + rest) | Verified on the real export: the upload time (`Date Entered`, UTC) is always ~1 min after `Date`. |
| Matching | Time-window overlap with ±15 min tolerance, scored on overlap (50%), start gap (20%), duration similarity (15%) and WHOOP activity = rowing (15%). Minimum score 0.40. | WHOOP auto-detect start times drift. Details in `match.py`. |
| HR attribution | WHOOP's HR/strain are attributed to an erg piece only if it makes up **≥ 80%** of the erg time inside that WHOOP workout (`hr_attributable`) | A warm-up + 2k inside one WHOOP workout produces one blended average HR that's correct for neither piece. |

## 1. Efficiency Factor (EF), the core metric

**Formula:** `EF = average watts (Concept2) ÷ average heart rate (WHOOP)`, in watts per bpm.

**Why it matters:** heart rate tells you how hard your body is working, and watts tell you what you
got for it. If EF rises at the same kind of session, you're producing more power per heartbeat. That's
the clearest sign of improving aerobic fitness, and something neither device shows alone.

**Caveats**
- Only compare within a session type. EF at UT2 (~145 bpm) and EF in a 2k (~185 bpm) aren't comparable.
- WHOOP's average HR covers the whole WHOOP workout window, including rests between reps. So interval EF
  is "output per average heartbeat across the session", and is lower-quality than steady-state EF.
- Wrist-based optical HR lags on sharp changes in effort, which matters more for intervals than steady work.
- Heat, hydration, caffeine and drag-factor changes all move HR or watts slightly. With small n, one
  odd session can move a 3-session average noticeably.
- Trend summary (`01_ef_trend_by_type.sql`): average of the first 3 vs. the latest 3 sessions per type.
  It's flagged when a type has fewer than 6 sessions, because the two groups then overlap. The report adds
  a rolling 6-session average only once n ≥ 6.

## 2. Same effort, more output (the plateau test)

**Question:** when strain and recovery look flat for weeks, is the athlete actually stuck, or is the same effort quietly
producing more power?

**How it's computed** (`sql/analysis/08_same_effort_more_output.sql`):
1. Take steady pieces with attributable WHOOP HR (the same sessions EF uses).
2. Group them into **5-bpm bands of WHOOP average HR** (140–144, 145–149, ...). Inside a band the effort is roughly the
   same, so a change in watts is a change in fitness, not in how hard the athlete tried.
3. Split the block in half by date: **earlier** vs **recent**.
4. Per band: average watts in each half, the change in W and %, and the average HR in each half as a check that effort
   really was matched (on the synthetic data it moves ≤ 0.5 bpm).
5. Headline: the bands' % changes pooled, weighted by sessions per band.

**Why it matters:** this is the product idea in one number. EF (section 1) says the same thing as a ratio, but "at
145 bpm you now hold 164 W instead of 152 W" is what a rower actually feels. A member could piece it together by hand
from two apps; the point is that nobody does, so the progress stays invisible.

**Caveats**
- Heart rate stands in for perceived effort. This project deliberately doesn't use the WHOOP Journal, and HR is moved by
  heat, caffeine, sleep and illness, so a band is "similar physiological load", not "felt identical".
- Steady pieces only: interval averages include the rests, so their HR isn't comparable.
- A band is shown only with **2+ sessions in each half**, and flagged *thin* under 3. Bands with too few sessions are
  dropped, not padded. Means only, no p-values, no fitted trend.
- Splitting at the midpoint date is a simple, explainable choice. It assumes the block is one continuous phase; a long
  break or injury in the middle would muddy it.
- Different piece lengths can sit in the same band (a 6k and a 12k at 145 bpm). That's intended (same effort), but a
  shift towards longer pieces over the block could slightly lower watts at the same HR, so the estimate is conservative
  rather than flattering.

## 3. Work done (kJ)

**Formula:** `work_kJ = average watts × work seconds ÷ 1000`. Rest time is excluded.

**Why it matters:** it's the actual mechanical output of a session, the "how much did I do" that WHOOP
can't see.

**Caveats:** Concept2 watts come from flywheel speed and are reliable. They're independent of drag factor
by design, though drag factor changes how a given wattage feels.

## 4. Strain per kJ

**Formula:** `strain_per_kJ = WHOOP activity strain ÷ work_kJ`. Only for `hr_attributable` sessions.

**Why it matters:** it's how much physiological cost each unit of real work carries. For the same work,
lower strain means you're fitter or fresher.

**Caveats:** WHOOP strain is a **nonlinear, saturating 0–21 scale**. Going from 18 to 19 takes far more
than going from 4 to 5, so strain per kJ falls as sessions get bigger even at constant fitness. That's
why it's never shown as a single number: `02_strain_vs_work.sql` and the report show **the curve**
(strain against kJ, by session type). Only compare sessions of similar size and type.

## 5. Aerobic decoupling (Pa:HR)

**Formula:** for a steady piece, split the working strokes into first and second halves (by time), then
`decoupling % = (EF₁ − EF₂) ÷ EF₁ × 100`, where EF = mean watts ÷ mean HR within each half.

**Why it matters:** if HR creeps up while output stays the same (cardiac drift), the aerobic system is
struggling to hold the effort. **Under 5%** is the usual threshold for good aerobic durability.

**Rules and caveats**
- **Needs per-stroke heart rate.** WHOOP's CSV export has no in-session HR series, only averages and zone %.
  So decoupling only exists when HR was broadcast to the erg (WHOOP's Heart Rate Broadcast, paired to the PM5).
  Otherwise the session is skipped with a reason, and nothing is estimated.
- Steady pieces only. Intervals have built-in rest, so first-half vs. second-half doesn't mean anything there.
- The first 5 minutes are dropped, because HR is still climbing to steady state and that would fake a big
  decoupling. At least 15 minutes must remain.
- Rest strokes (paddling between reps of e.g. a 2x6000m) are excluded.
- A deliberate negative split (raising watts in the second half) lowers the number. Read it together with pacing.

## 6. HR zone distribution vs. output

**What:** WHOOP's % of workout time in each HR zone (zones 1–5 = 50–60% … 90–100% of max HR), shown next to
that session's watts and pace. `pct_zone3_plus` = share of time in zone 3 or above.

**Why it matters:** it checks whether "easy" sessions really are easy, and shows what pace a given zone buys
you over time.

**Caveats:** zones depend on the max HR WHOOP has calibrated for you, and they cover the whole WHOOP workout
window (rests included).

## 7. Session classification

One function, `classify_session()`, with rules applied in order:

| Shape | Rule | Type |
|---|---|---|
| Single piece | Standard test distance (500/1000/2000/5000/6000 m) at ≥ 26 spm | `test` |
| Single piece | ≥ 15 min at ≤ 24 spm | `steady` |
| Single piece | Anything else (warm-ups, cool-downs, short easy pieces) | `other` |
| Several reps | Reps ≥ 8 min each at ≤ 22 spm (e.g. 2x6000m, 3x3000m) | `steady` |
| Several reps | Everything else (6x500m, 4x1000m, ...) | `intervals` |
| Unparseable description | — | `other` |

**Overrides:** `data/session_type_overrides.csv` (columns `concept2_id, session_type`, optional `note`) beats the rules. For
example, a 30-minute test at rate 20 looks like steady work to the rules. Each row records `type_source`
(`rules` or `manual`) and `type_note` (why it was overridden). Real example: two easy 2000m pieces
in Nov 2026 were **arms-only rows during injury rehab**. They're tagged `other` with that note, because
arms-only watts aren't comparable to full-stroke rowing.

`other` is a catch-all (warm-ups, cool-downs, arms-only, odd pieces), not a coherent group, so it's
left out of the efficiency-trend and strain-vs-work comparisons. Steady pieces aren't split into UT2/UT1 yet, because that needs a reliable max HR or
lactate anchor.

## 8. Recovery context

**What:** for steady pieces, EF grouped by that morning's WHOOP recovery band (green ≥ 67%, yellow 34–66%,
red ≤ 33%), with n, mean and range per band. The report shows every individual point plus the band mean.

**Caveats:** no p-values. Bands with fewer than 5 sessions are flagged "too few to compare". There's also
confounding: recovery tends to be lower after hard training blocks, which is often when fitness is
changing too, so a band difference can partly be a time trend.

## 9. Lift-day spillover

**What:** steady-piece EF grouped by lifting context. Did a WHOOP lifting workout end earlier the same day,
happen the day before, or neither? The difference is shown against no-lift days.

**Caveats:** lifting usually falls on fixed weekdays, so this is confounded with which steady session falls
on which day (e.g. a long weekend piece always following a Friday lift). Descriptive only.

## Training-load context (used in the fused view)

- `strain_avg_prior_7d` / `strain_avg_prior_28d`: mean WHOOP day strain over the previous 7 / 28 days,
  **excluding the session day itself**. Missing days stay missing (date-based window), and
  `days_logged_prior_*` shows how full each window is.
- `strain_7d_vs_28d`: recent vs. longer-term load. It's only shown once at least 21 of the 28 days have data.
