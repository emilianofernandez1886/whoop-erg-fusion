# Erg Mode: Concept2 Output Integration

| | |
|---|---|
| **Status** | Draft for discussion |
| **Area** | Strain & Training · Partner integrations |
| **Prototype** | This repo: matching, metrics and report built on one athlete's data + a synthetic dataset |
| **Last updated** | Dec 2026 |

> *Independent portfolio project, written in the style of an internal product spec. Not affiliated with or endorsed by WHOOP or Concept2.*

## TL;DR

Every rower hits weeks where the numbers stop moving. Strain looks the same, recovery looks the same, and it **feels like
a plateau**. Often it isn't: the same effort is quietly producing more power. WHOOP can't show that, because it measures
what training **costs** (heart rate, strain, recovery) but not what it **produced**. The erg measures exactly that: watts,
pace and meters, stroke by stroke.

**Erg Mode** pulls Concept2 Logbook results into WHOOP, links each one to the matching WHOOP rowing activity, and tells
the deeper story behind the strain number:

1. **Same effort, more output** (the hero card): at the same heart rate, how much more power do you produce than a few
   months ago? *"At 145 bpm you're holding 164 W. In August that effort got you 152 W."*
2. **Efficiency trend**: watts per heartbeat over time, within a session type.
3. **Strain vs. output**: how much strain each unit of real work costs.
4. **Durability**: heart-rate drift at constant power, on steady pieces where per-stroke HR exists.

A member *could* work this out by exporting two apps and lining sessions up by hand. Nobody does, so the progress stays
invisible. Erg Mode does it automatically and shows it in one picture.

**Bet:** members who can see that they're still improving, in the weeks when strain and recovery look flat, stay
motivated and stay subscribed.

## The member moment

*(Illustrative member, based on my own training.)*

> *"I've been doing the same steady 6k three times a week for two months. My strain is always about the same, my
> recovery's fine, and it feels like nothing's changing. Am I wasting my time?"*

Today WHOOP has no good answer: the strain is the same because the effort is the same. That's precisely the point,
and the answer is hiding in the erg data. If the same ~145 bpm now holds 164 W instead of 152 W, that member got
**7% fitter** without either app telling them. Erg Mode turns "am I stuck?" into "here's the proof you're not".


## Problem

HR-based strain can't tell a **hard** effort from an **efficient** one. Two sessions with the same strain can contain very
different amounts of work, and a fitter athlete earns *less* strain for the same work. That's progress, but today it can look
like a lazier day. For erg-heavy members (rowers, CrossFit, hybrid athletes), the number they care about most (split, watts,
meters) lives in a different app, and WHOOP's data can't answer "am I getting fitter?"

**Motivating example: one collegiate rower's real data (n = 1, 15 erg sessions, Nov–Dec 2026)**

- **Output fades inside a session, and HR can't show it.** In a 2x6000m (15 Dec), stroke rate *rose* in the second rep
  (19.6 → 21.2 spm) while power fell (132 → 126 W), so **work per stroke dropped 11%** (403 → 357 J). That's technique and
  fatigue information WHOOP has no way to see.
- **Erg sessions are often several pieces in one block.** **7 of 15 sessions** were back-to-back pieces: e.g. an easy 4:38 piece, a flat-out
  500m, then 7x500m, all within 55 minutes. A single WHOOP workout averages HR across all of them, which is correct for none.
- **Context neither device has.** 2 sessions were **arms-only rehab rows** after an injury. WHOOP saw normal rowing; the monitor
  saw slow watts. Only the athlete knew.
- **The erg side has no HR.** **0 of 15** sessions carried heart rate, because no strap was paired. WHOOP already has the athlete's
  HR. It just isn't connected to the output.

**What the fused data can show** (*illustrative: synthetic dataset in this repo, ~60 sessions over 24 weeks*): at the
**same heart rate, +10 W (+6.6%)** in recent steady pieces vs. the first half of the block (34 sessions, average HR in each
band within 0.5 bpm). Steady-state efficiency up **+12.6%** (142 → 166 W at 141 → 146 bpm). Two sessions WHOOP scored **6.3 vs 6.6** strain contained **77 vs 226 kJ**,
2.9x the work. Durability under 5% drift on 18/18 measurable steady pieces.

## Proposed solution

**V1 scope**
- **Connect Concept2**: one-time OAuth to the Concept2 Logbook (results + per-stroke data). Backfill 90 days.
- **Auto-link**: match each erg result to the overlapping WHOOP rowing activity (UTC-normalised, ±15 min tolerance, scored on
  overlap / start gap / duration / activity type). Below a confidence threshold, ask the member instead of guessing.
  On the synthetic dataset the prototype auto-linked 63 sessions with no implausible matches, and left 5 unmatched
  on purpose (band not worn, auto-detect drift beyond tolerance).
- **Multi-piece handling**: when several erg pieces fall in one WHOOP activity, show them as a stack. WHOOP HR-based metrics
  are only credited to a piece that's ≥ 80% of the erg time, so blended averages aren't shown as if they were exact.
