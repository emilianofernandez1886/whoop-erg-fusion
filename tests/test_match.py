"""Tests for matching erg sessions to WHOOP workouts.

Each test builds a tiny hand-made dataset so the expected answer is obvious.
"""

import pandas as pd

from fusion.ingest_whoop import local_to_utc
from fusion.match import match_sessions, score_candidate

T = lambda s: pd.Timestamp(s, tz="UTC")


def erg(*sessions):
    """sessions: (concept2_id, start_utc, end_utc)"""
    return pd.DataFrame([{"concept2_id": i, "start_utc": T(s), "end_utc": T(e), "has_clock_time": True}
                         for i, s, e in sessions])


def whoop(*workouts):
    """workouts: (id, start_utc, end_utc, is_rowing)"""
    return pd.DataFrame([{"whoop_workout_id": i, "start_utc": T(s), "end_utc": T(e),
                          "start_local": pd.Timestamp(s), "is_rowing": r} for i, s, e, r in workouts])


def test_clean_match():
    m = match_sessions(erg((1, "2026-12-09 14:48", "2026-12-09 15:16")),
                       whoop(("W1", "2026-12-09 14:50", "2026-12-09 15:18", True)))
    assert m.loc[0, "whoop_workout_id"] == "W1"
    assert m.loc[0, "confidence"] == "high"


def test_timezone_shifted_match():
    # Concept2 logged 09:00-09:30 New York time; WHOOP logged the same piece
    # as 08:02-08:33 because the band was set to Chicago time. After converting
    # both to UTC they line up.
    e_utc = local_to_utc(pd.Series(pd.to_datetime(["2026-12-09 09:00", "2026-12-09 09:30"])),
                         pd.Series(["America/New_York"] * 2))
    w_utc = local_to_utc(pd.Series(pd.to_datetime(["2026-12-09 08:02", "2026-12-09 08:33"])),
                         pd.Series(["UTC-06:00"] * 2))
    e = pd.DataFrame([{"concept2_id": 1, "start_utc": e_utc[0], "end_utc": e_utc[1], "has_clock_time": True}])
    w = pd.DataFrame([{"whoop_workout_id": "W1", "start_utc": w_utc[0], "end_utc": w_utc[1],
                       "start_local": pd.Timestamp("2026-12-09 08:02"), "is_rowing": True}])
    m = match_sessions(e, w)
    assert m.loc[0, "whoop_workout_id"] == "W1"


def test_no_match_when_nothing_nearby():
    m = match_sessions(erg((1, "2026-12-09 14:00", "2026-12-09 14:30")),
                       whoop(("W1", "2026-12-09 18:00", "2026-12-09 19:00", True)))
    assert not m.loc[0, "matched"]
    assert "no WHOOP workout" in m.loc[0, "note"]


def test_two_erg_pieces_inside_one_whoop_workout():
    # Warm-up 1000m then a 6x500m set, all inside one WHOOP "Rowing" activity.
    m = match_sessions(erg((1, "2026-12-12 13:23", "2026-12-12 13:28"),
                           (2, "2026-12-12 13:32", "2026-12-12 14:00")),
                       whoop(("W1", "2026-12-12 13:24", "2026-12-12 14:02", True)))
    assert m["whoop_workout_id"].tolist() == ["W1", "W1"]
    assert m["n_erg_in_workout"].tolist() == [2, 2]
    assert m["note"].str.contains("shares one WHOOP workout").all()


def test_drift_within_tolerance_still_matches():
    # WHOOP auto-detect started 12 min late.
    m = match_sessions(erg((1, "2026-12-09 14:00", "2026-12-09 14:50")),
                       whoop(("W1", "2026-12-09 14:12", "2026-12-09 14:52", True)))
    assert m.loc[0, "matched"]


def test_prefers_rowing_over_overlapping_lift():
    m = match_sessions(erg((1, "2026-12-09 14:00", "2026-12-09 14:30")),
                       whoop(("LIFT", "2026-12-09 13:30", "2026-12-09 14:35", False),
                             ("ROW", "2026-12-09 14:01", "2026-12-09 14:31", True)))
    assert m.loc[0, "whoop_workout_id"] == "ROW"


def test_manual_override_wins_and_can_force_no_match():
    e = erg((1, "2026-12-09 14:00", "2026-12-09 14:30"), (2, "2026-12-10 14:00", "2026-12-10 14:30"))
    w = whoop(("W1", "2026-12-09 14:00", "2026-12-09 14:30", True),
              ("W2", "2026-12-10 20:00", "2026-12-10 21:00", True))
    m = match_sessions(e, w, overrides={1: None, 2: "2026-12-10 20:00"})
    assert not m.loc[0, "matched"] and m.loc[0, "method"] == "manual"
    assert m.loc[1, "whoop_workout_id"] == "W2"


def test_entry_without_clock_time_is_not_guessed():
    e = erg((1, "2026-12-09 00:00", "2026-12-09 00:20"))
    e["has_clock_time"] = False
    m = match_sessions(e, whoop(("W1", "2026-12-09 00:00", "2026-12-09 00:20", True)))
    assert not m.loc[0, "matched"]


def test_score_is_one_for_identical_windows():
    s = score_candidate(T("2026-12-09 14:00"), T("2026-12-09 14:30"),
                        T("2026-12-09 14:00"), T("2026-12-09 14:30"), True)
    assert s["score"] == 1.0


def test_no_whoop_data_yet_marks_everything_unmatched():
    # Concept2-only run: an empty WHOOP table must not crash, and every score
    # column still exists so the database load works.
    empty = whoop(("W", "2026-12-01 00:00", "2026-12-01 00:10", True)).iloc[0:0]
    m = match_sessions(erg((1, "2026-12-09 14:48", "2026-12-09 15:16")), empty)
    assert not m.loc[0, "matched"]
    assert {"score", "overlap_pct", "start_gap_min", "duration_ratio"} <= set(m.columns)
