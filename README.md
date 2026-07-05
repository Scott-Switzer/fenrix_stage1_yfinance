# Fenrix Stage 1 yfinance Collector

Small raw structured-data toolkit for the Fenrix Stage 1 company groups. It pulls yfinance data for a teammate's ticker CSV and writes CSV, Parquet, manifests, and an Excel workbook.

This repo does not collect options and does not anonymize numeric data yet. Outputs are raw/internal: they keep real tickers and real company names, while carrying assigned fake tickers and fake company names for the later centralized anonymization step.

## Install

```bash
python -m pip install -U yfinance pandas numpy pyarrow openpyxl
```

Python 3.10+ is required. No API keys are required.

## Teammate Quickstart

```bash
git clone <repo-url>
cd fenrix_stage1_yfinance
python -m pip install -U yfinance pandas numpy pyarrow openpyxl
cp tickers_template.csv tickers_yourname.csv
# edit tickers_yourname.csv
python stage1_audit_local.py --tickers-csv tickers_yourname.csv --out out_stage1_yourname/manifest/local_data_audit.csv --quick
python stage1_collect.py --tickers-csv tickers_yourname.csv --out out_stage1_yourname --years 8 --threads 8
python stage1_build_workbook.py --raw-dir out_stage1_yourname/raw --manifest-dir out_stage1_yourname/manifest --out out_stage1_yourname/workbook/Stage1_YOURNAME_RAW_STRUCTURED.xlsx
```

Replace the example rows in `tickers_template.csv` before running collection.

## Ticker CSV Schema

Use this schema:

```csv
ticker,company,fake_ticker,fake_company,sector_hint,owner
```

Required meaning:

- `ticker`: real public ticker used by yfinance.
- `company`: real company name, kept in raw/internal outputs.
- `fake_ticker`: reserved fake ticker for later anonymization.
- `fake_company`: reserved fake company name for later anonymization.
- `sector_hint`: sector label to preserve context.
- `owner`: teammate name.

Old files with `anon_id` and `anon_label` still work as input aliases for `fake_ticker` and `fake_company`, but new templates and docs use `fake_ticker` and `fake_company`.

Scott's reserved mapping is in `tickers_scott.csv`. Team-wide fake-name rules are in `ANONYMIZED_NAME_REGISTRY.md`.

## Scott Run

```bash
python stage1_collect.py \
  --tickers-csv tickers_scott.csv \
  --out out_stage1_scott \
  --years 8 \
  --threads 8
```

## Build Workbook

```bash
python stage1_build_workbook.py \
  --raw-dir out_stage1_scott/raw \
  --manifest-dir out_stage1_scott/manifest \
  --out out_stage1_scott/workbook/Stage1_SCOTT_RAW_STRUCTURED.xlsx
```

The workbook includes available raw combined tables and skips missing or empty tables while recording that in the README sheet and coverage report.

## Outputs

```text
out_stage1_yourname/raw/ohlcv_actions_daily.csv
out_stage1_yourname/raw/ohlcv_actions_daily.parquet
out_stage1_yourname/raw/by_ticker/{ticker}/{table_name}.csv
out_stage1_yourname/raw/combined/{table_name}.csv
out_stage1_yourname/raw/combined/{table_name}.parquet
out_stage1_yourname/manifest/coverage_report.csv
out_stage1_yourname/manifest/stage1_manifest.json
out_stage1_yourname/manifest/run.log
out_stage1_yourname/workbook/Stage1_YOURNAME_RAW_STRUCTURED.xlsx
```

Every collected output row carries the real `ticker` and `company`, the reserved `fake_ticker` and `fake_company`, `sector_hint`, `owner`, and `source = "yfinance"`.

## Safe Internal Outputs

SAFE INTERNAL OUTPUTS:

- `out_stage1_yourname/raw/`
- `out_stage1_yourname/workbook/`
- `out_stage1_yourname/manifest/`

NOT STUDENT-FACING YET:

- Everything produced by this repo is raw/internal until the centralized anonymization step.

## Why Options Are Excluded

Options chains are excluded because yfinance does not provide a reliable 7-year historical options panel. The Stage 1 requirement is 7+ years of structured data, so this toolkit focuses on daily OHLCV/actions and available structured equity tables.

## Future Anonymization

This repo only preserves fake ticker/name metadata for later use. The proposed method is in `ANONYMIZATION_METHOD_PROPOSAL.md`. Final identity replacement and numeric anonymization should happen centrally across all 32 companies.

## Known yfinance Limitations

yfinance is an unofficial Yahoo Finance interface. Availability varies by ticker and table; fields can change; some tables can be empty; and Yahoo can throttle or temporarily fail requests. The collector records failures instead of crashing the run.