- **Insight cards** (Strain tab, post-workout):
  - *Same effort, more output* (hero): "At 145 bpm you're now holding 164 W. In August, that effort got you 152 W (+7%)."
    Shown only once there are 2+ steady pieces at a similar HR in both an earlier and a recent window.
  - *Efficiency*: "You produced 4% more power per heartbeat than your 6-session average for steady pieces."
  - *Strain vs. output*: the member's own strain-vs-kJ curve, with today's session highlighted.
  - *Durability*: first-half vs. second-half watts/HR on steady pieces ≥ 20 min. Only shown with per-stroke HR, and the card
    prompts members to turn on **HR Broadcast** to the PM5 to unlock it.
- **Session type**: auto-classified (steady / intervals / test / other) from the workout structure and stroke rate, editable,
  with a free-text tag (e.g. "arms only", "technique").

**Out of scope for V1**: BikeErg/SkiErg (same API, V2), on-water rowing (NK/SpeedCoach), changing the strain algorithm,
coaching prescriptions.

**Cold-start rule:** trends only appear after **6 sessions of the same type**. Before that, cards show the raw session
comparison and say "building your baseline". No trend lines are drawn on noise.

## Target users

| Segment | Why they care | Signal in WHOOP data |
|---|---|---|
| Rowers (collegiate, masters, club) | Split/watts are the currency of selection; UT2 volume is huge | "Rowing" activities ≥ 2/week |
| CrossFit / functional fitness | Erg pieces inside WODs; benchmark tests (2k, 500m) | Rowing + Functional Fitness |
| Hybrid athletes (HYROX etc.) | Erg is a race station; pacing durability matters | Rowing + Running |

Sizing: % of active members with ≥ 2 Rowing activities in the last 30 days. That's an internal query; I'm not assuming a number here.

## Success metrics

| Type | Metric | Target (to set from baselines) |
|---|---|---|
| **Adoption** | % of eligible members who connect Concept2 within 30 days of the prompt | ≥ 25% |
| **Retention** (primary) | 8-week retention: still subscribed and active in week 8 | +1.0 pp vs control (ITT) |
| **Engagement** | Insight card view rate; tap-through to detail; HR Broadcast enabled after the durability prompt | Card viewed after ≥ 50% of linked sessions |
| **Quality** | Auto-link precision (user "wrong session" reports); % sessions needing manual link | ≥ 98% precision; ≤ 10% manual |

## A/B test design

- **Hypothesis:** showing erg members *what their training produced* (above all, more power at the same effort)
  increases 8-week retention, because progress becomes visible in exactly the weeks when strain and recovery look flat
  and members are most likely to think they've plateaued.
- **Unit & eligibility:** member-level randomization, 50/50, among members with ≥ 2 Rowing activities in the prior 30 days.
- **Treatment:** Concept2 connect prompt + Erg Mode cards. **Control:** current experience (no prompt).
- **Analysis:** **intent-to-treat** on assignment, not on "connected", because connecting is self-selected (keen members
  connect *and* retain). Report the effect among connectors separately as a CACE / IV estimate.
- **Primary metric:** 8-week retention. **Secondary:** weekly active days, rowing activities logged/week, card engagement.
- **Guardrails:** app crash/ANR rate, sync latency, support tickets about strain, "wrong session" reports, Concept2
  disconnect rate, battery complaints (HR Broadcast), and **no drop in strain-card engagement** (Erg Mode shouldn't cannibalise the core loop).

**Rough sample size** (two-proportion test, α = 0.05 two-sided, power 0.80; baseline 80% retention is a *placeholder*):

| Scenario | Effect on ITT | Members per arm |
|---|---|---|
| Everyone in treatment connects, +2 pp lift | +2.0 pp | ~6,000 |
| 50% connect, +2 pp among connectors | +1.0 pp | ~25,000 |
| 30% connect, +2 pp among connectors | +0.6 pp | ~69,000 |

Adoption dilution is the main driver: at 30% connection the test needs ~11x the sample. If the eligible population
can't supply it in ~8 weeks: (1) use CUPED with pre-period activity to cut variance; (2) make the connect flow
part of the treatment so adoption is high; or (3) make weekly active days the primary metric (more sensitive), keeping
retention as a longer-horizon readout.

## Risks & open questions

- **Partner/API:** Concept2 Logbook API terms, rate limits, per-stroke data availability, and whether results logged without
  ErgData (shared gym ergs, manual entries) are usable. In the prototype, 2 of 17 raw rows needed cleaning (a duplicate and an
  idle "monitor left running" row), and manual entries have no clock time, so they can't be auto-linked.
- **Timestamps:** Concept2's `Date` is the workout's **end**, in local time with no zone. Getting this wrong shifts every
  match by the session length. (Verified against upload timestamps in the prototype.)
- **HR quality:** wrist optical HR lags in short, sharp intervals. Efficiency is most trustworthy on steady pieces; interval
  cards need softer language.
- **Interpretation:** members may read "lower strain per kJ" as WHOOP undercounting. The copy has to frame it as fitness.
  And with small n, recovery-band comparisons can be confounded by training blocks, so they stay descriptive and never causal.
- **Open questions:** Should output feed *into* strain/recovery coaching (V2)? Should we own on-device HR → PM5 pairing UX?
  How should a shared/gym erg be attributed when there's no Logbook login?

## Appendix

Methodology for every metric (formula, rationale, caveats): [`docs/methodology.md`](methodology.md). The prototype pipeline,
SQL and report are in this repository; `make sample` reproduces the synthetic results above.
