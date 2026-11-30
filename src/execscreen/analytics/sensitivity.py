"""Độ nhạy của xếp hạng theo trọng số: nếu đổi trọng số ±rel thì thứ hạng thay đổi thế nào?

Kết quả chính: tương quan hạng Spearman với xếp hạng gốc và mức trùng top-N. Nếu thứ hạng
rất nhạy, không nên diễn giải mạnh thứ tự chính xác của các mã.
"""
from __future__ import annotations

import copy

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from .features import compute_features
from .scoring import enabled_factors, resolve_thresholds, score_table


def weight_sensitivity(feats: pd.DataFrame, cfg: dict, n_draws: int = 200, rel: float = 0.3,
                       top_n: int = 5, seed: int = 42, frozen: dict | None = None) -> dict:
    base, th = score_table(feats, cfg, frozen)
    elig = base[base["eligible"]]
    if len(elig) < max(top_n, 3):
        return {"ok": False, "reason": "quá ít mã đủ điều kiện để đo độ nhạy"}
    th_frozen = frozen or {"max_cost_p90_bps": th["max_cost_p90_bps"]}   # giữ ngưỡng cố định giữa các lần chạy
    base_rank = elig["net_score"].rank(ascending=False)
    base_top = set(elig.nsmallest(top_n, "rank").index)
    rng = np.random.default_rng(seed)
    rhos, overlaps = [], []
    freq = pd.Series(0.0, index=elig.index)
    names = enabled_factors(cfg)
    for _ in range(n_draws):
        c2 = copy.deepcopy(cfg)
        for n in names:
            c2["factors"][n]["weight"] = cfg["factors"][n]["weight"] * rng.uniform(1 - rel, 1 + rel)
        t2, _ = score_table(feats, c2, th_frozen)
        e2 = t2[t2["eligible"]].reindex(elig.index)
        r2 = e2["net_score"].rank(ascending=False)
        ok = r2.notna()
        if ok.sum() >= 3:
            rhos.append(spearmanr(base_rank[ok], r2[ok]).statistic)
        top2 = set(e2.nsmallest(top_n, "rank").index) if e2["rank"].notna().any() else set()
        overlaps.append(len(base_top & top2) / top_n)
        for s in top2:
            freq[s] += 1
    return {"ok": True, "n_draws": n_draws, "rel": rel,
            "spearman_mean": float(np.nanmean(rhos)), "spearman_min": float(np.nanmin(rhos)),
            "topn_overlap_mean": float(np.mean(overlaps)),
            "topn_frequency": (freq / n_draws).sort_values(ascending=False)}


def factor_correlation(feats: pd.DataFrame, cfg: dict, method: str = "pearson") -> pd.DataFrame:
    """Ma trận tương quan giữa các yếu tố đang bật (kiểm tra đa cộng tuyến).

    Chỉ dùng các dòng có dữ liệu (pairwise), không lấp NaN bằng 0 để tránh làm sai hệ số.
    """
    names = [n for n in enabled_factors(cfg) if n in feats.columns]
    if not names:
        return pd.DataFrame()
    return feats[names].corr(method=method, min_periods=3)


def capacity_curve(df_snapshots: pd.DataFrame, cfg: dict, as_of, capitals=(100e6, 1e9, 5e9),
                   top_n: int = 10, frozen: dict | None = None) -> pd.DataFrame:
    """Xếp hạng lại tại CÙNG `as_of` cho từng mức vốn; đo chi phí và số mã bị loại.

    Ngưỡng chi phí được cố định theo mức vốn đầu tiên (hoặc `frozen` truyền vào) để so sánh
    công bằng giữa các mức vốn; các cổng còn lại (participation, depth) thay đổi theo vốn.

    Cột trả về: capital_vnd, top_symbols (danh sách), n_eligible, n_cost_high, n_beyond_depth,
    median_cost_p90_bps, delta_cost_p90_bps (so với mức vốn đầu), n_quote_ok.
    """
    rows = []
    base_th = frozen
    for cap in capitals:
        cap = float(cap)
        feats = compute_features(df_snapshots, as_of, cfg, cap)
        if feats.empty:
            rows.append({"capital_vnd": cap, "top_symbols": [], "n_eligible": 0, "n_cost_high": 0,
                         "n_beyond_depth": 0, "median_cost_p90_bps": np.nan,
                         "n_quote_ok": 0})
            continue
        if base_th is None:  # ngưỡng lấy từ lát cắt vốn nhỏ nhất, giữ nguyên cho các mức sau
            base_th = {"max_cost_p90_bps": resolve_thresholds(cfg, feats)["max_cost_p90_bps"]}
        table, _ = score_table(feats, cfg, base_th)
        elig = table[table["eligible"]]
        reasons = table["gate_reasons"].fillna("")
        q = feats.loc[feats["quote_ok"], "cost_p90_bps"].dropna()
        rows.append({
            "capital_vnd": cap,
            "top_symbols": [str(s) for s in elig.head(top_n).index],
            "n_eligible": int(len(elig)),
            "n_cost_high": int(reasons.str.contains("COST_HIGH").sum()),
            "n_beyond_depth": int(reasons.str.contains("BEYOND_DEPTH").sum()),
            "median_cost_p90_bps": float(q.median()) if len(q) else np.nan,
            "n_quote_ok": int(len(q)),
        })
    out = pd.DataFrame(rows)
    base_cost = out["median_cost_p90_bps"].iloc[0] if len(out) else np.nan
    out["delta_cost_p90_bps"] = out["median_cost_p90_bps"] - base_cost
    return out
