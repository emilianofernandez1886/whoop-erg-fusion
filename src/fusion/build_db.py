"""Build data/processed/fusion.duckdb from the cleaned parquet files.

Steps:
  1. Start from an empty database file (rebuilt from scratch every run, so it
     always reflects the current parquet files).
  2. Run sql/schema.sql to create the six tables.
  3. Load each parquet file into its table. Only the columns the table defines
     are copied; a missing column is a loud error.
  4. Run sql/views.sql to create the fused views.
  5. Print row counts and the data-coverage query as a sanity check.

Tables whose parquet file doesn't exist yet (e.g. WHOOP before the export
arrives) are left empty, and the views still work; they just return no rows.
"""

from __future__ import annotations

from pathlib import Path

import duckdb

from fusion.paths import PROCESSED

SQL_DIR = Path(__file__).resolve().parents[2] / "sql"
DB_PATH = PROCESSED / "fusion.duckdb"

# Parents before children, so foreign keys resolve.
TABLES = ["erg_sessions", "erg_strokes", "whoop_workouts", "whoop_cycles", "whoop_sleeps", "session_matches"]


def table_columns(con: duckdb.DuckDBPyConnection, table: str) -> list[str]:
    rows = con.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = ? ORDER BY ordinal_position",
        [table],
    ).fetchall()
    return [r[0] for r in rows]


def build(db_path: Path = DB_PATH, processed: Path = PROCESSED) -> duckdb.DuckDBPyConnection:
    db_path.unlink(missing_ok=True)
    con = duckdb.connect(str(db_path))
    con.execute("SET TimeZone = 'UTC'")  # show TIMESTAMPTZ values in UTC
    con.execute((SQL_DIR / "schema.sql").read_text())

    for table in TABLES:
        source = processed / f"{table}.parquet"
        if not source.exists() or con.execute("SELECT count(*) FROM read_parquet(?)", [str(source)]).fetchone()[0] == 0:
            print(f"  {table:<16} (no data yet, left empty)")
            continue
        cols = ", ".join(table_columns(con, table))
        con.execute(f"INSERT INTO {table} ({cols}) SELECT {cols} FROM read_parquet(?)", [str(source)])

    con.execute((SQL_DIR / "views.sql").read_text())
    return con


def main() -> None:
    con = build()
    print(f"built {DB_PATH}")
    for name in TABLES + ["v_daily_context", "v_erg_fused"]:
        print(f"  {name:<16} {con.execute(f'SELECT count(*) FROM {name}').fetchone()[0]:>6} rows")
    print("\ncoverage (sql/analysis/00_data_coverage.sql):")
    print(con.execute((SQL_DIR / "analysis" / "00_data_coverage.sql").read_text()).df().to_string(index=False))
    con.close()


if __name__ == "__main__":
    main()
