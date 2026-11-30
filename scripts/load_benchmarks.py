"""Nạp close VN-Index / VN30 vào bảng benchmarks của SQLite.

    python scripts/load_benchmarks.py --fetch --days 10
    python scripts/load_benchmarks.py --csv config/benchmarks.csv
    python scripts/load_benchmarks.py --set VNINDEX 2026-11-20 1688.79 --set VN30 2026-11-20 1786.84

`--fetch` tải close ngày từ VNDirect DChart (User-Agent trình duyệt) cho các mã trong
`config/screener.yaml` → `forward_test.benchmarks`. CSV cần cột symbol,trade_date,close
(chấp nhận `date` thay `trade_date`). Hàng trong DB thắng CSV khi trùng; chạy lại an toàn (upsert).
"""
import _bootstrap  # noqa: F401
import argparse
from pathlib import Path

import pandas as pd

from execscreen.config import load_config
from execscreen.data.benchmarks import (
    DEFAULT_CSV,
    fetch_dchart_closes,
    load_benchmark_csv,
    normalize_benchmarks,
)
from execscreen.data.storage import Store


def _from_sets(items: list[list[str]]) -> pd.DataFrame:
    rows = [{"symbol": s, "trade_date": d, "close": c} for s, d, c in items]
    return normalize_benchmarks(pd.DataFrame(rows))


def main():
    ap = argparse.ArgumentParser()
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--fetch", action="store_true",
                     help="tải close ngày từ VNDirect DChart cho forward_test.benchmarks")
    src.add_argument("--csv", default=None,
                     help="CSV symbol,trade_date,close (mặc định config/benchmarks.csv)")
    src.add_argument("--set", nargs=3, action="append",
                     metavar=("SYMBOL", "DATE", "CLOSE"), help="thêm/cập nhật một dòng")
    ap.add_argument("--days", type=int, default=None,
                    help="số ngày lịch gần nhất cần tải khi --fetch (mặc định 10)")
    ap.add_argument("--db", default="data/execscreen.db")
    a = ap.parse_args()

    if a.fetch:
        days = 10 if a.days is None else a.days
        if days <= 0:
            ap.error("--days phải > 0")
        symbols = (load_config().get("forward_test") or {}).get("benchmarks") or ["VNINDEX", "VN30"]
        df = fetch_dchart_closes(symbols, days)
        df["source"] = "vndirect"
        print(f"DChart: {len(df)} dòng cho {', '.join(sorted(df['symbol'].unique()))} "
              f"({df['trade_date'].min()} → {df['trade_date'].max()}).")
    elif a.set:
        if a.days is not None:
            ap.error("--days chỉ dùng cùng --fetch")
        df = _from_sets(a.set)
    else:
        if a.days is not None:
            ap.error("--days chỉ dùng cùng --fetch")
        path = Path(a.csv) if a.csv else DEFAULT_CSV
        if not path.exists():
            raise SystemExit(f"Không thấy {path}. Tạo CSV symbol,trade_date,close hoặc dùng --fetch/--set.")
        df = load_benchmark_csv(path)
    if df.empty:
        raise SystemExit("Không có dòng hợp lệ: cần symbol, trade_date (hoặc date), close.")

    store = Store(a.db)
    try:
        n = store.upsert_benchmarks(df.to_dict("records"))
        back = store.read_benchmarks()
    finally:
        store.close()

    print(f"Đã nạp/cập nhật {n} dòng từ {df['trade_date'].min()} đến {df['trade_date'].max()}. "
          f"Bảng benchmarks hiện có {len(back)} dòng:")
    if len(back):
        print(back[["symbol", "trade_date", "close", "source"]].to_string(index=False))


if __name__ == "__main__":
    main()
