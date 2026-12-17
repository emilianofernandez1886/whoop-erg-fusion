"""Match each Concept2 erg session to the WHOOP workout it happened inside.

Why this is needed: the two exports share no ID. The only link is time. Both
are already converted to UTC by the ingest scripts, so here we compare time
windows.

How it works, in plain terms:
  1. Candidates: any WHOOP workout whose window, widened by a tolerance
     (default +/-15 min, because WHOOP auto-detect start times drift), touches
     the erg session's window.
  2. Score each candidate from 0 to 1 using four signals:
        overlap      50%  share of the erg piece that falls inside the WHOOP workout
        start gap    20%  how close the two start times are
        duration     15%  how similar the two lengths are
        activity     15%  WHOOP labelled it rowing (vs. lifting, running, ...)
  3. Each erg session takes its best-scoring candidate if that score is at least
     MIN_SCORE. Several erg pieces CAN share one WHOOP workout (e.g. a warm-up
     piece + the main set inside one WHOOP "Rowing" activity). We flag that,
     because WHOOP's HR/strain then covers both pieces.
  4. Manual overrides in manual_matches.csv win over everything.

Outputs (data/processed/):
  session_matches.parquet   one row per erg session (matched or not)
  match_report.csv          human-readable: matches + unmatched on both sides
"""

from __future__ import annotations

import pandas as pd

from fusion.paths import DATA_ROOT, PROCESSED

TOLERANCE_MIN = 15
MIN_SCORE = 0.40
WEIGHTS = {"overlap": 0.50, "start_gap": 0.20, "duration": 0.15, "activity": 0.15}
OVERRIDES_FILE = DATA_ROOT / "manual_matches.csv"


def confidence_label(score: float) -> str:
    return "high" if score >= 0.80 else "medium" if score >= 0.60 else "low"


def score_candidate(erg_start, erg_end, w_start, w_end, is_rowing: bool,
                    tolerance_min: float = TOLERANCE_MIN) -> dict:
    """Score how likely it is that the erg window [erg_start, erg_end] belongs to
    the WHOOP window [w_start, w_end]. All inputs are UTC timestamps."""
    erg_s = (erg_end - erg_start).total_seconds()
    w_s = (w_end - w_start).total_seconds()
    overlap_s = max(0.0, (min(erg_end, w_end) - max(erg_start, w_start)).total_seconds())
    start_gap_min = abs((erg_start - w_start).total_seconds()) / 60

    parts = {
        "overlap": overlap_s / erg_s if erg_s > 0 else 0.0,
        # Full marks for the same start; zero once the gap is 2x the tolerance.
        "start_gap": max(0.0, 1 - start_gap_min / (2 * tolerance_min)),
        "duration": min(erg_s, w_s) / max(erg_s, w_s) if max(erg_s, w_s) > 0 else 0.0,
        "activity": 1.0 if is_rowing else 0.0,
    }
    score = sum(WEIGHTS[k] * v for k, v in parts.items())
    return {
        "score": round(score, 3),
        "overlap_pct": round(100 * parts["overlap"], 1),
        "start_gap_min": round(start_gap_min, 1),
        "duration_ratio": round(parts["duration"], 2),
        "whoop_is_rowing": is_rowing,
    }


def load_overrides(path=OVERRIDES_FILE) -> dict:
    """concept2_id -> WHOOP local start time 'YYYY-MM-DD HH:MM' (or None = force 'no match')."""
    if not path.exists():
        return {}
    df = pd.read_csv(path, dtype=str).fillna("")
    return {int(r.concept2_id): (r.whoop_workout_start.strip()[:16] or None) for r in df.itertuples()}


def match_sessions(erg: pd.DataFrame, whoop: pd.DataFrame, tolerance_min: float = TOLERANCE_MIN,
                   overrides: dict | None = None) -> pd.DataFrame:
    """Return one row per erg session with its chosen WHOOP workout (or the reason there is none).

    erg needs:   concept2_id, start_utc, end_utc, has_clock_time
    whoop needs: whoop_workout_id, start_utc, end_utc, start_local, is_rowing
    """
    overrides = overrides or {}
    tol = pd.Timedelta(minutes=tolerance_min)
    whoop_by_local_start = {pd.Timestamp(t).strftime("%Y-%m-%d %H:%M"): wid
                            for t, wid in zip(whoop["start_local"], whoop["whoop_workout_id"])}
    rows = []
    for e in erg.itertuples():
        row = {"concept2_id": e.concept2_id, "whoop_workout_id": None, "method": "auto",
               "score": None, "confidence": None, "n_candidates": 0, "note": ""}

        # 1) Manual override wins.
        if e.concept2_id in overrides:
            target = overrides[e.concept2_id]
            row["method"], row["confidence"] = "manual", "manual"
            if target is None:
                row["note"] = "manually marked as no match"
            elif target in whoop_by_local_start:
                row["whoop_workout_id"] = whoop_by_local_start[target]
            else:
                raise ValueError(f"manual_matches.csv: no WHOOP workout starts at '{target}' "
                                 f"(concept2_id {e.concept2_id}). Use the WHOOP local start time.")
            rows.append(row)
            continue

        # 2) No clock time (manual Logbook entry) -> can't match by time.
        if not e.has_clock_time:
            row["note"] = "erg entry has no clock time; add it to manual_matches.csv to link it"
            rows.append(row)
            continue

        # 3) Candidates within the tolerance window, then score them.
        cands = whoop[(whoop["start_utc"] - tol <= e.end_utc) & (whoop["end_utc"] + tol >= e.start_utc)]
        row["n_candidates"] = len(cands)
        if cands.empty:
            row["note"] = f"no WHOOP workout within +/-{tolerance_min:g} min"
            rows.append(row)
            continue
        scored = pd.DataFrame([
            {"whoop_workout_id": w.whoop_workout_id,
             **score_candidate(e.start_utc, e.end_utc, w.start_utc, w.end_utc, w.is_rowing, tolerance_min)}
            for w in cands.itertuples()
        ]).sort_values("score", ascending=False)
        best = scored.iloc[0]
        if best["score"] < MIN_SCORE:
            row["note"] = f"best candidate scored only {best['score']:.2f} (< {MIN_SCORE})"
            rows.append(row)
            continue
        row.update(best.to_dict())
        row["confidence"] = confidence_label(best["score"])
        if len(scored) > 1 and best["score"] - scored.iloc[1]["score"] < 0.10:
            row["note"] = "close runner-up candidate; worth a glance"
        if not best["whoop_is_rowing"]:
            row["note"] = (row["note"] + "; " if row["note"] else "") + "WHOOP did not label this as rowing"
        rows.append(row)

    out = pd.DataFrame(rows)
    # Score columns only appear once some session has a candidate; make sure they
    # always exist (e.g. a Concept2-only run before any WHOOP data is added).
    for col in ["whoop_workout_id", "score", "overlap_pct", "start_gap_min", "duration_ratio", "whoop_is_rowing"]:
        if col not in out:
            out[col] = None
    # How many erg pieces landed in the same WHOOP workout (warm-up + main set, etc.)
    out["n_erg_in_workout"] = out.groupby("whoop_workout_id")["concept2_id"].transform("size")
    shared = out["n_erg_in_workout"] > 1
    out.loc[shared, "note"] = (out.loc[shared, "note"] + "; ").str.lstrip("; ") + \
        "shares one WHOOP workout with another erg piece (HR/strain cover both)"
    out["matched"] = out["whoop_workout_id"].notna()
    return out


