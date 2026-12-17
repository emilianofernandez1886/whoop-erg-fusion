"""Derived metrics. Every formula is a small pure function so it can be tested
and explained on its own. See docs/methodology.md for the reasoning and caveats.

Split of work between Python and SQL:
  * Simple per-session arithmetic (EF, work kJ, strain per kJ) lives in SQL
    (view v_erg_metrics in sql/views.sql). The Python functions below are the
    reference versions; main() checks the two agree.
  * Logic that needs rules or stroke-level data (session type, aerobic
    decoupling) is computed here and written to the session_metrics table.

Run after build_db:  python -m fusion.metrics
"""

from __future__ import annotations

import duckdb
import pandas as pd

from fusion.build_db import DB_PATH
from fusion.paths import DATA_ROOT, PROCESSED

TYPE_OVERRIDES_FILE = DATA_ROOT / "session_type_overrides.csv"
SESSION_TYPES = ("steady", "intervals", "test", "other")


# --------------------------------------------------------------------------
# 1-3. Per-session arithmetic (reference versions of the SQL in v_erg_metrics)
# --------------------------------------------------------------------------
def efficiency_factor(avg_watts: float, avg_hr: float) -> float | None:
    """EF = average watts / average heart rate (watts per beat per minute)."""
    if pd.isna(avg_watts) or pd.isna(avg_hr) or avg_hr <= 0:
        return None
    return avg_watts / avg_hr


def work_kj(avg_watts: float, work_time_s: float) -> float | None:
    """Mechanical work in kilojoules: watts x seconds / 1000."""
    if pd.isna(avg_watts) or pd.isna(work_time_s):
        return None
    return avg_watts * work_time_s / 1000


def strain_per_kj(strain: float, kj: float) -> float | None:
    """WHOOP strain per kJ of work. Strain is nonlinear (0-21, saturating), so this
    ratio naturally falls as sessions get bigger; compare like with like."""
    if pd.isna(strain) or kj is None or pd.isna(kj) or kj <= 0:
        return None
    return strain / kj


# --------------------------------------------------------------------------
# 6. Session classification
# --------------------------------------------------------------------------
TEST_DISTANCES_M = {500, 1000, 2000, 5000, 6000}


def classify_session(n_reps, rep_distance_m, work_time_s, stroke_rate_spm) -> str:
    """Tag a session as steady / intervals / test / other. Rules, in order:

    Single piece (one rep):
      test      standard test distance (500/1000/2000/5000/6000 m) at rate >= 26
      steady    >= 15 min at rate <= 24
      other     anything else: warm-ups, cool-downs, short easy pieces
    Several reps:
      steady    long reps (>= 8 min each) at rate <= 22, e.g. 2x6000m, 3x3000m
      intervals everything else, e.g. 6x500m, 4x1000m
    Unparseable description -> other.
    Manual entries have no stroke rate; they're treated as rate 0 (i.e. easy).
    """
    if pd.isna(n_reps) or pd.isna(work_time_s):
        return "other"
    rate = 0 if pd.isna(stroke_rate_spm) else stroke_rate_spm
    if n_reps == 1:
        if rep_distance_m in TEST_DISTANCES_M and rate >= 26:
            return "test"
        if work_time_s >= 15 * 60 and rate <= 24:
            return "steady"
        return "other"
    if rate <= 22 and work_time_s / n_reps >= 8 * 60:
        return "steady"
    return "intervals"


def load_type_overrides(path=TYPE_OVERRIDES_FILE) -> dict:
    """Optional CSV with columns concept2_id, session_type[, note] to correct the rules.

    Returns {concept2_id: (session_type, note)}. The note explains the override,
    e.g. 'arms only (injury rehab)', and is carried through to the report.
    """
    if not path.exists():
        return {}
    df = pd.read_csv(path)
    bad = set(df["session_type"]) - set(SESSION_TYPES)
    if bad:
        raise ValueError(f"{path}: unknown session_type(s) {bad}; use one of {SESSION_TYPES}")
    notes = df["note"].fillna("") if "note" in df.columns else pd.Series("", index=df.index)
    return {int(i): (t, n or None) for i, t, n in zip(df["concept2_id"], df["session_type"], notes)}


