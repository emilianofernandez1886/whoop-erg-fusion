"""Ingest the WHOOP data export: workouts, physiological cycles and sleeps.

Inputs (data/raw/whoop/, or data/sample/raw/whoop/ for the demo; see paths.py):
  workouts.csv, physiological_cycles.csv, sleeps.csv
  (journal_entries.csv is deliberately NOT used.)

Outputs (data/processed/):
  whoop_workouts.parquet  every workout; flags for rowing and lifting
  whoop_cycles.parquet    one row per day: recovery, HRV, RHR, day strain, resp. rate
  whoop_sleeps.parquet    one row per sleep (naps flagged)

!! The column names below follow WHOOP's documented CSV export but have not
!! yet been checked against a real export in this project. When the real files
!! arrive: run `make inspect`, then fix the *_COLUMNS mappings if anything
!! differs. The rest of the code only uses the renamed (right-hand) names.

Timezones: WHOOP writes local wall-clock times plus a `Cycle timezone` column
(e.g. "UTC-05:00"). We convert every timestamp to UTC and also keep the local
time, so travel and daylight saving are handled.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

import pandas as pd

from fusion.paths import PROCESSED, RAW_WHOOP

# raw header -> our name.  Left side = what WHOOP writes; right side = what we use.
WORKOUT_COLUMNS = {
    "Cycle timezone": "tz",
    "Workout start time": "start_local",
    "Workout end time": "end_local",
    "Duration (min)": "duration_min",
    "Activity name": "activity",
    "Activity Strain": "strain",
    "Energy burned (cal)": "energy_cal",
    "Max HR (bpm)": "max_hr",
    "Average HR (bpm)": "avg_hr",
    "HR Zone 1 %": "zone1_pct",
    "HR Zone 2 %": "zone2_pct",
    "HR Zone 3 %": "zone3_pct",
    "HR Zone 4 %": "zone4_pct",
    "HR Zone 5 %": "zone5_pct",
}

CYCLE_COLUMNS = {
    "Cycle start time": "cycle_start_local",
    "Cycle end time": "cycle_end_local",
    "Cycle timezone": "tz",
    "Recovery score %": "recovery_pct",
    "Resting heart rate (bpm)": "rhr_bpm",
    "Heart rate variability (ms)": "hrv_ms",
    "Day Strain": "day_strain",
    "Respiratory rate (rpm)": "resp_rate_rpm",
    "Skin temp (celsius)": "skin_temp_c",
    "Blood oxygen %": "spo2_pct",
}

SLEEP_COLUMNS = {
    "Cycle timezone": "tz",
    "Sleep onset": "onset_local",
    "Wake onset": "wake_local",
    "Sleep performance %": "sleep_performance_pct",
    "Asleep duration (min)": "asleep_min",
    "In bed duration (min)": "in_bed_min",
    "Light sleep duration (min)": "light_min",
    "Deep (SWS) duration (min)": "deep_min",
    "REM duration (min)": "rem_min",
    "Awake duration (min)": "awake_min",
    "Sleep need (min)": "sleep_need_min",
    "Sleep debt (min)": "sleep_debt_min",
    "Sleep efficiency %": "sleep_efficiency_pct",
    "Sleep consistency %": "sleep_consistency_pct",
    "Respiratory rate (rpm)": "resp_rate_rpm",
    "Nap": "is_nap",
}

ROWING_PATTERN = r"row"                                   # "Rowing"
LIFT_PATTERN = r"weight|lift|strength|powerlifting"      # "Weightlifting", "Strength Trainer", ...


# --------------------------------------------------------------------------
# Pure helpers (unit-tested in tests/test_whoop_parsing.py)
# --------------------------------------------------------------------------
def parse_utc_offset(label: str) -> timedelta | None:
    """'UTC-05:00' -> -5h, 'UTC+05:30' -> +5h30. Returns None if not that format."""
    m = re.fullmatch(r"UTC([+-])(\d{2}):(\d{2})", str(label).strip())
    if not m:
        return None
    delta = timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
    return -delta if m.group(1) == "-" else delta


def local_to_utc(local: pd.Series, tz: pd.Series) -> pd.Series:
    """Convert naive local times to UTC using a per-row timezone label.

    Handles fixed offsets ('UTC-05:00') and IANA names ('America/New_York'),
    in case WHOOP's format differs from what we expect.
    """
    local = pd.to_datetime(local)
    out = pd.Series(pd.NaT, index=local.index, dtype="datetime64[ns, UTC]")
    for label in tz.dropna().unique():
        rows = tz == label
        offset = parse_utc_offset(label)
        if offset is not None:
            out[rows] = (local[rows] - offset).dt.tz_localize("UTC")
        else:
            out[rows] = local[rows].dt.tz_localize(label, ambiguous="NaT").dt.tz_convert("UTC")
    return out


def cycle_date(cycle_start_local: pd.Timestamp) -> date:
    """The calendar day a WHOOP cycle 'belongs' to.

    A cycle starts when you fall asleep, so a cycle starting 23:30 on Dec 4 is
    Dec 5's recovery. Shifting by +12 h maps both a 23:30 and a 01:00 sleep onset
    to the morning you woke up.
    """
    return (pd.Timestamp(cycle_start_local) + pd.Timedelta(hours=12)).date()


def recovery_band(recovery_pct: float) -> str | None:
    """WHOOP's own colour bands: green 67-100, yellow 34-66, red 0-33."""
    if pd.isna(recovery_pct):
        return None
    return "green" if recovery_pct >= 67 else "yellow" if recovery_pct >= 34 else "red"


