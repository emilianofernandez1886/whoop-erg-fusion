"""Generate SYNTHETIC WHOOP + Concept2 exports so the public repo runs end to end.

Nothing here comes from real personal data. It writes files in the same raw
formats the ingest scripts read, into data/sample/raw/:

  concept2/concept2-season-sample.csv     same headers as the real Logbook export
  concept2/concept2-result-<id>.csv       per-stroke files for some sessions
  whoop/physiological_cycles.csv, sleeps.csv, workouts.csv

The WHOOP headers follow WHOOP's documented CSV export, but they have NOT yet
been checked against a real export in this project. Re-check them when the
real files arrive (`make inspect`).

The simulated athlete is a lightweight rower over 24 weeks (Jun-Nov 2026, so
it crosses the US daylight-saving change). Built-in "truths" the analysis
should be able to recover:
  * Steady-state efficiency (watts per bpm) improves ~14% over the block.
  * Low recovery costs a little efficiency; so does a lift the day before.
  * Cardiac drift (aerobic decoupling) on steady pieces shrinks from ~7% to ~2%.
  * HR broadcast to the erg is only "switched on" for the last ~10 weeks.
Deliberate messiness, to exercise the cleaning and matching code:
  * WHOOP auto-detect drift of a few minutes, two sessions drifting ~22 min
  * warm-up + main piece = two erg sessions inside ONE WHOOP workout
  * erg sessions with no WHOOP workout (band not worn), on-water rows with no erg
  * a manual duplicate entry, a manual entry with no watts, an idle "junk" row
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from fusion.ingest_concept2 import parse_description, watts_from_pace

OUT = Path("data/sample/raw")
TZ = ZoneInfo("America/New_York")
START = date(2026, 6, 1)  # a Monday
WEEKS = 24
HR_MAX, RHR = 200, 50
SEED = 7

rng = np.random.default_rng(SEED)


# ---------------------------------------------------------------- physiology
def trimp(minutes: float, hr: float) -> float:
    """Banister training impulse: time weighted by an exponential of HR reserve."""
    hrr = max(0.0, (hr - RHR) / (HR_MAX - RHR))
    return minutes * hrr * math.exp(1.92 * hrr)


def load_to_strain(load: float) -> float:
    """Map load onto a 0-21 scale that saturates, like WHOOP strain does."""
    return round(21 * (1 - math.exp(-load / 130)), 1)


def zone_pcts(mean_hr: float, sd: float) -> list[float]:
    """% time in WHOOP zones 1-5 (50-60 ... 90-100% of max HR), HR ~ Normal(mean, sd)."""
    cdf = lambda x: 0.5 * (1 + math.erf((x - mean_hr) / (sd * math.sqrt(2))))
    edges = [0.5, 0.6, 0.7, 0.8, 0.9, 1.01]
    return [round(100 * (cdf(HR_MAX * b) - cdf(HR_MAX * a)), 1) for a, b in zip(edges, edges[1:])]


def steady_hr_curve(seconds: int, target_hr: float, drift: float) -> np.ndarray:
    """Second-by-second HR for a steady piece: quick rise at the start, then linear
    cardiac drift. Second-half / first-half HR ends up ~ (1 + drift)."""
    t = np.arange(seconds)
    onset = 1 - 0.25 * np.exp(-t / 45)
    hr_ss = target_hr / (1 + drift)
    return hr_ss * onset * (1 + 2 * drift * t / seconds) + rng.normal(0, 1.2, seconds)


def velocity(watts: float) -> float:
    """m/s from watts (inverse of the Concept2 pace formula)."""
    return (watts / 2.80) ** (1 / 3)


# ---------------------------------------------------------------- formatting
def clock(seconds: float) -> str:
    """3360.8 -> '56:00.8', 3735 -> '1:02:15.0' (Concept2 style)."""
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:04.1f}" if h else f"{int(m)}:{s:04.1f}"


def utc_offset_label(local: datetime) -> str:
    off = local.replace(tzinfo=TZ).utcoffset()
    sign = "-" if off < timedelta(0) else "+"
    hours, minutes = divmod(abs(int(off.total_seconds())) // 60, 60)
    return f"UTC{sign}{hours:02d}:{minutes:02d}"


def to_utc(local: datetime) -> datetime:
    return local.replace(tzinfo=TZ).astimezone(ZoneInfo("UTC")).replace(tzinfo=None)


fmt = lambda dt: dt.strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- one erg piece
def simulate_piece(desc: str, watts: float, rate: int, start: datetime,
                   hr_curve: np.ndarray | None, want_strokes: bool) -> tuple[dict, pd.DataFrame | None]:
    """Build one Concept2 session (summary row + optional stroke table)."""
    plan = parse_description(desc)
    n_reps = plan["n_reps"] or 1
    rest = plan["planned_rest_s"] or 0
    # Reps build slightly (negative split) around the target average.
    rep_watts = [watts * (1 + 0.008 * (i - (n_reps - 1) / 2) + rng.normal(0, 0.008)) for i in range(n_reps)]
    reps = []
    for w in rep_watts:
        v = velocity(w)
        if plan["rep_distance_m"]:
            reps.append((plan["rep_distance_m"] / v, plan["rep_distance_m"], w))
        else:
            reps.append((plan["rep_time_s"], round(plan["rep_time_s"] * v), w))
    work_s = sum(r[0] for r in reps)
    work_m = sum(r[1] for r in reps)
    rest_s = rest * n_reps if n_reps > 1 else 0  # Logbook counts the rest after the last rep too
    pace = work_s / work_m * 500

    strokes = []
    if want_strokes:
        elapsed0 = 0.0
        for rep_no, (rep_s, rep_m, w) in enumerate(reps, start=1):
            t = dist = 0.0
            first = True
            while dist < rep_m:
                dt = 60 / rate * (1 + rng.normal(0, 0.04))
                sw = w * (1 + rng.normal(0, 0.05))
                t += dt
                dist += velocity(sw) * dt
                hr = hr_curve[min(int(elapsed0 + t), len(hr_curve) - 1)] if hr_curve is not None else None
                strokes.append([round(t, 1), round(min(dist, rep_m + 8), 1), 0.0 if first else round(500 / velocity(sw), 1),
                                None if first else round(sw), None if first else round(4 * sw * 0.8604 + 300),
                                None if first else rate + int(rng.integers(-1, 2)), None if hr is None else round(hr)])
                first = False
            if plan["rep_distance_m"] and rep_no < n_reps:  # paddling into the rest, like the real files
                for _ in range(int(rng.integers(1, 4))):
                    t += 3
                    dist += 6
                    strokes.append([round(t, 1), round(dist, 1), 190.0, 52, 480, rate, None])
            elapsed0 += rep_s + rest
    stroke_df = None
    if strokes:
        stroke_df = pd.DataFrame(strokes, columns=["Time (seconds)", "Distance (meters)", "Pace (seconds)",
                                                   "Watts", "Cal/Hr", "Stroke Rate", "Heart Rate"])
        stroke_df.insert(0, "Number", range(1, len(stroke_df) + 1))

    end = start + timedelta(seconds=work_s + rest_s)
    avg_w = watts_from_pace(pace)
    summary = {
        "Date": fmt(end),  # Concept2 stamps the END of the workout, in local time
        "Description": desc,
        "Work Time (Formatted)": clock(work_s), "Work Time (Seconds)": round(work_s, 1),
        "Rest Time (Formatted)": clock(rest_s) if rest_s else None, "Rest Time (Seconds)": rest_s or None,
        "Work Distance": int(work_m), "Rest Distance": int(rng.integers(10, 40) * (n_reps - 1)) if rest_s else None,
        "Stroke Rate/Cadence": rate, "Stroke Count": len(strokes) if strokes else int(rate * work_s / 60),
        "Pace": clock(pace), "Avg Watts": round(avg_w),
        "Cal/Hour": round(4 * avg_w * 0.8604 + 300), "Total Cal": round((4 * avg_w * 0.8604 + 300) * work_s / 3600),
        "Avg Heart Rate": round(float(np.mean(stroke_df["Heart Rate"]))) if stroke_df is not None and hr_curve is not None else None,
        "Drag Factor": int(rng.normal(118, 3)),
        "Age": 21, "Weight": "Lwt", "Type": "RowErg", "Ranked": "No", "Comments": None,
        "Date Entered": fmt(to_utc(end) + timedelta(seconds=int(rng.integers(40, 90)))),  # live ErgData sync
        "_start": start, "_end": end, "_work_s": work_s,
    }
    return summary, stroke_df


# ---------------------------------------------------------------- main loop
def generate() -> None:
    c2_rows, stroke_files, workouts, cycles, sleeps = [], {}, [], [], []
    day_strain = {START - timedelta(days=1): 10.0}
    lift_days: set[date] = set()
    n_days = WEEKS * 7
    on_water_days = set(rng.choice(range(6, n_days, 7), size=4, replace=False))  # a few Sundays
    drift_big = set(rng.choice(range(n_days), size=2, replace=False))

    for i in range(n_days):
        d = START + timedelta(days=i)
        p = i / (n_days - 1)  # progress through the block, 0 -> 1
        week, dow = divmod(i, 7)

        # ---- last night's sleep -> today's recovery
        onset = datetime.combine(d - timedelta(days=1), datetime.min.time()) + timedelta(hours=23, minutes=float(rng.normal(15, 30)))
        wake = datetime.combine(d, datetime.min.time()) + timedelta(hours=7, minutes=float(rng.normal(5, 35)))
        in_bed = (wake - onset).total_seconds() / 60
        eff = float(np.clip(rng.normal(90, 3), 78, 98))
        asleep = in_bed * eff / 100
        need = 510 + 25 * (day_strain[d - timedelta(days=1)] - 10)
        perf = float(min(100, 100 * asleep / need))
        recovery = float(np.clip(60 - 2.2 * (day_strain[d - timedelta(days=1)] - 11) + 0.35 * (perf - 85) + rng.normal(0, 14), 8, 99))
        hrv = recovery * 0.5 + 55 + rng.normal(0, 6)
        rhr = RHR + 6 - recovery * 0.08 + rng.normal(0, 1.5)
        sleeps.append({"Cycle start time": fmt(onset), "Cycle end time": None, "Cycle timezone": utc_offset_label(onset),
                       "Sleep onset": fmt(onset), "Wake onset": fmt(wake), "Sleep performance %": round(perf),
                       "Respiratory rate (rpm)": round(rng.normal(14.6, 0.4), 1), "Asleep duration (min)": round(asleep),
                       "In bed duration (min)": round(in_bed), "Light sleep duration (min)": round(asleep * 0.52),
                       "Deep (SWS) duration (min)": round(asleep * 0.22), "REM duration (min)": round(asleep * 0.26),
                       "Awake duration (min)": round(in_bed - asleep), "Sleep need (min)": round(need),
                       "Sleep debt (min)": round(max(0, need - asleep) * 0.5), "Sleep efficiency %": round(eff),
                       "Sleep consistency %": int(rng.integers(60, 92)), "Nap": False})
        if rng.random() < 0.05:  # the odd afternoon nap
            nap = datetime.combine(d, datetime.min.time()) + timedelta(hours=14)
            sleeps.append({**sleeps[-1], "Sleep onset": fmt(nap), "Wake onset": fmt(nap + timedelta(minutes=35)),
                           "Asleep duration (min)": 30, "In bed duration (min)": 35, "Nap": True})

        # ---- today's training
        loads, plan = [], []
        if dow in (1, 4):  # Tue/Fri lift
            plan.append(("lift", None))
        test_week = week in (3, 9, 15, 21)
        if dow == 0:
            plan.append(("steady", rng.choice(["6000m row", "30:00 row", "3x3000m/3:00r row"])))
        elif dow == 2:
            desc = "2000m row" if test_week else ("500m row" if week == 12 else
                   rng.choice(["6x500m/3:00r row", "8x500m/2:00r row", "4x1000m/4:00r row", "5x250m/2:00r row"]))
            plan.append(("test" if (test_week or week == 12) else "intervals", desc))
        elif dow == 5:
            plan.append(("steady", rng.choice(["12000m row", "2x6000m/2:00r row", "6000m row"])))
        elif i in on_water_days:
            plan.append(("water", None))

        for kind, desc in plan:
            if kind == "lift":
                st = datetime.combine(d, datetime.min.time()) + timedelta(hours=17, minutes=float(rng.normal(0, 10)))
                hr = rng.normal(112, 5)
                loads.append(trimp(60, hr))
                workouts.append(_whoop_workout(st, st + timedelta(minutes=62), "Weightlifting", hr, 12, loads[-1]))
                lift_days.add(d)
                continue
            if kind == "water":
                st = datetime.combine(d, datetime.min.time()) + timedelta(hours=8)
                hr = rng.normal(140, 5)
                loads.append(trimp(80, hr))
                workouts.append(_whoop_workout(st, st + timedelta(minutes=80), "Rowing", hr, 12, loads[-1]))
                continue
            if rng.random() < 0.12:  # skipped session
                continue

            hour = {"steady": 8.5 if dow == 0 else 9.5}.get(kind, 17.5)
            start = datetime.combine(d, datetime.min.time()) + timedelta(hours=hour, minutes=float(rng.normal(0, 12)))
            ef_mult = (1 + 0.0006 * (recovery - 67)) * (0.985 if (d - timedelta(days=1)) in lift_days else 1.0)
            pieces, hr_curve = [], None

            if kind in ("intervals", "test"):
                warm_up = kind == "test" or rng.random() < 0.25
                if warm_up:  # separate short erg piece, same WHOOP workout
                    s, _ = simulate_piece("1000m row", rng.normal(118, 5), 18, start, None, False)
                    pieces.append(s)
                    start = s["_end"] + timedelta(minutes=float(rng.uniform(3, 6)))
                if kind == "intervals":
                    watts, rate, hr = (265 + 35 * p) * ef_mult + rng.normal(0, 6), int(rng.integers(26, 31)), rng.normal(160, 4)
                elif desc == "2000m row":
                    watts, rate, hr = (305 + 30 * p) * ef_mult + rng.normal(0, 4), int(rng.integers(31, 34)), rng.normal(183, 3)
                else:
                    watts, rate, hr = 420 + rng.normal(0, 8), 36, rng.normal(172, 4)
                s, strokes = simulate_piece(desc, watts, rate, start, None, rng.random() < 0.3)
                pieces.append(s)
                main_minutes = (s["_end"] - s["_start"]).total_seconds() / 60
                wu_minutes = (s["_start"] - pieces[0]["_start"]).total_seconds() / 60
                whoop_hr = (hr * main_minutes + 132 * wu_minutes) / (main_minutes + wu_minutes)
                sd = 14
                loads.append(trimp(main_minutes, hr) + trimp(wu_minutes, 132))
            else:  # steady
                plan_d = parse_description(desc)
                est_s = (plan_d["rep_time_s"] or 0) * (plan_d["n_reps"] or 1) or \
                        (plan_d["rep_distance_m"] * (plan_d["n_reps"] or 1)) / velocity(165)
                est_s += (plan_d["planned_rest_s"] or 0) * (plan_d["n_reps"] or 1)
                drift = max(0.0, 0.07 - 0.05 * p + rng.normal(0, 0.01))
                hr_curve = steady_hr_curve(int(est_s) + 120, rng.normal(145, 4), drift)
                whoop_hr = float(hr_curve[: int(est_s)].mean())
                watts = (1.02 + 0.14 * p) * ef_mult * whoop_hr * (1 + rng.normal(0, 0.012))
                broadcast_on = p > 0.58
                s, strokes = simulate_piece(desc, watts, int(rng.integers(18, 21)), start,
                                            hr_curve if broadcast_on else None, p > 0.4)
                pieces.append(s)
                main_minutes = (s["_end"] - s["_start"]).total_seconds() / 60
                sd = 7
                loads.append(trimp(main_minutes, whoop_hr))

            for s in pieces:
                s["Log ID"] = 900_000_000 + len(c2_rows)
                c2_rows.append(s)
            if strokes is not None:
                stroke_files[pieces[-1]["Log ID"]] = strokes

            # WHOOP's view of the same session: one workout spanning all pieces,
            # with auto-detect drift; occasionally the band wasn't worn.
            if rng.random() < 0.06:
                continue
            drift_min = 22 if i in drift_big else rng.normal(2, 3)
            w_start = pieces[0]["_start"] + timedelta(minutes=float(drift_min))
            w_end = pieces[-1]["_end"] + timedelta(minutes=float(rng.normal(2, 2)))
            workouts.append(_whoop_workout(w_start, w_end, "Rowing", whoop_hr + rng.normal(0, 1), sd, loads[-1]))

        strain = load_to_strain(30 + sum(loads)) + round(rng.normal(0, 0.4), 1)
        day_strain[d] = strain
        next_onset = onset + timedelta(days=1)
        cycles.append({"Cycle start time": fmt(onset), "Cycle end time": fmt(next_onset) if i < n_days - 1 else None,
                       "Cycle timezone": utc_offset_label(onset), "Recovery score %": round(recovery),
                       "Resting heart rate (bpm)": round(rhr), "Heart rate variability (ms)": round(hrv),
                       "Skin temp (celsius)": round(rng.normal(33.6, 0.3), 2), "Blood oxygen %": round(rng.normal(96.3, 0.6), 1),
                       "Day Strain": strain, "Energy burned (cal)": round(2300 + 60 * strain),
                       "Max HR (bpm)": int(140 + 3 * strain), "Average HR (bpm)": int(64 + strain * 0.8),
                       **{k: v for k, v in sleeps[-1 if not sleeps[-1]["Nap"] else -2].items()
                          if k not in ("Cycle start time", "Cycle end time", "Cycle timezone", "Nap")}})

    # ---- deliberate messiness in the Concept2 log
    c2 = pd.DataFrame(c2_rows)
    steady_30 = c2[c2["Description"] == "30:00 row"].iloc[len(c2[c2["Description"] == "30:00 row"]) // 2]
    manual_dup = {**steady_30.to_dict(), "Log ID": 999_000_001,
                  "Date": steady_30["_start"].strftime("%Y-%m-%d 00:00:00"), "Description": "30:00.0 row",
                  "Stroke Rate/Cadence": None, "Stroke Count": None, "Drag Factor": None,
                  "Comments": "typed in from the monitor", "Date Entered": fmt(to_utc(steady_30["_end"]) + timedelta(hours=3))}
    manual_no_watts = {**steady_30.to_dict(), "Log ID": 999_000_002, "Date": "2026-08-14 00:00:00",
                       "Description": "5000m row", "Work Time (Formatted)": "19:58.0", "Work Time (Seconds)": 1198.0,
                       "Work Distance": 5000, "Pace": "1:59.8", "Avg Watts": None, "Stroke Rate/Cadence": None,
                       "Stroke Count": None, "Drag Factor": None, "Avg Heart Rate": None, "Comments": None,
                       "Date Entered": "2026-08-15 01:10:00"}
    junk = {**steady_30.to_dict(), "Log ID": 999_000_003, "Date": "2026-10-03 18:40:00", "Description": "14:12 row",
            "Work Time (Formatted)": "14:12.0", "Work Time (Seconds)": 852.0, "Work Distance": 310,
            "Pace": "11:27.1", "Avg Watts": 1, "Stroke Rate/Cadence": 11, "Stroke Count": 40,
            "Avg Heart Rate": None, "Date Entered": "2026-10-03 22:41:10"}
    c2 = pd.concat([c2, pd.DataFrame([manual_dup, manual_no_watts, junk])], ignore_index=True)
    # WHOOP did see the manual 5k (as a workout), which will be unmatched on the erg side
    workouts.append(_whoop_workout(datetime(2026, 8, 14, 18, 5), datetime(2026, 8, 14, 18, 27), "Rowing", 158, 7, trimp(22, 158)))

    # ---- write files
    for old in OUT.glob("*/*.csv"):  # start clean so stale stroke files don't linger
        old.unlink()
    (OUT / "concept2").mkdir(parents=True, exist_ok=True)
    (OUT / "whoop").mkdir(parents=True, exist_ok=True)
    c2_cols = ["Log ID", "Date", "Description", "Work Time (Formatted)", "Work Time (Seconds)", "Rest Time (Formatted)",
               "Rest Time (Seconds)", "Work Distance", "Rest Distance", "Stroke Rate/Cadence", "Stroke Count", "Pace",
               "Avg Watts", "Cal/Hour", "Total Cal", "Avg Heart Rate", "Drag Factor", "Age", "Weight", "Type",
               "Ranked", "Comments", "Date Entered"]
    c2 = c2.sort_values("Date", ascending=False)  # newest first, like the real export
    int_cols = ["Rest Time (Seconds)", "Rest Distance", "Stroke Rate/Cadence", "Stroke Count",
                "Avg Watts", "Avg Heart Rate", "Drag Factor"]
    c2[int_cols] = c2[int_cols].round().astype("Int64")  # whole numbers with blanks, as in the real file
    c2[c2_cols].to_csv(OUT / "concept2" / "concept2-season-sample.csv", index=False)
    for log_id, df in stroke_files.items():
        df.to_csv(OUT / "concept2" / f"concept2-result-{log_id}.csv", index=False)
    pd.DataFrame(workouts).sort_values("Workout start time").to_csv(OUT / "whoop" / "workouts.csv", index=False)
    pd.DataFrame(cycles).to_csv(OUT / "whoop" / "physiological_cycles.csv", index=False)
    pd.DataFrame(sleeps).to_csv(OUT / "whoop" / "sleeps.csv", index=False)
    # Example manual override: link the manual 5k (no clock time) to its WHOOP workout.
    pd.DataFrame([{"concept2_id": 999_000_002, "whoop_workout_start": "2026-08-14 18:05"}]).to_csv(
        OUT.parent / "manual_matches.csv", index=False)
    print(f"concept2 sessions: {len(c2)}  stroke files: {len(stroke_files)}  "
          f"whoop workouts: {len(workouts)}  cycles: {len(cycles)}  sleeps: {len(sleeps)}  -> {OUT}/")


def _whoop_workout(start: datetime, end: datetime, activity: str, hr: float, sd: float, load: float) -> dict:
    minutes = (end - start).total_seconds() / 60
    z = zone_pcts(hr, sd)
    cycle_start = datetime.combine(start.date() - timedelta(days=1), datetime.min.time()) + timedelta(hours=23)
    return {"Cycle start time": fmt(cycle_start), "Cycle end time": fmt(cycle_start + timedelta(days=1)),
            "Cycle timezone": utc_offset_label(start), "Workout start time": fmt(start), "Workout end time": fmt(end),
            "Duration (min)": round(minutes), "Activity name": activity, "Activity Strain": load_to_strain(load),
            "Energy burned (cal)": round(minutes * (0.1 * hr - 4)), "Max HR (bpm)": int(hr + 2 * sd + rng.integers(0, 5)),
            "Average HR (bpm)": round(hr), **{f"HR Zone {k} %": z[k - 1] for k in range(1, 6)}, "GPS enabled": False}


if __name__ == "__main__":
    generate()