# --------------------------------------------------------------------------
# 4. Aerobic decoupling (Pa:HR)
# --------------------------------------------------------------------------
def aerobic_decoupling(strokes: pd.DataFrame, skip_first_min: float = 5, min_minutes: float = 15,
                       min_hr_coverage: float = 0.8) -> dict:
    """Compare watts/HR in the first vs second half of a steady piece.

    decoupling % = (EF_first_half - EF_second_half) / EF_first_half x 100
    Under ~5% = HR stayed coupled to output = good aerobic durability.

    Needs per-stroke HR (c2_hr, i.e. WHOOP broadcasting to the erg). WHOOP's own
    export has no in-session HR series, so without it we return a reason, not a number.
    The first `skip_first_min` minutes are dropped because HR is still rising
    to steady state there, which would fake a large "decoupling".
    """
    result = {"decoupling_pct": None, "ef_first_half": None, "ef_second_half": None,
              "decoupling_minutes": None, "decoupling_note": None}
    work = strokes[~strokes["is_rest_stroke"] & strokes["watts"].notna()].sort_values("session_elapsed_s")
    if work.empty:
        result["decoupling_note"] = "no stroke data"
        return result
    if work["c2_hr"].notna().mean() < min_hr_coverage:
        result["decoupling_note"] = "no in-session HR (HR not broadcast to the erg)"
        return result

    work = work[work["session_elapsed_s"] >= skip_first_min * 60].dropna(subset=["c2_hr"])
    minutes = (work["session_elapsed_s"].max() - work["session_elapsed_s"].min()) / 60 if len(work) else 0
    if minutes < min_minutes:
        result["decoupling_note"] = f"too short: {minutes:.0f} min after skipping the first {skip_first_min:g}"
        return result

    midpoint = work["session_elapsed_s"].min() + minutes * 60 / 2
    first, second = work[work["session_elapsed_s"] < midpoint], work[work["session_elapsed_s"] >= midpoint]
    ef1 = first["watts"].mean() / first["c2_hr"].mean()
    ef2 = second["watts"].mean() / second["c2_hr"].mean()
    result.update(decoupling_pct=round(100 * (ef1 - ef2) / ef1, 2), ef_first_half=round(ef1, 4),
                  ef_second_half=round(ef2, 4), decoupling_minutes=round(minutes, 1), decoupling_note="ok")
    return result


# --------------------------------------------------------------------------
def compute_session_metrics(sessions: pd.DataFrame, strokes: pd.DataFrame, overrides: dict | None = None) -> pd.DataFrame:
    """One row per erg session: session type (+ where it came from and why) and decoupling."""
    overrides = overrides or {}
    rows = []
    for s in sessions.itertuples():
        rule_type = classify_session(s.n_reps, s.rep_distance_m, s.work_time_s, s.stroke_rate_spm)
        override_type, override_note = overrides.get(s.concept2_id, (None, None))
        row = {"concept2_id": s.concept2_id,
               "session_type": override_type or rule_type,
               "type_source": "manual" if override_type else "rules",
               "type_note": override_note}
        if row["session_type"] == "steady":
            row.update(aerobic_decoupling(strokes[strokes["concept2_id"] == s.concept2_id]))
        else:
            row["decoupling_note"] = "only computed for steady pieces"
        rows.append(row)
    return pd.DataFrame(rows)


def main() -> None:
    con = duckdb.connect(str(DB_PATH))
    sessions = con.execute("""
        SELECT concept2_id, n_reps, rep_distance_m, work_time_s, stroke_rate_spm
        FROM erg_sessions WHERE keep
    """).df()
    strokes = con.execute("SELECT concept2_id, session_elapsed_s, watts, c2_hr, is_rest_stroke FROM erg_strokes").df()

    metrics = compute_session_metrics(sessions, strokes, load_type_overrides())
    metrics.to_parquet(PROCESSED / "session_metrics.parquet", index=False)
    con.execute("DELETE FROM session_metrics")
    con.register("metrics_df", metrics)
    con.execute("INSERT INTO session_metrics BY NAME SELECT * FROM metrics_df")

    # Consistency check: the SQL view's EF/kJ must match the Python reference functions.
    check = con.execute("SELECT avg_watts, whoop_avg_hr, work_time_s, hr_attributable, ef, work_kj FROM v_erg_metrics").df()
    for r in check.itertuples():
        py_ef = efficiency_factor(r.avg_watts, r.whoop_avg_hr) if r.hr_attributable else None
        assert (py_ef is None and pd.isna(r.ef)) or abs(py_ef - r.ef) < 1e-9, "SQL and Python EF disagree"
        assert abs(work_kj(r.avg_watts, r.work_time_s) - r.work_kj) < 1e-9, "SQL and Python kJ disagree"

    print(f"session types: {metrics['session_type'].value_counts().to_dict()} "
          f"({(metrics['type_source'] == 'manual').sum()} manual overrides)")
    steady = metrics[metrics["session_type"] == "steady"]
    print(f"decoupling on {len(steady)} steady pieces: {steady['decoupling_note'].value_counts().to_dict()}")
    print(f"SQL vs Python check passed on {len(check)} fused sessions")
    con.close()


if __name__ == "__main__":
    main()
