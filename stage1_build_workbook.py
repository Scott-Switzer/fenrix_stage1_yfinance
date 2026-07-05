#!/usr/bin/env python3
"""Build a compact Excel workbook from Stage 1 raw yfinance outputs."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import openpyxl  # noqa: F401 - used by pandas ExcelWriter engine
import pandas as pd


SHEET_SOURCES = [
    ("OHLCV_Daily", ["ohlcv_actions_daily.csv"]),
    ("Income_Annual", ["combined/income_statement_annual.csv"]),
    ("Income_Quarterly", ["combined/income_statement_quarterly.csv"]),
    ("Balance_Annual", ["combined/balance_sheet_annual.csv"]),
    ("Balance_Quarterly", ["combined/balance_sheet_quarterly.csv"]),
    ("Cash_Flow_Annual", ["combined/cash_flow_annual.csv"]),
    ("Cash_Flow_Quarterly", ["combined/cash_flow_quarterly.csv"]),
    ("Valuation", ["combined/valuation_measures.csv"]),
    ("Earnings_Estimates", ["combined/earnings_estimate.csv"]),
    ("Revenue_Estimates", ["combined/revenue_estimate.csv"]),
    ("EPS_Trends", ["combined/eps_trend.csv"]),
    ("Growth_Estimates", ["combined/growth_estimates.csv"]),
    ("Analyst_Recs", ["combined/recommendations.csv", "combined/recommendations_summary.csv"]),
    ("Analyst_Targets", ["combined/analyst_price_targets.csv"]),
    ("Holders", ["combined/major_holders.csv", "combined/institutional_holders.csv", "combined/mutualfund_holders.csv"]),
    ("Insiders", ["combined/insider_transactions.csv", "combined/insider_purchases.csv", "combined/insider_roster.csv"]),
    ("Shares", ["combined/shares.csv", "combined/shares_full.csv"]),
    ("SEC_Filings", ["combined/sec_filings.csv"]),
]


def read_csv_if_exists(path: Path, source_table: str | None = None) -> pd.DataFrame:
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame()
    df = pd.read_csv(path)
    if source_table is not None and not df.empty:
        df.insert(0, "source_table", source_table)
    return df


def load_sheet(raw_dir: Path, rel_paths: list[str]) -> tuple[pd.DataFrame, list[str]]:
    frames: list[pd.DataFrame] = []
    used: list[str] = []
    for rel in rel_paths:
        path = raw_dir / rel
        source_table = Path(rel).stem if len(rel_paths) > 1 else None
        df = read_csv_if_exists(path, source_table=source_table)
        if not df.empty:
            frames.append(df)
            used.append(str(path))
    if not frames:
        return pd.DataFrame(), used
    return pd.concat(frames, ignore_index=True, sort=False), used


def load_manifest(manifest_dir: Path) -> dict[str, Any]:
    path = manifest_dir / "stage1_manifest.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def ticker_map_from_manifest(manifest: dict[str, Any], raw_dir: Path) -> pd.DataFrame:
    records = manifest.get("tickers") or []
    if records:
        df = pd.DataFrame(records)
        if "fake_ticker" not in df.columns and "anon_id" in df.columns:
            df["fake_ticker"] = df["anon_id"]
        if "fake_company" not in df.columns and "anon_label" in df.columns:
            df["fake_company"] = df["anon_label"]
        cols = [c for c in ["ticker", "company", "fake_ticker", "fake_company", "sector_hint", "owner"] if c in df.columns]
        return df[cols] if cols else df
    ohlcv = read_csv_if_exists(raw_dir / "ohlcv_actions_daily.csv")
    if ohlcv.empty:
        return pd.DataFrame()
    if "fake_ticker" not in ohlcv.columns and "anon_id" in ohlcv.columns:
        ohlcv["fake_ticker"] = ohlcv["anon_id"]
    if "fake_company" not in ohlcv.columns and "anon_label" in ohlcv.columns:
        ohlcv["fake_company"] = ohlcv["anon_label"]
    cols = [c for c in ["ticker", "company", "fake_ticker", "fake_company", "sector_hint", "owner"] if c in ohlcv.columns]
    return ohlcv[cols].drop_duplicates().sort_values(cols[:1]).reset_index(drop=True)


def readme_sheet(manifest: dict[str, Any], included: list[str], skipped: list[str]) -> pd.DataFrame:
    rows = [
        ("generated_at", datetime.now(timezone.utc).replace(microsecond=0).isoformat()),
        ("run_timestamp", manifest.get("run_timestamp", "")),
        ("years_requested", manifest.get("years_requested", "")),
        ("start_date", manifest.get("start_date", "")),
        ("end_date", manifest.get("end_date", "")),
        ("safe_internal_use", "Workbook contains raw yfinance data with real tickers; use internally only."),
        ("student_facing_status", "Not student-facing yet. Future anonymization plan is in README.md."),
        ("included_sheets", ", ".join(included)),
        ("skipped_empty_or_missing", ", ".join(skipped)),
    ]
    return pd.DataFrame(rows, columns=["field", "value"])


def write_sheet(writer: pd.ExcelWriter, sheet_name: str, df: pd.DataFrame) -> None:
    if df.empty:
        return
    max_rows = 1_048_000
    out = df.head(max_rows).copy()
    out.to_excel(writer, sheet_name=sheet_name, index=False)


def format_workbook(path: Path) -> None:
    wb = openpyxl.load_workbook(path)
    for ws in wb.worksheets:
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for col in ws.columns:
            letter = col[0].column_letter
            max_len = 10
            for cell in col[:50]:
                if cell.value is not None:
                    max_len = max(max_len, min(42, len(str(cell.value)) + 2))
            ws.column_dimensions[letter].width = max_len
    wb.save(path)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build Stage 1 raw structured Excel workbook.")
    parser.add_argument("--raw-dir", default="out_stage1_scott/raw")
    parser.add_argument("--manifest-dir", default="out_stage1_scott/manifest")
    parser.add_argument("--out", default="out_stage1_scott/workbook/Stage1_SCOTT_RAW_STRUCTURED.xlsx")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    base = Path(__file__).resolve().parent
    raw_dir = Path(args.raw_dir)
    manifest_dir = Path(args.manifest_dir)
    out = Path(args.out)
    if not raw_dir.is_absolute():
        raw_dir = base / raw_dir
    if not manifest_dir.is_absolute():
        manifest_dir = base / manifest_dir
    if not out.is_absolute():
        out = base / out
    out.parent.mkdir(parents=True, exist_ok=True)

    manifest = load_manifest(manifest_dir)
    sheet_frames: dict[str, pd.DataFrame] = {}
    included: list[str] = []
    skipped: list[str] = []

    ticker_map = ticker_map_from_manifest(manifest, raw_dir)
    if not ticker_map.empty:
        sheet_frames["Ticker_Map"] = ticker_map
        included.append("Ticker_Map")
    else:
        skipped.append("Ticker_Map")

    for sheet_name, rel_paths in SHEET_SOURCES:
        df, _ = load_sheet(raw_dir, rel_paths)
        if df.empty:
            skipped.append(sheet_name)
        else:
            sheet_frames[sheet_name] = df
            included.append(sheet_name)

    coverage = read_csv_if_exists(manifest_dir / "coverage_report.csv")
    if not coverage.empty:
        sheet_frames["Coverage_Report"] = coverage
        included.append("Coverage_Report")
    else:
        skipped.append("Coverage_Report")

    readme = readme_sheet(manifest, included, skipped)
    with pd.ExcelWriter(out, engine="openpyxl") as writer:
        write_sheet(writer, "README", readme)
        for sheet_name, df in sheet_frames.items():
            write_sheet(writer, sheet_name, df)
    format_workbook(out)
    print(f"Wrote {out}")
    print(f"Included sheets: {', '.join(['README'] + included)}")
    if skipped:
        print(f"Skipped empty/missing: {', '.join(skipped)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
