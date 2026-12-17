"""Ingest the Concept2 Logbook export: one row per session + a per-stroke table.

Inputs (data/raw/concept2/, or data/sample/raw/concept2/ for the demo; see paths.py):
  concept2-season-*.csv      season export from log.concept2.com (one row per workout)
  concept2-result-<id>.csv   optional per-workout stroke data (<id> = Log ID)

Outputs (data/processed/):
  erg_sessions.parquet
  erg_strokes.parquet

Facts about the export, checked against the real files (see `make inspect`):
  * `Date` is LOCAL time, and it marks the END of the workout, not the start.
    For every live-synced workout, `Date Entered` (UTC upload time) is exactly
    Date + 5h01m, i.e. the workout was uploaded a minute after `Date`. So we
    derive start = end - (work + rest).
  * Pace and times are clock strings ("2:20.0", "56:00.8").
  * `Avg Heart Rate` is empty unless an HR strap was paired. WHOOP is the HR source.
  * Stroke files restart Time/Distance at 0 for each interval, and include strokes
    taken while paddling during rest (distance runs past e.g. 500m).
"""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from fusion.paths import PROCESSED as OUT_DIR
from fusion.paths import RAW_CONCEPT2 as RAW_DIR

# Concept2 timestamps carry no timezone. All sessions so far are in US Eastern
# (offset inferred from `Date Entered`). Change this if you train elsewhere.
LOCAL_TZ = "America/New_York"

# Explicit header mapping: if Concept2 renames a column we want a loud error,
# not a silently missing field.
SESSION_COLUMNS = {
    "Log ID": "concept2_id",
    "Date": "end_local_naive",
    "Description": "description",
    "Work Time (Formatted)": "work_time_str",
    "Rest Time (Formatted)": "rest_time_str",
    "Work Distance": "work_distance_m",
    "Rest Distance": "rest_distance_m",
    "Stroke Rate/Cadence": "stroke_rate_spm",
    "Stroke Count": "stroke_count",
    "Pace": "pace_str",
    "Avg Watts": "avg_watts",
    "Total Cal": "total_cal",
    "Avg Heart Rate": "c2_avg_hr",
    "Drag Factor": "drag_factor",
    "Weight": "weight_class",
    "Type": "machine",
    "Comments": "comments",
    "Date Entered": "entered_utc_naive",
}

STROKE_COLUMNS = {
    "Number": "stroke_no",
    "Time (seconds)": "interval_time_s",
    "Distance (meters)": "interval_distance_m",
    "Pace (seconds)": "pace_s_per_500m",
    "Watts": "watts",
    "Stroke Rate": "stroke_rate_spm",
    "Heart Rate": "c2_hr",
}


# --------------------------------------------------------------------------
# Pure helpers (unit-tested in tests/test_concept2_parsing.py)
# --------------------------------------------------------------------------
def clock_to_seconds(value) -> float | None:
    """'1:52.3' -> 112.3, '56:00.8' -> 3360.8, '1:02:15.0' -> 3735.0. Blank -> None."""
    if value is None or (isinstance(value, float) and pd.isna(value)) or str(value).strip() == "":
        return None
    seconds = 0.0
    for part in str(value).strip().split(":"):
        seconds = seconds * 60 + float(part)
    return seconds


def watts_from_pace(pace_s_per_500m: float) -> float:
    """Concept2's formula: watts = 2.80 / (seconds per meter) ** 3."""
    return 2.80 / (pace_s_per_500m / 500) ** 3


def parse_description(desc: str) -> dict:
    """Pull the planned structure out of a Logbook description.

    '6x500m/3:00r row' -> 6 reps of 500 m, 180 s rest
    '3x3000m/3:00r row' -> 3 reps of 3000 m
    '6000m row'         -> 1 rep of 6000 m
    '30:00 row'         -> 1 rep of 1800 s
    Anything else returns NaNs (classification later will call it 'other').
    """
    out = {"n_reps": None, "rep_distance_m": None, "rep_time_s": None, "planned_rest_s": None}
    d = str(desc).strip().lower()
    m = re.match(r"^(\d+)x([\d:.]+)(m?)/([\d:.]+)r", d)  # interval: NxDISTm/RESTr or NxTIME/RESTr
    if m:
        out["n_reps"] = int(m.group(1))
        if m.group(3) == "m":
            out["rep_distance_m"] = float(m.group(2))
        else:
            out["rep_time_s"] = clock_to_seconds(m.group(2))
        out["planned_rest_s"] = clock_to_seconds(m.group(4))
        return out
    m = re.match(r"^(\d+)m\b", d)  # single distance piece
    if m:
        return {**out, "n_reps": 1, "rep_distance_m": float(m.group(1))}
    m = re.match(r"^([\d:.]+:[\d.]+)\b", d)  # single time piece
    if m:
        return {**out, "n_reps": 1, "rep_time_s": clock_to_seconds(m.group(1))}
    return out


