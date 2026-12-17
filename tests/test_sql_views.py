"""Tests for the SQL in sql/schema.sql and sql/views.sql, run on a tiny in-memory DuckDB."""

from pathlib import Path

import duckdb
import pytest

SQL = Path(__file__).resolve().parents[1] / "sql"


@pytest.fixture
def con():
    c = duckdb.connect()  # in-memory
    c.execute("SET TimeZone = 'UTC'")
    c.execute((SQL / "schema.sql").read_text())
    yield c
    c.close()


def create_views(c):
    c.execute((SQL / "views.sql").read_text())


def test_rolling_load_uses_prior_days_only_and_counts_gaps(con):
    # Days 1..10 of December with day_strain = day number, but day 9 is missing.
    for day in [1, 2, 3, 4, 5, 6, 7, 8, 10]:
        con.execute("INSERT INTO whoop_cycles (cycle_date, day_strain) VALUES (?, ?)", [f"2026-12-{day:02d}", day])
    create_views(con)
    avg7, n7 = con.execute(
        "SELECT strain_avg_prior_7d, days_logged_prior_7d FROM v_daily_context WHERE day = '2026-12-10'"
    ).fetchone()
    # Prior 7 days = Dec 3..9; Dec 9 is missing, Dec 10 itself is excluded.
    assert n7 == 6
    assert avg7 == pytest.approx((3 + 4 + 5 + 6 + 7 + 8) / 6)


def test_whoop_hr_only_attributed_to_the_main_piece_and_lift_flag(con):
    con.execute("""
        INSERT INTO erg_sessions (concept2_id, start_utc, end_utc, session_date_local, keep, description) VALUES
          (1, '2026-12-12 13:00Z', '2026-12-12 13:05Z', '2026-12-12', TRUE, 'warm-up'),
          (2, '2026-12-12 13:08Z', '2026-12-12 13:38Z', '2026-12-12', TRUE, 'main set')
    """)
    con.execute("""
        INSERT INTO whoop_workouts (whoop_workout_id, start_utc, end_utc, workout_date_local, is_rowing, is_lift, avg_hr) VALUES
          ('ROW',  '2026-12-12 13:01Z', '2026-12-12 13:40Z', '2026-12-12', TRUE,  FALSE, 160),
          ('LIFT', '2026-12-11 22:00Z', '2026-12-11 23:00Z', '2026-12-11', FALSE, TRUE,  110)
    """)
    con.execute("""
        INSERT INTO session_matches (concept2_id, whoop_workout_id, matched, n_erg_in_workout) VALUES
          (1, 'ROW', TRUE, 2), (2, 'ROW', TRUE, 2)
    """)
    create_views(con)
    rows = con.execute(
        "SELECT concept2_id, hr_attributable, lifted_previous_day FROM v_erg_fused ORDER BY concept2_id"
    ).fetchall()
    # 30 of 35 erg minutes (86%) are the main set -> it gets WHOOP's HR; the warm-up doesn't.
    assert rows == [(1, False, True), (2, True, True)]


def test_same_effort_compares_watts_within_hr_band_and_drops_thin_bands():
    # Stand-in for v_erg_metrics with just the columns query 08 reads.
    c = duckdb.connect()
    c.execute("""
        CREATE TABLE v_erg_metrics AS SELECT * FROM (VALUES
          -- 140-144 bpm band: 2 earlier at 150 W, 2 recent at 160 W -> +10 W
          (DATE '2026-06-01', 'steady',    141.0, 150.0, 1.06),
          (DATE '2026-06-10', 'steady',    143.0, 150.0, 1.05),
          (DATE '2026-07-20', 'steady',    142.0, 160.0, 1.13),
          (DATE '2026-07-31', 'steady',    144.0, 160.0, 1.11),
          -- 150-154 band: only 1 earlier session -> not shown
          (DATE '2026-06-05', 'steady',    151.0, 170.0, 1.13),
          (DATE '2026-07-25', 'steady',    152.0, 180.0, 1.18),
          (DATE '2026-07-26', 'steady',    153.0, 181.0, 1.18),
          -- intervals and sessions without WHOOP HR (ef NULL) are ignored
          (DATE '2026-07-22', 'intervals', 142.0, 250.0, 1.76),
          (DATE '2026-07-23', 'steady',    NULL,  200.0, NULL)
        ) t(session_date_local, session_type, whoop_avg_hr, avg_watts, ef)
    """)
    df = c.execute((SQL / "analysis" / "08_same_effort_more_output.sql").read_text()).df()
    assert df["hr_band_lo"].tolist() == [140]
    r = df.iloc[0]
    assert (r.n_earlier, r.n_recent) == (2, 2)
    assert r.watts_change == pytest.approx(10.0)
    assert r["pct_change"] == pytest.approx(6.7)
    assert bool(r.thin)  # fewer than 3 sessions in a half is flagged
