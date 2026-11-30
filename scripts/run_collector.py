"""Chạy bộ thu thập.

  Mô phỏng (phát lại nhanh):  python scripts/run_collector.py --source mock --db data/mock_run.db
  NEO thật:                   python scripts/run_collector.py --source neo  --db data/execscreen.db

Chế độ neo cần: NEO_ACCESS_TOKEN, NEO_WS_URL trong .env; config/neo_field_map.yaml và
config/neo_connection.yaml đã điền đầy đủ (xem docs/KE_HOACH.md, bước probe).
Khuyến nghị chạy từ trước 09:00 và để chạy suốt các phiên giao dịch.
"""
import _bootstrap  # noqa: F401
import argparse
import asyncio
import logging
from datetime import date

import pandas as pd
import yaml

from execscreen.config import ROOT, load_config, load_dotenv_if_present
from execscreen.data.collector import FrameSource, run_collector
from execscreen.data.mock import business_days, generate_mock_history
from execscreen.data.quality import QualityChecker
from execscreen.data.storage import Store
from execscreen.neo_api.stream import check_raw_log_path
from execscreen.timeutil import SessionCalendar


async def main():
    load_dotenv_if_present()
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", choices=["mock", "neo"], default="mock")
    ap.add_argument("--db", default="data/execscreen.db")
    ap.add_argument("--interval", type=int, default=5, help="chu kỳ lấy mẫu (giây)")
    ap.add_argument("--raw-log", default=None,
                    help="ghi payload thô ra file riêng (chỉ chế độ neo); không được trùng data/ws_raw_<ngày>.jsonl")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if a.source == "neo" and a.raw_log:
        try:
            check_raw_log_path(a.raw_log)
        except ValueError as e:
            ap.error(str(e))
    cfg = load_config()
    cal = SessionCalendar.from_config(cfg)
    uni = pd.read_csv(ROOT / "config" / "universe_sample.csv")
    store = Store(a.db)
    raw_fh = None
    if a.source == "mock":
        df = generate_mock_history(uni.symbol.tolist(), dict(zip(uni.symbol, uni.tier)),
                                   business_days(date.today(), 3), 5, cal=cal)
        src = FrameSource(df)
        checker = QualityChecker(cal, check_future=False)
    else:
        import os
        from execscreen.neo_api.auth import TokenProvider, make_http_refresher
        from execscreen.neo_api.field_map import FieldMapper
        from execscreen.neo_api.stream import NeoStreamClient
        conn = yaml.safe_load(open(ROOT / "config" / "neo_connection.yaml", encoding="utf-8"))
        mapper = FieldMapper(yaml.safe_load(open(ROOT / "config" / "neo_field_map.yaml", encoding="utf-8")))
        rest_cfg = conn.get("rest") or {}
        refresh_cfg = rest_cfg.get("refresh") or {}
        token = TokenProvider(
            env_var=refresh_cfg.get("access_token_env", "NEO_ACCESS_TOKEN"),
            refresh_fn=make_http_refresher(rest_cfg),
            skew_seconds=int(refresh_cfg.get("skew_seconds", 720)),
        )
        sink = None
        if a.raw_log:
            raw_fh = open(a.raw_log, "a", encoding="utf-8")
            sink = lambda s: raw_fh.write(s.replace("\n", " ") + "\n")

        def on_status(ev: str, info: dict) -> None:
            store.set_status(connected=str(ev == "connected").lower(),
                             last_error=info.get("error", ""),
                             reconnects=info.get("reconnects", ""),
                             parse_errors=info.get("parse_errors", ""))

        client = NeoStreamClient(os.environ[conn["websocket"]["url_env"]], token, mapper,
                                 uni.symbol.tolist(), conn["websocket"], raw_sink=sink,
                                 on_status=on_status)
        src = client.snapshots()
        checker = QualityChecker(cal)
    try:
        stats = await run_collector(
            src, store, checker, interval_s=a.interval,
            status_source=(lambda: {"reconnects": client.reconnects, "parse_errors": client.parse_errors})
            if a.source == "neo" else None,
        )
    finally:
        if raw_fh is not None:
            raw_fh.close()
    print(stats)


if __name__ == "__main__":
    asyncio.run(main())
