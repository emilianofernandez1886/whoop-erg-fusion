"""Tests for WHOOP timezone handling, cycle dating and recovery bands."""

from datetime import date, timedelta

import pandas as pd

from fusion.ingest_whoop import cycle_date, local_to_utc, parse_utc_offset, recovery_band


def test_parse_utc_offset():
    assert parse_utc_offset("UTC-05:00") == timedelta(hours=-5)
    assert parse_utc_offset("UTC+05:30") == timedelta(hours=5, minutes=30)
    assert parse_utc_offset("America/New_York") is None


def test_local_to_utc_handles_dst_and_iana_names():
    local = pd.Series(pd.to_datetime(["2026-10-20 08:00", "2026-11-20 08:00", "2026-11-20 08:00"]))
    tz = pd.Series(["UTC-04:00", "UTC-05:00", "America/New_York"])
    utc = local_to_utc(local, tz)
    # Same 08:00 wall-clock time is 12:00 UTC in EDT and 13:00 UTC in EST.
    assert utc.dt.hour.tolist() == [12, 13, 13]


def test_cycle_date_is_the_wake_up_day():
    assert cycle_date(pd.Timestamp("2026-12-04 23:30")) == date(2026, 12, 5)  # fell asleep before midnight
    assert cycle_date(pd.Timestamp("2026-12-05 01:00")) == date(2026, 12, 5)  # fell asleep after midnight


def test_recovery_band_boundaries():
    assert [recovery_band(x) for x in (100, 67, 66, 34, 33, 0)] == ["green", "green", "yellow", "yellow", "red", "red"]
    assert recovery_band(float("nan")) is None