# --------------------------------------------------------------------------
# Sessions
# --------------------------------------------------------------------------
def load_sessions(path: Path) -> pd.DataFrame:
    raw = pd.read_csv(path, encoding="utf-8-sig")
    missing = set(SESSION_COLUMNS) - set(raw.columns)
    if missing:
        raise ValueError(f"{path.name}: expected columns not found (format change?): {sorted(missing)}")
    df = raw[list(SESSION_COLUMNS)].rename(columns=SESSION_COLUMNS)

    # Times and pace -> seconds. We recompute from the formatted strings and keep
    # Concept2's own "(Seconds)" columns out to avoid two sources of truth.
    df["work_time_s"] = df["work_time_str"].map(clock_to_seconds)
    df["rest_time_s"] = df["rest_time_str"].map(clock_to_seconds).fillna(0.0)
    df["pace_s_per_500m"] = df["pace_str"].map(clock_to_seconds)
    df["rest_distance_m"] = df["rest_distance_m"].fillna(0)

    # Watts: keep the logged value, fall back to the pace formula when missing.
    df["watts_source"] = df["avg_watts"].notna().map({True: "logged", False: "from_pace"})
    df["avg_watts"] = df["avg_watts"].fillna(df["pace_s_per_500m"].map(watts_from_pace))

    # Timestamps: local naive -> tz-aware local -> UTC. Date = END of workout.
    # Local times are stored as plain wall-clock time plus a `local_tz` column.
    end_local = pd.to_datetime(df["end_local_naive"]).dt.tz_localize(
        LOCAL_TZ, ambiguous="NaT", nonexistent="shift_forward"  # DST edge cases
    )
    duration = pd.to_timedelta(df["work_time_s"] + df["rest_time_s"], unit="s")
    start_local = end_local - duration
    df["start_utc"] = start_local.dt.tz_convert("UTC")
    df["end_utc"] = end_local.dt.tz_convert("UTC")
    df["start_local"] = start_local.dt.tz_localize(None)
    df["end_local"] = end_local.dt.tz_localize(None)
    df["local_tz"] = LOCAL_TZ
    df["entered_utc"] = pd.to_datetime(df["entered_utc_naive"]).dt.tz_localize("UTC")
    # Manual entries are stored at exactly 00:00 = date only, no real clock time.
    # For those, the typed-in date is the session date (start = 00:00 - duration
    # would wrongly land on the previous evening).
    df["has_clock_time"] = ~((end_local.dt.hour == 0) & (end_local.dt.minute == 0))
    df["session_date_local"] = df["start_local"].dt.date.where(df["has_clock_time"], df["end_local"].dt.date)

    # Planned structure from the description.
    df = pd.concat([df, df["description"].apply(parse_description).apply(pd.Series)], axis=1)

    return add_quality_flags(df)


def add_quality_flags(df: pd.DataFrame) -> pd.DataFrame:
    """Flag (never silently drop) rows that look wrong. `keep` = use in analysis."""
    df = df.copy()
    df["quality_note"] = ""

    def note(mask, text):
        df.loc[mask, "quality_note"] = (df.loc[mask, "quality_note"] + "; " + text).str.lstrip("; ")

    # Drag factor 0 is impossible on a real piece.
    bad_drag = df["drag_factor"] == 0
    note(bad_drag, "drag factor 0 -> nulled")
    df.loc[bad_drag, "drag_factor"] = pd.NA

    # Stroke count should be roughly rate x minutes. Far below that = corrupt.
    expected = df["stroke_rate_spm"] * df["work_time_s"] / 60
    bad_strokes = df["stroke_count"] < 0.5 * expected
    note(bad_strokes, "stroke count implausible -> nulled")
    df.loc[bad_strokes, "stroke_count"] = pd.NA

    # Idle/junk: slower than 4:00/500m (~22 W) isn't training, e.g. the monitor
    # left running.
    junk = df["pace_s_per_500m"] > 240
    note(junk, "pace slower than 4:00/500m (monitor left running?)")

    # Manual Logbook entries have no stroke rate, and often no clock time
    # (they're stored at 00:00), so their timestamp can't be trusted for matching.
    df["is_manual_entry"] = df["stroke_rate_spm"].isna()

    # Same piece logged twice (device sync + manual entry): same distance and work
    # time within 36 h. We use a window rather than "same day" because a 00:00
    # manual entry can land on the previous date. Keep the device-synced copy.
    synced = df[~df["is_manual_entry"]]
    dup = pd.Series(False, index=df.index)
    for i, row in df[df["is_manual_entry"]].iterrows():
        twin = synced[
            (synced["work_distance_m"] == row["work_distance_m"])
            & ((synced["work_time_s"] - row["work_time_s"]).abs() < 1)
            & ((synced["start_utc"] - row["start_utc"]).abs() < pd.Timedelta(hours=36))
        ]
        dup[i] = not twin.empty
    note(dup, "duplicate of a device-synced entry")
    note(~df["has_clock_time"] & ~dup, "no clock time (manual entry): can't be time-matched to WHOOP")

    df["keep"] = ~(junk | dup)
    return df


