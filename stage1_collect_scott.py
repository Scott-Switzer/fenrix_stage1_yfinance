#!/usr/bin/env python3
"""Collect raw Stage 1 yfinance structured data for a Fenrix ticker list."""

from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd
import pyarrow  # noqa: F401 - required by pandas parquet writer
import yfinance as yf


TABLE_NAMES = [
    "metadata_info",
    "metadata_fast_info",
    "metadata_history",
    "actions",
    "dividends",
    "splits",
    "capital_gains",
    "shares",
    "shares_full",
    "income_statement_annual",
    "income_statement_quarterly",
    "income_statement_ttm",
    "balance_sheet_annual",
    "balance_sheet_quarterly",
    "cash_flow_annual",
    "cash_flow_quarterly",
    "cash_flow_ttm",
    "earnings_dates",
    "earnings_estimate",
    "revenue_estimate",
    "earnings_history",
    "eps_trend",
    "eps_revisions",
    "growth_estimates",
    "recommendations",
    "recommendations_summary",
    "upgrades_downgrades",
    "analyst_price_targets",
    "valuation_measures",
    "major_holders",
    "institutional_holders",
    "mutualfund_holders",
    "insider_transactions",
    "insider_purchases",
    "insider_roster",
    "sustainability",
    "calendar",
    "sec_filings",
]

