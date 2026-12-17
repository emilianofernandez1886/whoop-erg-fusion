# Pipeline entry points. `make help`-style comments after each target.
# Real data:  make ingest          (reads data/raw, writes data/processed)
# Demo data:  make sample          (generates + reads data/sample/raw, writes data/sample/processed)

all: ingest match db metrics analysis report   ## full pipeline on your real data
.PHONY: all setup inspect ingest match db metrics analysis report sample test

setup:            ## create the venv and install dependencies
	uv sync

inspect:          ## print the real schema of every raw export (run before parsing)
	uv run python -m fusion.inspect_raw $(or $(FUSION_DATA),data)/raw

ingest:           ## raw CSVs -> cleaned parquet
	uv run python -m fusion.ingest_concept2
	uv run python -m fusion.ingest_whoop

match:            ## link erg sessions to WHOOP workouts -> session_matches + match_report.csv
	uv run python -m fusion.match

db:               ## load everything into DuckDB (fusion.duckdb) and create the fused views
	uv run python -m fusion.build_db

metrics:          ## session types, decoupling, + SQL metric views (needs db)
	uv run python -m fusion.metrics

analysis:         ## run every question in sql/analysis/ and print the answers
	uv run python -m fusion.run_analysis

report:           ## build the HTML report (sample -> reports/erg_fusion_report.html, real -> reports/my_data_report.html)
	uv run python -m fusion.report

sample:           ## regenerate synthetic data and run the pipeline on it
	uv run python -m fusion.synth
	FUSION_DATA=data/sample $(MAKE) --no-print-directory ingest match db metrics analysis report

test:
	uv run pytest -q