# --------------------------------------------------------------------------
# Strokes
# --------------------------------------------------------------------------
def load_strokes(path: Path, session: pd.Series) -> pd.DataFrame:
    """Parse one stroke file and label intervals and rest strokes."""
    raw = pd.read_csv(path, encoding="utf-8-sig")
    missing = set(STROKE_COLUMNS) - set(raw.columns)
    if missing:
        raise ValueError(f"{path.name}: expected stroke columns not found: {sorted(missing)}")
    df = raw[list(STROKE_COLUMNS)].rename(columns=STROKE_COLUMNS)
    df.insert(0, "concept2_id", session["concept2_id"])

    # Time restarts at 0 for every interval, so a drop in time = new rep.
    df["rep_no"] = (df["interval_time_s"].diff() < 0).cumsum() + 1

    # The first stroke of each rep often has pace 0 (monitor hasn't computed it yet).
    df.loc[df["pace_s_per_500m"] <= 0, "pace_s_per_500m"] = pd.NA

    # Strokes beyond the rep target were taken while paddling during rest.
    if pd.notna(session["rep_distance_m"]):
        df["is_rest_stroke"] = df["interval_distance_m"] > session["rep_distance_m"]
    elif pd.notna(session["rep_time_s"]):
        df["is_rest_stroke"] = df["interval_time_s"] > session["rep_time_s"]
    else:
        df["is_rest_stroke"] = False

    # Approximate elapsed time within the whole session: previous reps' work
    # time + planned rest between reps. Approximate because rest strokes overlap
    # the rest period; good enough to place strokes on a timeline.
    rep_work = df[~df["is_rest_stroke"]].groupby("rep_no")["interval_time_s"].max()
    rest = session["planned_rest_s"] if pd.notna(session["planned_rest_s"]) else 0
    offsets = (rep_work.cumsum().shift(fill_value=0) + rest * (rep_work.index - 1)).rename("rep_offset_s")
    df = df.join(offsets, on="rep_no")
    df["session_elapsed_s"] = df["rep_offset_s"] + df["interval_time_s"]
    df["stroke_utc"] = session["start_utc"] + pd.to_timedelta(df["session_elapsed_s"], unit="s")
    return df.drop(columns="rep_offset_s")


# --------------------------------------------------------------------------
def main() -> None:
    season_files = sorted(RAW_DIR.glob("concept2-season-*.csv"))
    if not season_files:
        raise SystemExit(f"No concept2-season-*.csv in {RAW_DIR}")
    sessions = (
        pd.concat([load_sessions(p) for p in season_files], ignore_index=True)
        .drop_duplicates("concept2_id")  # overlapping season files
        .sort_values("start_utc")
        .reset_index(drop=True)
    )
    keep_cols = [
        "concept2_id", "start_utc", "end_utc", "start_local", "end_local", "local_tz", "session_date_local",
        "has_clock_time",
        "description", "n_reps", "rep_distance_m", "rep_time_s", "planned_rest_s",
        "work_distance_m", "rest_distance_m", "work_time_s", "rest_time_s", "pace_s_per_500m",
        "avg_watts", "watts_source", "stroke_rate_spm", "stroke_count", "drag_factor", "total_cal",
        "c2_avg_hr", "weight_class", "machine", "is_manual_entry", "comments", "entered_utc",
        "quality_note", "keep",
    ]
    sessions = sessions[keep_cols]

    stroke_frames = []
    for path in sorted(RAW_DIR.glob("concept2-result-*.csv")):
        log_id = int(re.search(r"(\d+)\.csv$", path.name).group(1))
        match = sessions[sessions["concept2_id"] == log_id]
        if match.empty:
            print(f"  ! stroke file {path.name} has no matching session; skipped")
            continue
        stroke_frames.append(load_strokes(path, match.iloc[0]))
    strokes = pd.concat(stroke_frames, ignore_index=True) if stroke_frames else pd.DataFrame()
    sessions["has_stroke_data"] = sessions["concept2_id"].isin(strokes.get("concept2_id", []))

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    sessions.to_parquet(OUT_DIR / "erg_sessions.parquet", index=False)
    strokes.to_parquet(OUT_DIR / "erg_strokes.parquet", index=False)

    print(f"erg_sessions: {len(sessions)} rows ({sessions['keep'].sum()} kept for analysis)")
    print(f"erg_strokes:  {len(strokes)} rows from {sessions['has_stroke_data'].sum()} sessions")
    flagged = sessions[sessions["quality_note"] != ""]
    if not flagged.empty:
        print("flagged rows:")
        print(flagged[["concept2_id", "session_date_local", "description", "quality_note", "keep"]].to_string(index=False))


if __name__ == "__main__":
    main()