def build_match_report(matches: pd.DataFrame, erg: pd.DataFrame, whoop: pd.DataFrame) -> pd.DataFrame:
    """Readable CSV: every matched pair, then unmatched erg sessions, then unmatched
    WHOOP rowing workouts. (Unmatched lifts are normal, so they're left out.)"""
    e = erg[["concept2_id", "start_local", "description", "work_distance_m"]].rename(
        columns={"start_local": "erg_start_local", "description": "erg_description"})
    w = whoop[["whoop_workout_id", "start_local", "activity", "duration_min", "avg_hr", "strain"]].rename(
        columns={"start_local": "whoop_start_local", "activity": "whoop_activity"})
    m = matches.merge(e, on="concept2_id", how="left").merge(w, on="whoop_workout_id", how="left")
    m["status"] = m["matched"].map({True: "matched", False: "unmatched_erg"})

    used = set(matches["whoop_workout_id"].dropna())
    lonely = w[whoop["is_rowing"].values & ~w["whoop_workout_id"].isin(used).values].copy()
    lonely["status"] = "unmatched_whoop"
    lonely["note"] = "WHOOP rowing workout with no erg session (on-water row? forgot to sync?)"

    cols = ["status", "confidence", "score", "concept2_id", "erg_start_local", "erg_description",
            "work_distance_m", "whoop_workout_id", "whoop_start_local", "whoop_activity", "duration_min",
            "avg_hr", "strain", "overlap_pct", "start_gap_min", "duration_ratio", "method", "note"]
    report = pd.concat([m, lonely], ignore_index=True).reindex(columns=cols)
    order = {"matched": 0, "unmatched_erg": 1, "unmatched_whoop": 2}
    return report.sort_values(["status", "erg_start_local", "whoop_start_local"],
                              key=lambda s: s.map(order) if s.name == "status" else s).reset_index(drop=True)


def main() -> None:
    erg = pd.read_parquet(PROCESSED / "erg_sessions.parquet")
    erg = erg[erg["keep"]]  # drop duplicates/junk flagged at ingest
    whoop_path = PROCESSED / "whoop_workouts.parquet"
    if whoop_path.exists():
        whoop = pd.read_parquet(whoop_path)
    else:
        # Concept2-only run (WHOOP export not added yet): nothing to match against,
        # so every erg session is recorded as unmatched instead of crashing.
        print("no WHOOP workouts yet: every erg session will be marked unmatched")
        whoop = pd.DataFrame({
            "whoop_workout_id": pd.Series(dtype=str), "start_local": pd.Series(dtype="datetime64[ns]"),
            "start_utc": pd.Series(dtype="datetime64[ns, UTC]"), "end_utc": pd.Series(dtype="datetime64[ns, UTC]"),
            "is_rowing": pd.Series(dtype=bool), "activity": pd.Series(dtype=str), "duration_min": pd.Series(dtype=float),
            "avg_hr": pd.Series(dtype=float), "strain": pd.Series(dtype=float)})

    matches = match_sessions(erg, whoop, overrides=load_overrides())
    report = build_match_report(matches, erg, whoop)
    matches.to_parquet(PROCESSED / "session_matches.parquet", index=False)
    report.to_csv(PROCESSED / "match_report.csv", index=False)

    n = len(matches)
    print(f"erg sessions: {n} | matched: {matches['matched'].sum()} "
          f"({matches['confidence'].value_counts().to_dict()}) | unmatched: {(~matches['matched']).sum()}")
    print(f"WHOOP rowing workouts with no erg session: {(report['status'] == 'unmatched_whoop').sum()}")
    print(f"erg pieces sharing a WHOOP workout: {(matches['n_erg_in_workout'] > 1).sum()}")
    print(f"-> {PROCESSED / 'match_report.csv'}")


if __name__ == "__main__":
    main()
