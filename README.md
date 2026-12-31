# WHOOP × Concept2 Erg Fusion

**Feel like you've plateaued? Your strain might say so. Your erg might say otherwise.**

I'm a lightweight rower at UCF. Every rower hits weeks where strain looks the same and recovery looks the same, and it
feels like a plateau. But WHOOP only measures what training **costs** (heart rate, strain,
recovery), not what it **produces**. The erg measures output (watts, pace, every stroke) but knows nothing about my body.

This project joins the two to tell the deeper story: **is the same effort quietly producing more power?** You could
work that out by hand from two apps. Nobody does, so the progress stays invisible. This pipeline does it automatically,
shows it in one picture, and ends with a [product spec](docs/feature_spec.md) for **Erg Mode**, the WHOOP feature
that would put it in front of every rower who thinks they're stuck.

**→ [Open the live report](https://emilianofernandez1886.github.io/whoop-erg-fusion/)**: one self-contained page built
from synthetic data (see [Privacy](#privacy)). The same file is in the repo at
[reports/erg_fusion_report.html](reports/erg_fusion_report.html) if you'd rather download it.

![Report overview: headline numbers and what WHOOP can't see](docs/img/overview.png)

## What it shows

| Metric | Question | Needs |
|---|---|---|
| **Same effort, more output** (the headline) | At the same heart rate, am I producing more watts than earlier in the block? | Concept2 + WHOOP |
| **Efficiency Factor** (watts ÷ WHOOP HR) | Am I producing more power per heartbeat? | Concept2 + WHOOP |
| **Strain per kJ** | How much strain does real work cost me? (shown as a curve: strain is nonlinear) | Concept2 + WHOOP |
| **Aerobic decoupling** | Does HR drift up while my output holds steady? (< 5% = durable) | Per-stroke HR |
| **Recovery & lift context** | Am I less efficient on yellow/red days, or after lifting? | Concept2 + WHOOP |
| **Session classification** | Steady / intervals / test / other, so efficiency is only compared like with like | Concept2 |

Every formula, why it matters and where it can mislead: **[docs/methodology.md](docs/methodology.md)**.

![Same effort, more output: watts at matched heart rate, earlier vs recent](docs/img/same_effort.png)

![Efficiency over time, by session type](docs/img/ef_trend.png)

![Aerobic decoupling for one steady piece](docs/img/decoupling.png)

## Findings

**From my real data so far** (15 Concept2 sessions, Nov–Dec 2026; my WHOOP export is pending, so WHOOP-side metrics come next):
- In a 2x6000m, stroke rate **rose** in the second rep (19.6 → 21.2 spm) while power fell, so **work per stroke dropped 11%**
  (403 → 357 J). Heart rate alone can't show that.
- **7 of 15 sessions** were back-to-back pieces (e.g. an easy piece, a flat-out 500m, then 7x500m within an hour), which
  WHOOP blends into one workout average. The pipeline only credits WHOOP's HR to a piece that's ≥ 80% of the erg time.
- 2 sessions were **arms-only rehab rows** after an injury: context neither device has, now tagged by hand.

**From the synthetic demo** (the pipeline recovers effects that were deliberately planted in the generated data):
at the **same heart rate, recent steady pieces produce +10 W (+6.6%)** compared with the first half of the block
(average HR within each band moved 0.5 bpm at most), steady efficiency **+12.6%** (142 → 166 W, while average HR rose from 141 to 146 bpm), two sessions with near-identical strain (6.3 vs 6.6)
containing **2.9x** different work, and decoupling under 5% on every measurable steady piece.

## How it works

```mermaid
flowchart LR
    subgraph Raw exports
        W[WHOOP CSVs<br/>workouts · cycles · sleeps]
        C[Concept2 Logbook CSV<br/>+ per-stroke CSVs]
    end
    W --> IW[ingest_whoop.py<br/>UTC + local time]
    C --> IC[ingest_concept2.py<br/>pace/time → seconds<br/>end-time → start-time<br/>dedupe & flag junk]
    IW --> P[(cleaned parquet)]
    IC --> P
    P --> M[match.py<br/>time-overlap scoring<br/>± manual overrides]
    M --> P
    P --> DB[(DuckDB<br/>schema.sql · views.sql)]
    DB --> MET[metrics.py<br/>session type · decoupling]
    MET --> DB
    DB --> A[sql/analysis/*.sql<br/>one question per file]
    DB --> R[report.py<br/>self-contained HTML]
```

Things I learned about the data along the way (all handled in code, all tested):
- **Concept2's `Date` is the workout's end time**, in local time with no zone. Verified: the UTC upload timestamp is
  always ~1 minute later. Start = end − (work + rest).
- **WHOOP gives a per-row UTC offset**, so travel and daylight saving convert correctly.
- **There's no shared ID between the two.** Sessions are matched by time overlap, with a score on overlap, start gap,
  duration and activity type, a ±15 min tolerance for auto-detect drift, and an override file for edge cases.
- **WHOOP's export has no heart-rate series inside a workout**, so decoupling needs HR broadcast from the WHOOP to the erg.
  Without it the metric says so instead of guessing.

## Run it

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
make setup     # install dependencies into .venv
```

```bash
make sample    # generate synthetic data and run the whole pipeline -> reports/erg_fusion_report.html
```

```bash
make test      # 48 tests: parsing, timezones, matching, SQL views, metric math
```

With your own data: put the WHOOP export in `data/raw/whoop/` and the Concept2 season CSV (+ any stroke CSVs) in
`data/raw/concept2/`, then:

```bash
make inspect   # print the real headers first: export formats change over time
```

```bash
make all       # ingest -> match -> db -> metrics -> analysis -> report (written to data/processed/, never committed)
```

Optional hand-edited files: `data/manual_matches.csv` (`concept2_id, whoop_workout_start`) and
`data/session_type_overrides.csv` (`concept2_id, session_type, note`).

## Repo structure

```
src/fusion/     ingest_whoop · ingest_concept2 · match · build_db · metrics · run_analysis · report · synth
sql/            schema.sql · views.sql · analysis/00–07 (one question per file)
docs/           methodology.md · feature_spec.md · img/
reports/        erg_fusion_report.html (synthetic demo)
data/sample/    synthetic raw data (committed)    data/raw, data/processed: personal, git-ignored
tests/          pytest suite
```

**Stack:** Python, pandas, DuckDB (real SQL: window functions, `QUALIFY`, date-range windows, keys as data checks),
Plotly, pytest, uv.

## Limitations

- **n = 1, small sample.** All results are descriptive (points, means, ranges). No p-values and no fitted models; groups
  with fewer than 5 sessions are flagged, and trend lines need 6+ sessions of a type.
- **Heart rate** is WHOOP's wrist optical HR. Its workout average covers rests and warm-ups, and it lags on sharp intervals.
- **Matching** relies on time overlap; sessions outside the tolerance stay unmatched rather than guessed.
- **Confounding:** recovery, lifting days and fitness change together over a training block.
- **WHOOP column names** in `ingest_whoop.py` follow WHOOP's documented export and will be re-checked against my real
  export when it arrives (the ingest fails loudly, listing the actual headers, if anything differs).

## Privacy

My raw exports and the working files built from them (`data/raw/`, `data/processed/`, `*.duckdb`, override files)
are git-ignored and never committed. The charts above and the **Synthetic demo** tab use data generated by `synth.py`.

The report has a **My real data** tab (`reports/my_data_report.html`). I've chosen to publish that rendered page: it shows
my own sessions and WHOOP metrics, but never the raw export files. Until my WHOOP export is added it shows an
"Awaiting WHOOP Data Export" placeholder; `make all` replaces it with the full report once the export is in `data/raw/whoop/`.

---
*Independent portfolio project. Not affiliated with or endorsed by WHOOP or Concept2.*
