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
