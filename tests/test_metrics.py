"""Tests for the metric formulas in metrics.py."""

import numpy as np
import pandas as pd
import pytest

from fusion.metrics import aerobic_decoupling, classify_session, efficiency_factor, strain_per_kj, work_kj


def test_efficiency_factor():
    assert efficiency_factor(150, 145) == pytest.approx(1.0345, abs=1e-4)
    assert efficiency_factor(150, None) is None
    assert efficiency_factor(150, 0) is None


def test_work_kj_matches_real_session():
    # Real 2x6000m: 127 W average over 3360.8 s of work.
    assert work_kj(127, 3360.8) == pytest.approx(426.8, abs=0.1)


def test_strain_per_kj_guards_zero_work():
    assert strain_per_kj(10.0, 400) == pytest.approx(0.025)
    assert strain_per_kj(10.0, 0) is None


@pytest.mark.parametrize(
    "n_reps, rep_m, work_s, rate, expected",
    [  # real sessions from the Concept2 export
        (2, 6000, 3360.8, 20, "steady"),      # 2x6000m/2:00r
        (3, 3000, 2427.2, 17, "steady"),      # 3x3000m/3:00r
        (1, 12000, 3384.5, 19, "steady"),     # 12000m
        (1, None, 1800, 18, "steady"),        # 30:00
        (6, 500, 660.7, 28, "intervals"),     # 6x500m/3:00r
        (5, 250, 266, 27, "intervals"),       # 5x250m/2:00r
        (1, 500, 100.2, 30, "test"),          # 1x500m flat out
        (1, 2000, 405, 32, "test"),           # 2k test
        (1, 500, 165.3, 15, "other"),         # easy 500m warm-up
        (1, 2000, 636.3, 18, "other"),        # easy 2000m, not a test
        (None, None, 278.8, 16, "other"),     # '4:38 row' unparseable -> other
    ],
)
def test_classify_session(n_reps, rep_m, work_s, rate, expected):
    assert classify_session(n_reps, rep_m, work_s, rate) == expected


def fake_strokes(minutes=40, watts=150.0, hr_start=140.0, hr_end=None, with_hr=True):
    t = np.arange(0, minutes * 60, 3.0)  # one stroke every 3 s (20 spm)
    hr = np.linspace(hr_start, hr_end or hr_start, len(t)) if with_hr else np.full(len(t), np.nan)
    return pd.DataFrame({"session_elapsed_s": t, "watts": watts, "c2_hr": hr, "is_rest_stroke": False})


def test_decoupling_zero_when_hr_flat():
    assert aerobic_decoupling(fake_strokes())["decoupling_pct"] == pytest.approx(0, abs=1e-9)


def test_decoupling_positive_when_hr_drifts_up():
    r = aerobic_decoupling(fake_strokes(hr_start=140, hr_end=150))
    # After skipping 5 min, half-averages are ~143.4 vs ~147.8 bpm at constant watts -> ~3% decoupling.
    assert 2 < r["decoupling_pct"] < 4
    assert r["decoupling_note"] == "ok"


def test_decoupling_refuses_without_hr():
    r = aerobic_decoupling(fake_strokes(with_hr=False))
    assert r["decoupling_pct"] is None
    assert "no in-session HR" in r["decoupling_note"]


def test_decoupling_refuses_short_pieces():
    r = aerobic_decoupling(fake_strokes(minutes=12))
    assert r["decoupling_pct"] is None and r["decoupling_note"].startswith("too short")


def test_type_override_with_note(tmp_path):
    from fusion.metrics import compute_session_metrics, load_type_overrides

    f = tmp_path / "overrides.csv"
    f.write_text("concept2_id,session_type,note\n1,other,arms only (injury rehab)\n")
    overrides = load_type_overrides(f)
    sessions = pd.DataFrame([{"concept2_id": 1, "n_reps": 1, "rep_distance_m": 2000, "work_time_s": 2000, "stroke_rate_spm": 18},
                             {"concept2_id": 2, "n_reps": 1, "rep_distance_m": 6000, "work_time_s": 1700, "stroke_rate_spm": 20}])
    strokes = pd.DataFrame(columns=["concept2_id", "session_elapsed_s", "watts", "c2_hr", "is_rest_stroke"])
    m = compute_session_metrics(sessions, strokes, overrides).set_index("concept2_id")
    assert m.loc[1, ["session_type", "type_source", "type_note"]].tolist() == ["other", "manual", "arms only (injury rehab)"]
    assert m.loc[2, "type_source"] == "rules"


def test_fmt_pace():
    from fusion.report import fmt_pace
    assert fmt_pace(112.3) == "1:52.3"
    assert fmt_pace(100.0) == "1:40.0"
    assert fmt_pace(float("nan")) == "–"
