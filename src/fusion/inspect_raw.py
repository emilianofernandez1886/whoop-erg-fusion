"""Print the actual schema of every raw export file.

Run this BEFORE writing or changing any parsing logic. WHOOP and Concept2 have
both changed their export formats over time, so we never assume column names:
we look first.

For each CSV under data/raw/ it prints:
  - row and column counts
  - each column's pandas dtype, null count and an example value
  - the first few rows
  - the min/max of any column that parses as a date/time
  - "oddities": empty columns, duplicate rows, pace/time-like strings
    (e.g. "1:52.3") that will need converting to seconds

Usage:
    uv run python -m fusion.inspect_raw              # defaults to data/raw
    uv run python -m fusion.inspect_raw path/to/dir
"""

from __future__ import annotations

import re
import sys
import warnings
from pathlib import Path

import pandas as pd

# Matches clock-style strings like "1:52.3", "8:15.4" or "1:02:15.0".
CLOCK_RE = re.compile(r"^\d{1,2}(:\d{2}){1,2}(\.\d+)?$")
N_PREVIEW_ROWS = 3


def read_csv_safely(path: Path) -> pd.DataFrame:
    """Read every column as text so we see exactly what is in the file.

    utf-8-sig strips the byte-order mark some exports put on the first header.
    """
    return pd.read_csv(path, dtype=str, encoding="utf-8-sig", keep_default_na=True)


def date_range(series: pd.Series) -> str | None:
    """Return 'min -> max' if most non-null values parse as datetimes."""
    values = series.dropna()
    if values.empty or values.str.fullmatch(r"-?\d+(\.\d+)?").all():
        return None  # pure numbers are not dates
    if values.str.strip().str.match(CLOCK_RE).mean() > 0.8:
        return None  # "1:52.3" is a pace/duration, not a time of day
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # silence "could not infer format"
        parsed = pd.to_datetime(values, errors="coerce", utc=False, format="mixed")
    if parsed.notna().mean() < 0.8:
        return None
    return f"{parsed.min()} -> {parsed.max()}"


def find_oddities(df: pd.DataFrame) -> list[str]:
    notes = []
    empty = [c for c in df.columns if df[c].isna().all()]
    if empty:
        notes.append(f"entirely empty columns: {empty}")
    n_dupes = int(df.duplicated().sum())
    if n_dupes:
        notes.append(f"{n_dupes} fully duplicated rows")
    for col in df.columns:
        values = df[col].dropna()
        if not values.empty and values.str.strip().str.match(CLOCK_RE).mean() > 0.8:
            notes.append(f"'{col}' looks like clock strings (e.g. '{values.iloc[0]}'): convert to seconds")
    unnamed = [c for c in df.columns if str(c).startswith("Unnamed")]
    if unnamed:
        notes.append(f"unnamed columns (trailing commas?): {unnamed}")
    return notes


def inspect_file(path: Path) -> None:
    print("=" * 100)
    print(f"FILE: {path}  ({path.stat().st_size:,} bytes)")
    try:
        df = read_csv_safely(path)
    except Exception as exc:  # report and keep going: one bad file shouldn't stop the survey
        print(f"  !! could not read as CSV: {exc}")
        return

    print(f"rows: {len(df):,}   columns: {df.shape[1]}")
    print("-" * 100)
    print(f"{'column':<45}{'nulls':>8}  {'date range / example'}")
    for col in df.columns:
        rng = date_range(df[col])
        non_null = df[col].dropna()
        example = rng if rng else (repr(non_null.iloc[0]) if not non_null.empty else "<all null>")
        print(f"{str(col)[:44]:<45}{int(df[col].isna().sum()):>8}  {example}")

    print("-" * 100)
    with pd.option_context("display.max_columns", None, "display.width", 250):
        print(df.head(N_PREVIEW_ROWS).T.to_string())

    notes = find_oddities(df)
    print("-" * 100)
    print("oddities:", *(notes or ["none spotted"]), sep="\n  - ")


def main(root: str = "data/raw") -> None:
    files = sorted(p for p in Path(root).rglob("*") if p.is_file() and not p.name.startswith("."))
    if not files:
        print(f"No files found under {root}/. Drop your exports into data/raw/whoop and data/raw/concept2.")
        return
    for path in files:
        if path.suffix.lower() != ".csv":
            print(f"skipping non-CSV file: {path}")
            continue
        inspect_file(path)


if __name__ == "__main__":
    main(*sys.argv[1:])