def _read(path, mapping: dict) -> pd.DataFrame:
    raw = pd.read_csv(path, encoding="utf-8-sig")
    missing = set(mapping) - set(raw.columns)
    if missing:
        raise ValueError(f"{path.name}: expected columns not found (format change?): {sorted(missing)}\n"
                         f"  columns present: {list(raw.columns)}")
    return raw[list(mapping)].rename(columns=mapping)


# --------------------------------------------------------------------------
def load_workouts(path) -> pd.DataFrame:
    df = _read(path, WORKOUT_COLUMNS)
    df["start_local"] = pd.to_datetime(df["start_local"])
    df["end_local"] = pd.to_datetime(df["end_local"])
    df["start_utc"] = local_to_utc(df["start_local"], df["tz"])
    df["end_utc"] = local_to_utc(df["end_local"], df["tz"])
    # Stable id from the UTC start time; the manual override file refers to it.
    df["whoop_workout_id"] = df["start_utc"].dt.strftime("%Y%m%dT%H%MZ")
    df["workout_date_local"] = df["start_local"].dt.date
    df["is_rowing"] = df["activity"].str.contains(ROWING_PATTERN, case=False, na=False)
    df["is_lift"] = df["activity"].str.contains(LIFT_PATTERN, case=False, na=False)
    df["has_hr"] = df["avg_hr"].notna()
    return df.sort_values("start_utc").reset_index(drop=True)


def load_cycles(path) -> pd.DataFrame:
    df = _read(path, CYCLE_COLUMNS)
    df["cycle_start_local"] = pd.to_datetime(df["cycle_start_local"])
    df["cycle_end_local"] = pd.to_datetime(df["cycle_end_local"])  # blank for the ongoing cycle
    df["cycle_start_utc"] = local_to_utc(df["cycle_start_local"], df["tz"])
    df["cycle_date"] = df["cycle_start_local"].map(cycle_date)
    df["recovery_band"] = df["recovery_pct"].map(recovery_band)
    df["is_complete"] = df["cycle_end_local"].notna()
    # One row per day: if WHOOP ever splits a day, keep the latest cycle.
    return df.sort_values("cycle_start_utc").drop_duplicates("cycle_date", keep="last").reset_index(drop=True)


def load_sleeps(path) -> pd.DataFrame:
    df = _read(path, SLEEP_COLUMNS)
    df["onset_local"] = pd.to_datetime(df["onset_local"])
    df["wake_local"] = pd.to_datetime(df["wake_local"])
    df["onset_utc"] = local_to_utc(df["onset_local"], df["tz"])
    df["wake_utc"] = local_to_utc(df["wake_local"], df["tz"])
    df["is_nap"] = df["is_nap"].astype(str).str.lower().isin(["true", "1", "yes"])
    df["sleep_date"] = df["wake_local"].dt.date  # the morning you woke up
    df["asleep_hours"] = df["asleep_min"] / 60
    return df.sort_values("onset_utc").reset_index(drop=True)


def main() -> None:
    files = {name: RAW_WHOOP / f"{name}.csv" for name in ("workouts", "physiological_cycles", "sleeps")}
    missing = [str(p) for p in files.values() if not p.exists()]
    if missing:
        raise SystemExit(f"Missing WHOOP files: {missing}")

    workouts = load_workouts(files["workouts"])
    cycles = load_cycles(files["physiological_cycles"])
    sleeps = load_sleeps(files["sleeps"])

    PROCESSED.mkdir(parents=True, exist_ok=True)
    workouts.to_parquet(PROCESSED / "whoop_workouts.parquet", index=False)
    cycles.to_parquet(PROCESSED / "whoop_cycles.parquet", index=False)
    sleeps.to_parquet(PROCESSED / "whoop_sleeps.parquet", index=False)

    print(f"whoop_workouts: {len(workouts)} rows ({workouts['is_rowing'].sum()} rowing, "
          f"{workouts['is_lift'].sum()} lifting, {(~workouts['has_hr']).sum()} without HR)")
    print(f"whoop_cycles:   {len(cycles)} days, {cycles['cycle_date'].min()} -> {cycles['cycle_date'].max()}, "
          f"recovery bands: {cycles['recovery_band'].value_counts().to_dict()}")
    print(f"whoop_sleeps:   {len(sleeps)} rows ({sleeps['is_nap'].sum()} naps)")
    print(f"timezones seen: {sorted(workouts['tz'].dropna().unique())}")


if __name__ == "__main__":
    main()
