"""Run every query in sql/analysis/ (in file-name order) and print the results.

Each file answers one question; its header comment states the question.
Usage: python -m fusion.run_analysis            (all queries)
       python -m fusion.run_analysis 04         (files starting with '04')
"""

import sys

import duckdb
import pandas as pd

from fusion.build_db import DB_PATH, SQL_DIR


def question_of(sql: str) -> str:
    for line in sql.splitlines():
        if line.startswith("-- Question:"):
            return line.removeprefix("-- Question:").strip()
    return ""


def main(prefix: str = "") -> None:
    con = duckdb.connect(str(DB_PATH), read_only=True)
    with pd.option_context("display.width", 200, "display.max_columns", 20, "display.max_rows", 40):
        for path in sorted((SQL_DIR / "analysis").glob(f"{prefix}*.sql")):
            sql = path.read_text()
            print(f"\n=== {path.name}: {question_of(sql)}")
            result = con.execute(sql).df()
            print(result.to_string(index=False) if not result.empty else "(no rows: not enough data yet)")
    con.close()


if __name__ == "__main__":
    main(*sys.argv[1:])
