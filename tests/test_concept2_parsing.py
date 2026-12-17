"""Tests for Concept2 parsing helpers. Expected values come from the real export."""

import pytest

from fusion.ingest_concept2 import clock_to_seconds, parse_description, watts_from_pace


@pytest.mark.parametrize(
    "text, expected",
    [("1:52.3", 112.3), ("56:00.8", 3360.8), ("4:00.0", 240.0), ("1:02:15.0", 3735.0), ("", None), (None, None)],
)
def test_clock_to_seconds(text, expected):
    assert clock_to_seconds(text) == pytest.approx(expected) if expected else clock_to_seconds(text) is None


@pytest.mark.parametrize(
    "pace_str, logged_watts",
    [("2:20.0", 127), ("1:50.1", 262), ("1:40.2", 348), ("2:34.1", 96)],  # rows from the season export
)
def test_watts_from_pace_matches_logbook(pace_str, logged_watts):
    # Logbook rounds to whole watts, so allow +/-1.
    assert watts_from_pace(clock_to_seconds(pace_str)) == pytest.approx(logged_watts, abs=1)


def test_parse_description_intervals():
    d = parse_description("6x500m/3:00r row")
    assert (d["n_reps"], d["rep_distance_m"], d["planned_rest_s"]) == (6, 500.0, 180.0)


def test_parse_description_single_pieces():
    assert parse_description("6000m row")["rep_distance_m"] == 6000.0
    assert parse_description("30:00 row")["rep_time_s"] == 1800.0
    assert parse_description("30:00.0 row")["rep_time_s"] == 1800.0


def test_parse_description_unknown():
    assert parse_description("just rowing")["n_reps"] is None