TICKER_COLUMNS = ["ticker", "company", "fake_ticker", "fake_company", "sector_hint", "owner"]
LEGACY_TICKER_ALIASES = {"anon_id": "fake_ticker", "anon_label": "fake_company"}
PRICE_COLUMNS = ["open", "high", "low", "close", "adj_close"]
OHLCV_COLUMNS = [
    "date",
    "ticker",
    "company",
    "fake_ticker",
    "fake_company",
    "sector_hint",
    "owner",
    "open",
    "high",
    "low",
    "close",
    "adj_close",
    "volume",
    "dividends",
    "stock_splits",
    "source",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def clean_col(value: Any) -> str:
    if isinstance(value, pd.Timestamp):
        value = value.date().isoformat()
    text = str(value).strip()
    text = text.replace("%", "pct")
    text = re.sub(r"[^0-9A-Za-z]+", "_", text)
    return re.sub(r"_+", "_", text).strip("_").lower() or "value"


def unique_columns(columns: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out: list[str] = []
    for col in columns:
        base = col or "value"
        seen[base] = seen.get(base, 0) + 1
        out.append(base if seen[base] == 1 else f"{base}_{seen[base]}")
    return out


def flatten_columns(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    if isinstance(out.columns, pd.MultiIndex):
        cols = []
        for col in out.columns:
            parts = [clean_col(x) for x in col if str(x) and str(x) != "nan"]
            cols.append("_".join(parts) or "value")
    else:
        cols = [clean_col(c) for c in out.columns]
    out.columns = unique_columns(cols)
    return out


def json_default(value: Any) -> str:
    if isinstance(value, (datetime, date, pd.Timestamp)):
        return value.isoformat()
    if isinstance(value, np.generic):
        return value.item()
    return str(value)


def normalize_cell(value: Any) -> Any:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (dict, list, tuple, set)):
        return json.dumps(value, default=json_default, sort_keys=True)
    return value


def sanitize_for_save(df: pd.DataFrame) -> pd.DataFrame:
    out = flatten_columns(df)
    for col in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[col]):
            out[col] = pd.to_datetime(out[col], errors="coerce").dt.strftime("%Y-%m-%dT%H:%M:%S")
        elif out[col].dtype == "object":
            out[col] = out[col].map(normalize_cell)
    return out


def write_csv_parquet(df: pd.DataFrame, csv_path: Path, parquet_path: Path | None = None) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    clean = sanitize_for_save(df)
    clean.to_csv(csv_path, index=False)
    if parquet_path is not None:
        parquet_path.parent.mkdir(parents=True, exist_ok=True)
        clean.to_parquet(parquet_path, index=False)


def has_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def configure_logging(manifest_dir: Path) -> Path:
    manifest_dir.mkdir(parents=True, exist_ok=True)
    log_path = manifest_dir / "run.log"
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(fmt)
    file_handler = logging.FileHandler(log_path)
    file_handler.setFormatter(fmt)
    root.addHandler(stream)
    root.addHandler(file_handler)
    return log_path


def read_tickers(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str).fillna("")
    for old_col, new_col in LEGACY_TICKER_ALIASES.items():
        if new_col not in df.columns and old_col in df.columns:
            df[new_col] = df[old_col]
    missing = [c for c in TICKER_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"tickers CSV is missing required columns: {missing}")
    df = df[TICKER_COLUMNS].copy()
    df["ticker"] = df["ticker"].str.strip().str.upper()
    df["fake_ticker"] = df["fake_ticker"].str.strip().str.upper()
    df = df[df["ticker"] != ""].drop_duplicates("ticker", keep="first").reset_index(drop=True)
    if df.empty:
        raise ValueError("tickers CSV contains no tickers")
    if (df["fake_ticker"] == "").any() or (df["fake_company"].str.strip() == "").any():
        raise ValueError("tickers CSV must include non-empty fake_ticker and fake_company values")
    duplicate_fake_tickers = sorted(df.loc[df["fake_ticker"].duplicated(), "fake_ticker"].unique())
    duplicate_fake_companies = sorted(df.loc[df["fake_company"].duplicated(), "fake_company"].unique())
    if duplicate_fake_tickers:
        raise ValueError(f"fake_ticker values must be unique: {duplicate_fake_tickers}")
    if duplicate_fake_companies:
        raise ValueError(f"fake_company values must be unique: {duplicate_fake_companies}")
    return df


def date_window(years: int) -> tuple[str, str]:
    end = datetime.now(timezone.utc).date() + timedelta(days=1)
    start = end - timedelta(days=int(years * 365.25) + 2)
    return start.isoformat(), end.isoformat()


def maybe_dict(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, dict):
        return value
    for attr in ("to_dict", "items"):
        try:
            candidate = getattr(value, attr)
        except Exception:
            continue
        try:
            if attr == "items":
                return dict(value)
            return candidate()
        except Exception:
            continue
    try:
        return dict(value)
    except Exception:
        return value


def object_to_frame(obj: Any) -> pd.DataFrame:
    obj = maybe_dict(obj)
    if obj is None:
        return pd.DataFrame()
    if isinstance(obj, pd.DataFrame):
        df = obj.copy()
        if not isinstance(df.index, pd.RangeIndex) or df.index.name is not None:
            df = df.reset_index()
    elif isinstance(obj, pd.Series):
        df = obj.rename("value").reset_index()
    elif isinstance(obj, dict):
        df = pd.json_normalize(obj)
    elif isinstance(obj, (list, tuple)):
        df = pd.json_normalize(list(obj))
    else:
        df = pd.DataFrame([{"value": obj}])
    if df.empty:
        return pd.DataFrame()
    return sanitize_for_save(df)


def first_attr(ticker_obj: Any, names: list[str]) -> Any:
    last_error: Exception | None = None
    for name in names:
        try:
            return getattr(ticker_obj, name)
        except Exception as exc:
            last_error = exc
    if last_error is not None:
        raise last_error
    raise AttributeError(f"none of these attributes exist: {names}")


def call_method(ticker_obj: Any, name: str, *args: Any, **kwargs: Any) -> Any:
    method = getattr(ticker_obj, name)
    return method(*args, **kwargs)


def get_earnings_dates(ticker_obj: Any) -> Any:
    try:
        return call_method(ticker_obj, "get_earnings_dates", limit=100)
    except TypeError:
        return call_method(ticker_obj, "get_earnings_dates")
    except AttributeError:
        return first_attr(ticker_obj, ["earnings_dates"])


def get_shares_full(ticker_obj: Any, start: str, end: str) -> Any:
    try:
        return call_method(ticker_obj, "get_shares_full", start=start, end=end)
    except TypeError:
        return call_method(ticker_obj, "get_shares_full")


def get_sec_filings(ticker_obj: Any) -> Any:
    try:
        return call_method(ticker_obj, "get_sec_filings")
    except AttributeError:
        return first_attr(ticker_obj, ["sec_filings"])


def table_getters(start: str, end: str) -> list[tuple[str, Callable[[Any], Any]]]:
    return [
        ("metadata_info", lambda t: call_method(t, "get_info") if hasattr(t, "get_info") else first_attr(t, ["info"])),
        ("metadata_fast_info", lambda t: first_attr(t, ["fast_info"])),
        ("metadata_history", lambda t: first_attr(t, ["history_metadata"])),
        ("actions", lambda t: first_attr(t, ["actions"])),
        ("dividends", lambda t: first_attr(t, ["dividends"])),
        ("splits", lambda t: first_attr(t, ["splits"])),
        ("capital_gains", lambda t: first_attr(t, ["capital_gains"])),
        ("shares", lambda t: first_attr(t, ["shares"])),
        ("shares_full", lambda t: get_shares_full(t, start, end)),
        ("income_statement_annual", lambda t: first_attr(t, ["income_stmt", "financials"])),
        ("income_statement_quarterly", lambda t: first_attr(t, ["quarterly_income_stmt", "quarterly_financials"])),
        ("income_statement_ttm", lambda t: first_attr(t, ["ttm_income_stmt"])),
        ("balance_sheet_annual", lambda t: first_attr(t, ["balance_sheet"])),
        ("balance_sheet_quarterly", lambda t: first_attr(t, ["quarterly_balance_sheet"])),
        ("cash_flow_annual", lambda t: first_attr(t, ["cashflow", "cash_flow"])),
        ("cash_flow_quarterly", lambda t: first_attr(t, ["quarterly_cashflow", "quarterly_cash_flow"])),
        ("cash_flow_ttm", lambda t: first_attr(t, ["ttm_cashflow", "ttm_cash_flow"])),
        ("earnings_dates", get_earnings_dates),
        ("earnings_estimate", lambda t: first_attr(t, ["earnings_estimate"])),
        ("revenue_estimate", lambda t: first_attr(t, ["revenue_estimate"])),
        ("earnings_history", lambda t: first_attr(t, ["earnings_history"])),
        ("eps_trend", lambda t: first_attr(t, ["eps_trend"])),
        ("eps_revisions", lambda t: first_attr(t, ["eps_revisions"])),
        ("growth_estimates", lambda t: first_attr(t, ["growth_estimates"])),
        ("recommendations", lambda t: first_attr(t, ["recommendations"])),
        ("recommendations_summary", lambda t: first_attr(t, ["recommendations_summary"])),
        ("upgrades_downgrades", lambda t: first_attr(t, ["upgrades_downgrades"])),
        ("analyst_price_targets", lambda t: first_attr(t, ["analyst_price_targets"])),
        ("valuation_measures", lambda t: call_method(t, "get_valuation_measures") if hasattr(t, "get_valuation_measures") else first_attr(t, ["valuation_measures"])),
        ("major_holders", lambda t: first_attr(t, ["major_holders"])),
        ("institutional_holders", lambda t: first_attr(t, ["institutional_holders"])),
        ("mutualfund_holders", lambda t: first_attr(t, ["mutualfund_holders"])),
        ("insider_transactions", lambda t: first_attr(t, ["insider_transactions"])),
        ("insider_purchases", lambda t: first_attr(t, ["insider_purchases"])),
        ("insider_roster", lambda t: first_attr(t, ["insider_roster_holders", "insider_roster"])),
        ("sustainability", lambda t: first_attr(t, ["sustainability"])),
        ("calendar", lambda t: first_attr(t, ["calendar"])),
        ("sec_filings", get_sec_filings),
    ]


def flatten_download(df: pd.DataFrame, tickers: list[str]) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    frames: list[pd.DataFrame] = []
    ticker_set = set(tickers)
    if isinstance(df.columns, pd.MultiIndex):
        level0 = set(map(str, df.columns.get_level_values(0)))
        if ticker_set.intersection(level0):
            for ticker in tickers:
                if ticker in level0:
                    part = df[ticker].copy()
                    part["ticker"] = ticker
                    frames.append(part.reset_index())
        else:
            for ticker in tickers:
                try:
                    part = df.xs(ticker, axis=1, level=-1).copy()
                except Exception:
                    continue
                part["ticker"] = ticker
                frames.append(part.reset_index())
    else:
        part = df.copy()
        part["ticker"] = tickers[0] if len(tickers) == 1 else ""
        frames.append(part.reset_index())
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    return flatten_columns(out)


def collect_ohlcv(ticker_df: pd.DataFrame, start: str, end: str, threads: int) -> pd.DataFrame:
    tickers = ticker_df["ticker"].tolist()
    logging.info("Downloading daily OHLCV/actions for %d tickers", len(tickers))
    repair_mode = "repair_true"

    def download_with_repair(repair: bool) -> pd.DataFrame:
        raw = yf.download(
            tickers=tickers,
            start=start,
            end=end,
            interval="1d",
            group_by="ticker",
            auto_adjust=False,
            actions=True,
            repair=repair,
            threads=threads,
            progress=False,
        )
        return raw

    try:
        raw = download_with_repair(True)
    except Exception:
        logging.exception("yf.download failed")
        raw = pd.DataFrame()

    if (raw is None or raw.empty) and not has_module("scipy"):
        logging.warning("yf.download repair=True returned empty and scipy is missing; retrying once with repair=False")
        try:
            raw = download_with_repair(False)
            repair_mode = "repair_false_scipy_missing"
        except Exception:
            logging.exception("yf.download fallback with repair=False failed")
            raw = pd.DataFrame()

    out = flatten_download(raw, tickers)
    if out.empty:
        out.attrs["ohlcv_repair_mode"] = repair_mode
        return out

    rename = {
        "date": "date",
        "datetime": "date",
        "open": "open",
        "high": "high",
        "low": "low",
        "close": "close",
        "adj_close": "adj_close",
        "volume": "volume",
        "dividends": "dividends",
        "stock_splits": "stock_splits",
        "capital_gains": "capital_gains",
        "ticker": "ticker",
    }
    out = out.rename(columns={c: rename.get(c, c) for c in out.columns})
    if "date" not in out.columns:
        first_col = out.columns[0]
        out = out.rename(columns={first_col: "date"})
    out["date"] = pd.to_datetime(out["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    out["ticker"] = out["ticker"].astype(str).str.upper()
    for col in ["dividends", "stock_splits"]:
        if col not in out.columns:
            out[col] = 0.0
    for col in PRICE_COLUMNS + ["volume", "dividends", "stock_splits", "capital_gains"]:
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")

    map_cols = ticker_df[TICKER_COLUMNS]
    out = out.merge(map_cols, on="ticker", how="left")
    out["source"] = "yfinance"
    ordered = OHLCV_COLUMNS.copy()
    if "capital_gains" in out.columns:
        ordered.insert(-1, "capital_gains")
    out = out[[c for c in ordered if c in out.columns]]
    out = out.sort_values(["ticker", "date"]).reset_index(drop=True)
    out.attrs["ohlcv_repair_mode"] = repair_mode
    return out


def ohlcv_coverage(df: pd.DataFrame, ticker_df: pd.DataFrame, csv_path: Path, parquet_path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    coverage: list[dict[str, Any]] = []
    qa_checks: list[dict[str, Any]] = []
    for _, row in ticker_df.iterrows():
        ticker = row["ticker"]
        sub = df[df["ticker"] == ticker].copy() if not df.empty and "ticker" in df.columns else pd.DataFrame()
        issues: list[str] = []
        if sub.empty:
            issues.append("no OHLCV rows")
        else:
            dates = pd.to_datetime(sub["date"], errors="coerce")
            span_days = int((dates.max() - dates.min()).days) if dates.notna().any() else 0
            if span_days < 7 * 365:
                issues.append(f"date span below 7 years: {span_days} days")
            for col in ["open", "high", "low", "close"]:
                if col in sub.columns and (sub[col].dropna() < 0).any():
                    issues.append(f"negative {col}")
            if "volume" in sub.columns and (sub["volume"].dropna() < 0).any():
                issues.append("negative volume")
            if {"high", "low"}.issubset(sub.columns) and (sub["high"] < sub["low"]).any():
                issues.append("high below low")
            if {"high", "open", "close"}.issubset(sub.columns):
                if ((sub["high"] < sub["open"]) | (sub["high"] < sub["close"])).any():
                    issues.append("high below open or close")
            if {"low", "open", "close"}.issubset(sub.columns):
                if ((sub["low"] > sub["open"]) | (sub["low"] > sub["close"])).any():
                    issues.append("low above open or close")
            for required in ["source", "company", "fake_ticker", "fake_company", "sector_hint", "owner"]:
                if required not in sub.columns or sub[required].isna().any() or (sub[required].astype(str) == "").any():
                    issues.append(f"missing {required}")
        status = "ok" if not issues else ("failed" if sub.empty else "qa_warning")
        coverage.append(
            {
                "ticker": ticker,
                "fake_ticker": row["fake_ticker"],
                "table_name": "ohlcv_actions_daily",
                "status": status,
                "rows": int(len(sub)),
                "columns": int(len(sub.columns)) if not sub.empty else int(len(df.columns)) if not df.empty else 0,
                "error_message": "; ".join(issues),
                "path_csv": str(csv_path),
                "path_parquet": str(parquet_path),
            }
        )
        qa_checks.append(
            {
                "ticker": ticker,
                "table_name": "ohlcv_actions_daily",
                "status": status,
                "issues": issues,
                "rows": int(len(sub)),
            }
        )
    return coverage, qa_checks


def add_identity(df: pd.DataFrame, row: pd.Series, fetched_at: str) -> pd.DataFrame:
    out = df.copy()
    out.insert(0, "ticker", row["ticker"])
    out.insert(1, "company", row["company"])
    out.insert(2, "fake_ticker", row["fake_ticker"])
    out.insert(3, "fake_company", row["fake_company"])
    out.insert(4, "sector_hint", row["sector_hint"])
    out.insert(5, "owner", row["owner"])
    out.insert(6, "source", "yfinance")
    out.insert(7, "fetched_at", fetched_at)
    return out


def collect_one_ticker(
    row: pd.Series,
    raw_dir: Path,
    getters: list[tuple[str, Callable[[Any], Any]]],
) -> tuple[dict[str, pd.DataFrame], list[dict[str, Any]]]:
    ticker = row["ticker"]
    ticker_dir = raw_dir / "by_ticker" / ticker
    ticker_dir.mkdir(parents=True, exist_ok=True)
    ticker_obj = yf.Ticker(ticker)
    fetched_at = now_iso()
    frames: dict[str, pd.DataFrame] = {}
    coverage: list[dict[str, Any]] = []
    for table_name, getter in getters:
        csv_path = ticker_dir / f"{table_name}.csv"
        try:
            obj = getter(ticker_obj)
            df = object_to_frame(obj)
            if df.empty:
                coverage.append(
                    {
                        "ticker": ticker,
                        "fake_ticker": row["fake_ticker"],
                        "table_name": table_name,
                        "status": "empty",
                        "rows": 0,
                        "columns": 0,
                        "error_message": "",
                        "path_csv": "",
                        "path_parquet": "",
                    }
                )
                continue
            df = add_identity(df, row, fetched_at)
            write_csv_parquet(df, csv_path)
            frames[table_name] = df
            coverage.append(
                {
                    "ticker": ticker,
                    "fake_ticker": row["fake_ticker"],
                    "table_name": table_name,
                    "status": "ok",
                    "rows": int(len(df)),
                    "columns": int(len(df.columns)),
                    "error_message": "",
                    "path_csv": str(csv_path),
                    "path_parquet": "",
                }
            )
        except Exception as exc:
            logging.exception("Failed %s %s", ticker, table_name)
            coverage.append(
                {
                    "ticker": ticker,
                    "fake_ticker": row["fake_ticker"],
                    "table_name": table_name,
                    "status": "failed",
                    "rows": 0,
                    "columns": 0,
                    "error_message": str(exc)[:500],
                    "path_csv": "",
                    "path_parquet": "",
                }
            )
    return frames, coverage


def write_combined_tables(combined: dict[str, list[pd.DataFrame]], combined_dir: Path) -> dict[str, dict[str, Any]]:
    combined_dir.mkdir(parents=True, exist_ok=True)
    outputs: dict[str, dict[str, Any]] = {}
    for table_name, frames in sorted(combined.items()):
        if not frames:
            continue
        df = pd.concat(frames, ignore_index=True, sort=False)
        csv_path = combined_dir / f"{table_name}.csv"
        parquet_path = combined_dir / f"{table_name}.parquet"
        write_csv_parquet(df, csv_path, parquet_path)
        outputs[table_name] = {
            "rows": int(len(df)),
            "columns": int(len(df.columns)),
            "csv": str(csv_path),
            "parquet": str(parquet_path),
        }
    return outputs


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Collect raw Stage 1 yfinance data for a Fenrix ticker CSV.")
    parser.add_argument("--tickers-csv", default="tickers_scott.csv")
    parser.add_argument("--out", default="out_stage1_scott")
    parser.add_argument("--years", type=int, default=8)
    parser.add_argument("--threads", type=int, default=8)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    base = Path(__file__).resolve().parent
    tickers_csv = Path(args.tickers_csv)
    if not tickers_csv.is_absolute():
        tickers_csv = base / tickers_csv
    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = base / out_dir
    raw_dir = out_dir / "raw"
    manifest_dir = out_dir / "manifest"
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / "by_ticker").mkdir(parents=True, exist_ok=True)
    (raw_dir / "combined").mkdir(parents=True, exist_ok=True)
    log_path = configure_logging(manifest_dir)

    run_timestamp = now_iso()
    start, end = date_window(args.years)
    ticker_df = read_tickers(tickers_csv)
    logging.info("Stage 1 collection started: %s to %s", start, end)

    coverage_rows: list[dict[str, Any]] = []
    qa_checks: list[dict[str, Any]] = []
    combined: dict[str, list[pd.DataFrame]] = {name: [] for name in TABLE_NAMES}

    ohlcv_csv = raw_dir / "ohlcv_actions_daily.csv"
    ohlcv_parquet = raw_dir / "ohlcv_actions_daily.parquet"
    ohlcv = collect_ohlcv(ticker_df, start, end, args.threads)
    ohlcv_repair_mode = ohlcv.attrs.get("ohlcv_repair_mode", "unknown")
    if not ohlcv.empty:
        write_csv_parquet(ohlcv, ohlcv_csv, ohlcv_parquet)
        logging.info("Wrote OHLCV rows: %d", len(ohlcv))
    else:
        logging.warning("OHLCV download returned no rows")
    ohlcv_cov, qa_checks = ohlcv_coverage(ohlcv, ticker_df, ohlcv_csv, ohlcv_parquet)
    coverage_rows.extend(ohlcv_cov)

    getters = table_getters(start, end)
    max_workers = max(1, min(int(args.threads), len(ticker_df)))
    logging.info("Collecting structured tables with %d workers", max_workers)
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(collect_one_ticker, row, raw_dir, getters): row
            for _, row in ticker_df.iterrows()
        }
        for future in as_completed(futures):
            row = futures[future]
            ticker = row["ticker"]
            try:
                frames, rows = future.result()
            except Exception as exc:
                logging.exception("Ticker worker failed for %s", ticker)
                rows = [
                    {
                        "ticker": ticker,
                        "fake_ticker": row["fake_ticker"],
                        "table_name": name,
                        "status": "failed",
                        "rows": 0,
                        "columns": 0,
                        "error_message": str(exc)[:500],
                        "path_csv": "",
                        "path_parquet": "",
                    }
                    for name in TABLE_NAMES
                ]
                frames = {}
            for table_name, df in frames.items():
                combined[table_name].append(df)
            coverage_rows.extend(rows)
            logging.info("Finished structured tables for %s", ticker)

    combined_outputs = write_combined_tables(combined, raw_dir / "combined")
    coverage = pd.DataFrame(coverage_rows)
    coverage_path = manifest_dir / "coverage_report.csv"
    coverage.to_csv(coverage_path, index=False)

    failed = coverage[coverage["status"] == "failed"] if not coverage.empty else pd.DataFrame()
    succeeded = coverage[coverage["status"] == "ok"] if not coverage.empty else pd.DataFrame()
    manifest = {
        "run_timestamp": run_timestamp,
        "python_version": sys.version.replace("\n", " "),
        "yfinance_version": getattr(yf, "__version__", "unknown"),
        "pandas_version": pd.__version__,
        "tickers": ticker_df.to_dict(orient="records"),
        "years_requested": args.years,
        "start_date": start,
        "end_date": end,
        "tables_attempted": ["ohlcv_actions_daily"] + TABLE_NAMES,
        "tables_succeeded": int(len(succeeded)),
        "tables_failed": int(len(failed)),
        "ohlcv_repair_mode": ohlcv_repair_mode,
        "combined_outputs": combined_outputs,
        "qa_checks": qa_checks,
        "cli_args": vars(args),
        "log_path": str(log_path),
        "coverage_report": str(coverage_path),
    }
    manifest_path = manifest_dir / "stage1_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, default=json_default), encoding="utf-8")
    logging.info("Wrote manifest: %s", manifest_path)
    logging.info("Stage 1 collection complete: %d ok, %d failed", len(succeeded), len(failed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
