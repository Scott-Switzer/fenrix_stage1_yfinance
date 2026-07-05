#!/usr/bin/env python3
"""Find local structured data candidates before or after Stage 1 yfinance pulls."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow.parquet as pq


EXTENSIONS = {".csv", ".xlsx", ".parquet", ".json", ".jsonl", ".feather", ".pickle", ".pkl"}
DEFAULT_ROOTS = [
    "/Users/scottthomasswitzer/Documents/Fenrix_Financial_News_anon",
    "~/Desktop/FenriXFinance",
    "~/Desktop/FIN496FP",
    "~/Documents",
    "~/Desktop",
    "~/Downloads",
]
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".next",
    ".cache",
    "Library",
}
OHLCV_HINTS = {"date", "ticker", "symbol", "open", "high", "low", "close", "adj_close", "adj close", "volume"}
NAME_HINTS = {
    "fenrix",
    "finance",
    "financial",
    "fundamental",
    "market",
    "ohlcv",
    "price",
    "prices",
    "quote",
    "stage1",
    "structured",
    "ticker",
    "tickers",
    "yahoo",
    "yfinance",
    "anon",
    "company",
    "companies",
}


def expand(path: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(path))).resolve()


def read_ticker_sets(path: Path) -> tuple[set[str], set[str]]:
    df = pd.read_csv(path, dtype=str).fillna("")
    tickers = set(df.get("ticker", pd.Series(dtype=str)).str.upper().str.strip())
    fake_tickers = {x for x in set(df.get("fake_ticker", pd.Series(dtype=str)).str.upper().str.strip()) if x}
    if not fake_tickers and "anon_id" in df.columns:
        fake_tickers = {x for x in set(df["anon_id"].str.upper().str.strip()) if x}
    return {x for x in tickers if x}, fake_tickers


def count_csv_rows(path: Path) -> int | None:
    try:
        with path.open("rb") as handle:
            lines = sum(1 for _ in handle)
        return max(0, lines - 1)
    except Exception:
        return None


def sample_file(path: Path, quick: bool) -> tuple[pd.DataFrame, int | None, str]:
    try:
        suffix = path.suffix.lower()
        nrows = 250 if quick else 2000
        if suffix == ".csv":
            df = pd.read_csv(path, nrows=nrows)
            return df, count_csv_rows(path), ""
        if suffix == ".xlsx":
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                df = pd.read_excel(path, nrows=nrows)
            return df, len(df), ""
        if suffix == ".parquet":
            meta = pq.ParquetFile(path).metadata
            df = pd.read_parquet(path)
            if len(df) > nrows:
                df = df.head(nrows)
            return df, int(meta.num_rows), ""
        if suffix == ".feather":
            df = pd.read_feather(path)
            rows = len(df)
            if rows > nrows:
                df = df.head(nrows)
            return df, rows, ""
        if suffix == ".jsonl":
            df = pd.read_json(path, lines=True, nrows=nrows)
            return df, len(df), ""
        if suffix == ".json":
            df = pd.read_json(path)
            if len(df) > nrows:
                df = df.head(nrows)
            return df, len(df), ""
        if suffix in {".pickle", ".pkl"} and path.stat().st_size < 50_000_000:
            df = pd.read_pickle(path)
            if not isinstance(df, pd.DataFrame):
                df = pd.DataFrame([{"value": json.dumps(df, default=str)[:2000]}])
            rows = len(df)
            if rows > nrows:
                df = df.head(nrows)
            return df, rows, ""
    except Exception as exc:
        return pd.DataFrame(), None, str(exc)[:300]
    return pd.DataFrame(), None, "unsupported file type"


def detect_hits(df: pd.DataFrame, tickers: set[str], fake_tickers: set[str]) -> tuple[str, str]:
    if df.empty:
        return "", ""
    text = (" ".join(map(str, df.columns)) + " " + df.astype(str).head(80).to_string()).upper()
    ticker_hits = [t for t in sorted(tickers) if re.search(rf"\b{re.escape(t)}\b", text)]
    fake_hits = [a for a in sorted(fake_tickers) if a in text]
    return "|".join(ticker_hits), "|".join(fake_hits)


def detect_dates(df: pd.DataFrame) -> tuple[str, str]:
    mins: list[pd.Timestamp] = []
    maxs: list[pd.Timestamp] = []
    for col in df.columns:
        name = str(col).lower()
        if "date" not in name and "time" not in name and "period" not in name:
            continue
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                values = pd.to_datetime(df[col], errors="coerce", utc=True, format="mixed")
            except TypeError:
                values = pd.to_datetime(df[col], errors="coerce", utc=True)
        values = values[values.notna()]
        if not values.empty:
            mins.append(values.min())
            maxs.append(values.max())
    if not mins:
        return "", ""
    return min(mins).date().isoformat(), max(maxs).date().isoformat()


def is_ohlcv_like(columns: list[Any]) -> bool:
    names = {str(c).strip().lower().replace(" ", "_") for c in columns}
    return len(names.intersection(OHLCV_HINTS)) >= 5 or {"open", "high", "low", "close"}.issubset(names)


def recommended_use(tickers_found: str, fake_tickers_found: str, ohlcv_like: bool, error: str) -> str:
    if error:
        return "inspect_read_error"
    if fake_tickers_found:
        return "possible_existing_anonymized_reference"
    if tickers_found and ohlcv_like:
        return "possible_reuse_or_compare"
    if ohlcv_like:
        return "possible_market_data_inspect"
    if tickers_found:
        return "ticker_related_inspect"
    return "low_priority"


def likely_filename(path: Path, tickers: set[str], fake_tickers: set[str]) -> bool:
    text = str(path).lower()
    if any(hint in text for hint in NAME_HINTS):
        return True
    upper = str(path).upper()
    return any(re.search(rf"\b{re.escape(t)}\b", upper) for t in tickers) or any(a in upper for a in fake_tickers)


def scan_roots(roots: list[Path], tickers: set[str], fake_tickers: set[str], quick: bool, max_files: int) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    high_priority = {expand(p) for p in DEFAULT_ROOTS[:3]}
    sampled = 0
    for root in roots:
        if not root.exists():
            continue
        logging.info("Scanning %s", root)
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            for filename in filenames:
                path = Path(dirpath) / filename
                if path.suffix.lower() not in EXTENSIONS:
                    continue
                if quick and root not in high_priority and not likely_filename(path, tickers, fake_tickers):
                    continue
                if sampled >= max_files:
                    logging.info("Reached max sampled files: %d", max_files)
                    return pd.DataFrame(rows)
                try:
                    stat = path.stat()
                except OSError:
                    continue
                df, rows_count, error = sample_file(path, quick)
                sampled += 1
                tickers_found, fake_tickers_found = detect_hits(df, tickers, fake_tickers)
                date_min, date_max = detect_dates(df)
                columns = "|".join(map(str, list(df.columns)[:80])) if not df.empty else ""
                ohlcv_like = is_ohlcv_like(list(df.columns)) if not df.empty else False
                rows.append(
                    {
                        "file_path": str(path),
                        "file_size_mb": round(stat.st_size / 1_000_000, 3),
                        "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                        "tickers_found": tickers_found,
                        "fake_tickers_found": fake_tickers_found,
                        "date_range_min": date_min,
                        "date_range_max": date_max,
                        "rows": rows_count if rows_count is not None else "",
                        "columns": columns,
                        "ohlcv_like": bool(ohlcv_like),
                        "recommended_use": recommended_use(tickers_found, fake_tickers_found, ohlcv_like, error),
                    }
                )
    if not rows:
        return pd.DataFrame(columns=[
            "file_path",
            "file_size_mb",
            "modified_at",
            "tickers_found",
            "fake_tickers_found",
            "date_range_min",
            "date_range_max",
            "rows",
            "columns",
            "ohlcv_like",
            "recommended_use",
        ])
    df = pd.DataFrame(rows)
    df["_rank"] = (
        df["tickers_found"].astype(bool).astype(int) * 4
        + df["fake_tickers_found"].astype(bool).astype(int) * 5
        + df["ohlcv_like"].astype(int) * 3
        - (df["recommended_use"] == "low_priority").astype(int)
    )
    df = df.sort_values(["_rank", "modified_at"], ascending=[False, False]).drop(columns=["_rank"])
    return df


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Audit likely local Fenrix data files.")
    parser.add_argument("--tickers-csv", default="tickers_scott.csv")
    parser.add_argument("--out", default="out_stage1_scott/manifest/local_data_audit.csv")
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--roots", nargs="*", default=None)
    parser.add_argument("--max-files", type=int, default=2500)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    base = Path(__file__).resolve().parent
    tickers_csv = Path(args.tickers_csv)
    if not tickers_csv.is_absolute():
        tickers_csv = base / tickers_csv
    out = Path(args.out)
    if not out.is_absolute():
        out = base / out
    roots = [expand(p) for p in (args.roots or DEFAULT_ROOTS)]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    tickers, fake_tickers = read_ticker_sets(tickers_csv)
    report = scan_roots(roots, tickers, fake_tickers, args.quick, args.max_files)
    out.parent.mkdir(parents=True, exist_ok=True)
    report.to_csv(out, index=False)
    print(f"Wrote {out} with {len(report)} rows")
    if not report.empty:
        print(report.head(20).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
