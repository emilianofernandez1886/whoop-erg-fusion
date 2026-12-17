"""One place that decides which data folder the pipeline reads and writes.

Real data:      data/raw/...         -> data/processed/...
Synthetic demo: data/sample/raw/...  -> data/sample/processed/...

Switch with an environment variable, e.g. `FUSION_DATA=data/sample make ingest`
(`make sample` does this for you). Nothing else in the code changes.
"""

import os
from pathlib import Path

DATA_ROOT = Path(os.environ.get("FUSION_DATA", "data"))
RAW_WHOOP = DATA_ROOT / "raw" / "whoop"
RAW_CONCEPT2 = DATA_ROOT / "raw" / "concept2"
PROCESSED = DATA_ROOT / "processed"
