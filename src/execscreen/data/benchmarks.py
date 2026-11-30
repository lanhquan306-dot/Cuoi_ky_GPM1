"""Chuẩn so sánh thị trường (VN-Index, VN30): đọc từ bảng `benchmarks`, CSV dự phòng hoặc DChart.

CSV dự phòng: `config/benchmarks.csv` với các cột `symbol,trade_date,close`
(chấp nhận cả `date`). Dữ liệu trong SQLite được ưu tiên nếu trùng ngày.

`fetch_dchart_closes` tải close ngày từ API công khai VNDirect DChart.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

from ..config import ROOT
from ..timeutil import TZ

DEFAULT_CSV = ROOT / "config" / "benchmarks.csv"
COLUMNS = ["symbol", "trade_date", "close"]
DCHART_URL = "https://dchart-api.vndirect.com.vn/dchart/history"
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")


def normalize_benchmarks(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or len(df) == 0:
        return pd.DataFrame(columns=COLUMNS)
    d = df.copy()
    if "trade_date" not in d and "date" in d:
        d = d.rename(columns={"date": "trade_date"})
    missing = [c for c in COLUMNS if c not in d]
    if missing:
        return pd.DataFrame(columns=COLUMNS)
    d = d[COLUMNS].copy()
    d["symbol"] = d["symbol"].astype(str).str.upper().str.strip()
    d["trade_date"] = d["trade_date"].astype(str).str[:10]
    d["close"] = pd.to_numeric(d["close"], errors="coerce")
    d = d.dropna(subset=["symbol", "close"])
    return d.drop_duplicates(["symbol", "trade_date"], keep="first").sort_values(["trade_date", "symbol"])


def load_benchmark_csv(path: str | Path | None = None) -> pd.DataFrame:
    p = Path(path) if path else DEFAULT_CSV
    if not p.exists():
        return pd.DataFrame(columns=COLUMNS)
    return normalize_benchmarks(pd.read_csv(p))


def parse_dchart(payload: dict, symbol: str) -> pd.DataFrame:
    """Chuyển phản hồi DChart `{t, c}` thành dòng symbol/trade_date/close (ngày theo giờ VN)."""
    ts = payload.get("t") or []
    closes = payload.get("c") or []
    rows = []
    for t, c in zip(ts, closes):
        if c is None:
            continue
        day = datetime.fromtimestamp(int(t), timezone.utc).astimezone(TZ).strftime("%Y-%m-%d")
        rows.append({"symbol": symbol, "trade_date": day, "close": c})
    return normalize_benchmarks(pd.DataFrame(rows))


def fetch_dchart_closes(symbols: list[str], days: int = 10, *, timeout: float = 20.0) -> pd.DataFrame:
    """Tải close ngày của các chỉ số trong `days` ngày lịch gần nhất từ VNDirect DChart.

    DChart trả 406 nếu gửi `Accept: application/json`, nên chỉ gửi User-Agent trình duyệt.
    """
    if days <= 0:
        raise ValueError("days phải > 0")
    now = datetime.now(timezone.utc)
    to_ts = int((now + timedelta(days=1)).timestamp())
    from_ts = int((now - timedelta(days=days)).timestamp())
    frames = []
    for sym in symbols:
        r = requests.get(
            DCHART_URL,
            params={"symbol": sym, "resolution": "D", "from": from_ts, "to": to_ts},
            headers={"User-Agent": BROWSER_UA},
            timeout=timeout,
        )
        if r.status_code != 200:
            raise RuntimeError(f"DChart HTTP {r.status_code} cho {sym}: {r.text[:160]}")
        part = parse_dchart(r.json(), sym)
        if part.empty:
            raise RuntimeError(f"DChart không trả close cho {sym} trong {days} ngày gần nhất.")
        frames.append(part)
    return normalize_benchmarks(pd.concat(frames, ignore_index=True))


def load_benchmarks(store=None, symbols: list[str] | None = None,
                    csv_path: str | Path | None = None) -> pd.DataFrame:
    """Gộp bảng `benchmarks` (nếu có) với CSV; hàng trong DB thắng khi trùng."""
    frames = []
    if store is not None:
        try:
            frames.append(normalize_benchmarks(store.read_benchmarks()))
        except Exception:  # DB cũ chưa có bảng: quay về CSV
            pass
    frames.append(load_benchmark_csv(csv_path))
    valid = [f for f in frames if len(f)]
    df = pd.concat(valid, ignore_index=True) if valid else pd.DataFrame(columns=COLUMNS)
    df = normalize_benchmarks(df)
    if symbols:
        df = df[df["symbol"].isin([str(s).upper() for s in symbols])]
    return df.reset_index(drop=True)


def _close_on_or_before(series: pd.Series, date: str) -> float | None:
    s = series[series.index <= date]
    return float(s.iloc[-1]) if len(s) else None


def benchmark_returns(benchmarks: pd.DataFrame, entry_date: str, exit_date: str,
                      symbols: list[str] | None = None) -> dict[str, float]:
    """Lợi suất close(exit)/close(entry) của từng chuẩn; thiếu ngày thì lấy close gần nhất trước đó.

    Đây là xấp xỉ close-to-close cho cùng giai đoạn nắm giữ, không phải giá khớp trong ngày.
    """
    if benchmarks is None or len(benchmarks) == 0:
        return {}
    entry_date, exit_date = str(entry_date)[:10], str(exit_date)[:10]
    out: dict[str, float] = {}
    for sym, g in benchmarks.groupby("symbol"):
        if symbols and sym not in {str(s).upper() for s in symbols}:
            continue
        s = g.set_index("trade_date")["close"].sort_index()
        c0 = _close_on_or_before(s, entry_date)
        c1 = _close_on_or_before(s, exit_date)
        if c0 and c1 and c0 > 0:
            out[str(sym)] = float(c1 / c0 - 1.0)
    return out
