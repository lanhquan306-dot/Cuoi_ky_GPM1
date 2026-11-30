"""Xuất đường cong năng lực vốn tại một thời điểm: xếp hạng Top-N và chi phí theo từng mức vốn.

  python scripts/capacity_curve.py --db data/execscreen.db --date 2026-11-17 --top-n 10
"""
import _bootstrap  # noqa: F401
import argparse
from pathlib import Path

from execscreen.analytics.pipeline import decision_timestamp
from execscreen.analytics.sensitivity import capacity_curve
from execscreen.config import load_config
from execscreen.data.storage import Store


def parse_capitals(text: str) -> list[float]:
    out = []
    for part in text.split(","):
        p = part.strip().lower()
        mult = 1.0
        if p.endswith("b"):
            mult, p = 1e9, p[:-1]
        elif p.endswith("m"):
            mult, p = 1e6, p[:-1]
        out.append(float(p) * mult)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/execscreen.db")
    ap.add_argument("--date", default=None, help="YYYY-MM-DD (mặc định phiên gần nhất)")
    ap.add_argument("--time", default=None, help="HH:MM (mặc định forward_test.decision_time)")
    ap.add_argument("--capitals", default="100e6,1e9,5e9", help="vd: 100m,1b,5b")
    ap.add_argument("--top-n", type=int, default=10)
    ap.add_argument("--out", default="data/capacity_curve.csv")
    a = ap.parse_args()
    cfg = load_config()
    store = Store(a.db)
    snaps = store.read_snapshots()
    dates = sorted(snaps["trade_date"].unique())
    if not dates:
        raise SystemExit("Chưa có snapshot nào.")
    d = a.date or dates[-1]
    t = decision_timestamp(d, a.time or cfg["forward_test"]["decision_time"])
    curve = capacity_curve(snaps, cfg, t, parse_capitals(a.capitals), a.top_n)
    show = curve.copy()
    show["top_symbols"] = show["top_symbols"].map(lambda xs: ";".join(xs))
    print(show.to_string(index=False))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    show.to_csv(out, index=False, encoding="utf-8-sig")
    print(f"\nSaved: {out}")


if __name__ == "__main__":
    main()
