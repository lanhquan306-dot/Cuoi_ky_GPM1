"""Đánh giá forward-test cho mọi lần đã chốt và in tổng hợp (kèm cảnh báo mẫu nhỏ)."""
import _bootstrap  # noqa: F401
import argparse

from execscreen.analytics.forward_test import evaluate_run, load_picks, summarize_runs
from execscreen.config import load_config
from execscreen.data.benchmarks import load_benchmarks
from execscreen.data.storage import Store


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/execscreen.db")
    ap.add_argument("--horizon", type=float, default=None,
                    help="1 = phiên T+1 (mặc định); 2.5 = T+2, thoát sau 13:30")
    ap.add_argument("--benchmarks-csv", default=None,
                    help="CSV dự phòng symbol,trade_date,close (mặc định config/benchmarks.csv)")
    a = ap.parse_args()
    if a.horizon is not None and a.horizon not in (1, 2.5):
        raise SystemExit("--horizon chỉ nhận 1 hoặc 2.5")
    cfg = load_config()
    h = a.horizon or float(cfg["forward_test"]["horizons_sessions"][0])
    store = Store(a.db)
    snaps, picks = store.read_snapshots(), load_picks(store.conn)
    bench = load_benchmarks(store, cfg["forward_test"].get("benchmarks"), a.benchmarks_csv)
    if picks.empty:
        raise SystemExit("Chưa có lần chốt nào.")
    results = []
    for rid, g in picks.groupby("run_id"):
        r = evaluate_run(g, snaps, cfg, h, benchmarks=bench)
        results.append(r)
        if r["status"] == "OK":
            bench_txt = "".join(
                f" | vượt {b['symbol']} {b['excess_vs_benchmark']:+.2%}" for b in r.get("benchmarks", []))
            print(f"{rid}: top-N ròng {r['mean_net_pick']:+.2%} | vượt trội {r['excess_vs_eligible']:+.2%} "
                  f"| IC {r['rank_ic']:+.2f} | hạng so với ngẫu nhiên {r['random_pctile']:.0%}{bench_txt}")
        else:
            print(f"{rid}: {r['status']} {r.get('reason', '')}")
    print(summarize_runs(results, cfg))


if __name__ == "__main__":
    main()
