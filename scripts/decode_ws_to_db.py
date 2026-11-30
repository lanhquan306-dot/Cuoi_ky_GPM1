"""Giải mã file WebSocket thô (Avro binary) và nạp vào SQLite data/execscreen.db."""
from __future__ import annotations

import _bootstrap  # noqa: F401
import argparse
import base64
import json
import sqlite3
from datetime import datetime, timezone, timedelta

from execscreen.config import load_config
from execscreen.neo_api.avro import decode_packet
from execscreen.timeutil import SessionCalendar

VN_TZ = timezone(timedelta(hours=7))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default="data/ws_raw_20261120.jsonl", help="file JSONL thô cần giải mã")
    ap.add_argument("--db", default="data/execscreen.db")
    a = ap.parse_args()
    raw_path, db_path = a.raw, a.db
    cal = SessionCalendar.from_config(load_config())
    con = sqlite3.connect(db_path)
    cur = con.cursor()

    sql = """
    INSERT OR IGNORE INTO snapshots (
        symbol, ts, trade_date, source, phase, q_flags, ingest_ts,
        ref, ceiling, floor, last, open, high, low, cum_volume, cum_value,
        bid1_p, bid1_v, bid2_p, bid2_v, bid3_p, bid3_v,
        ask1_p, ask1_v, ask2_p, ask2_v, ask3_p, ask3_v,
        fbuy_vol, fsell_vol, fbuy_val, fsell_val, room_cur, room_total
    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """

    batch = []
    ok = err = 0
    now_iso = datetime.now(VN_TZ).isoformat(timespec="seconds")

    with open(raw_path, encoding="utf-8") as f:
        for line in f:
            try:
                rec = json.loads(line)
                raw = base64.b64decode(rec["data"])
                d = decode_packet(raw)
                dt = datetime.fromtimestamp(rec["ts"], tz=VN_TZ)
                ts_iso = dt.isoformat(timespec="milliseconds")
                row = (
                    d["symbol"], ts_iso, dt.strftime("%Y-%m-%d"), "neo", cal.phase(dt), "", now_iso,
                    d["ref"], d["ceiling"], d["floor"], d["last"], d["open"], d["high"], d["low"],
                    d["cum_volume"], d["cum_value"],
                    d["bid1_p"], d["bid1_v"], d["bid2_p"], d["bid2_v"], d["bid3_p"], d["bid3_v"],
                    d["ask1_p"], d["ask1_v"], d["ask2_p"], d["ask2_v"], d["ask3_p"], d["ask3_v"],
                    d["fbuy_vol"], d["fsell_vol"], d["fbuy_val"], d["fsell_val"],
                    d["room_cur"], d["room_total"],
                )
                batch.append(row)
                ok += 1
                if len(batch) >= 5000:
                    cur.executemany(sql, batch)
                    con.commit()
                    batch.clear()
            except Exception:
                err += 1

    if batch:
        cur.executemany(sql, batch)
        con.commit()

    total_db = cur.execute("SELECT COUNT(*), COUNT(DISTINCT symbol) FROM snapshots WHERE source='neo'").fetchone()
    sample = cur.execute(
        "SELECT symbol, ts, last, bid1_p, ask1_p, cum_volume, fbuy_vol FROM snapshots WHERE source='neo' LIMIT 3"
    ).fetchall()
    con.close()

    print(f"{raw_path}: giải mã {ok:,} gói | bỏ qua {err:,} dòng (JSON lỗi/không có ts)")
    print(f"Trong DB (source='neo'): {total_db[0]:,} dòng | {total_db[1]} mã chứng khoán")
    print("3 dòng mẫu:", sample)


if __name__ == "__main__":
    main()
