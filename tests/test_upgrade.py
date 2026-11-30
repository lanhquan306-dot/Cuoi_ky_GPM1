"""Kiểm thử các nâng cấp: T+2.5, tương quan yếu tố, biểu phí cấu hình, phiên liên tục."""
import asyncio
import base64
import json
import time

import numpy as np
import pandas as pd
import pytest

from execscreen.analytics.features import compute_features
from execscreen.analytics.forward_test import _exit_time, evaluate_run
from execscreen.analytics.pipeline import decision_timestamp
from execscreen.analytics.sensitivity import capacity_curve, factor_correlation
from execscreen.data.benchmarks import benchmark_returns, load_benchmark_csv, parse_dchart
from execscreen.data.collector import FrameSource, Telemetry, run_collector
from execscreen.data.quality import QualityChecker
from execscreen.data.storage import Store
from execscreen.finance.fees import FeeSchedule
from execscreen.neo_api.auth import MissingCredentials, TokenProvider, make_http_refresher
from execscreen.timeutil import TZ_NAME, SessionCalendar


def test_config_weights_split_intraday_strength(cfg):
    assert cfg["factors"]["mom_ref"]["weight"] == pytest.approx(0.5)
    assert cfg["factors"]["range_pos"]["weight"] == pytest.approx(0.5)


def test_tplus25_exit_is_1330_on_second_session(mock_df):
    days = sorted(mock_df["trade_date"].unique())
    t0 = decision_timestamp(days[2], "10:00") + pd.Timedelta(seconds=60)
    exit_ts = _exit_time(days, t0, 2.5)
    assert exit_ts == pd.Timestamp(f"{days[4]} 13:30:00", tz=TZ_NAME)
    assert _exit_time(days[:3], t0, 2.5) is None


def test_evaluate_run_tplus25_end_to_end(filled_store, mock_df, cfg):
    from execscreen.analytics.forward_test import freeze_picks, load_picks
    from execscreen.analytics.pipeline import run_screen

    days = sorted(mock_df["trade_date"].unique())
    t0 = decision_timestamp(days[3], "10:00")
    ranked, _ = run_screen(mock_df, t0, cfg)
    freeze_picks(filled_store.conn, ranked, t0, cfg, 2e8)
    res = evaluate_run(load_picks(filled_store.conn), mock_df, cfg, horizon=2.5)
    assert res["status"] == "OK"
    exits = pd.to_datetime(res["trades"]["exit_ts"])
    assert (exits.dt.strftime("%H:%M:%S") == "13:30:00").all()


def test_correlation_matrix_covers_enabled_factors(mock_df, cfg):
    days = sorted(mock_df["trade_date"].unique())
    feats = compute_features(mock_df, decision_timestamp(days[-1], "10:00"), cfg)
    corr = factor_correlation(feats, cfg)
    assert {"mom_ref", "range_pos", "rvol_tod", "obi3", "range_pct"} <= set(corr.columns)
    assert corr.shape[0] == corr.shape[1]
    for name in corr.columns:
        if feats[name].notna().sum() >= 3 and feats[name].std() > 0:
            assert corr.loc[name, name] == pytest.approx(1.0)
    assert factor_correlation(feats, {"factors": {"x": {"enabled": False}}}) is not None


def test_fee_schedule_is_configurable(monkeypatch, cfg):
    fees = FeeSchedule.from_config(cfg)
    assert fees.provider == "VPBANKS"
    assert (fees.buy_bps, fees.sell_bps, fees.sell_tax_bps) == (15.0, 15.0, 10.0)
    assert fees.round_trip_bps == 40.0
    monkeypatch.setenv("EXECSCREEN_FEE_BUY_BPS", "12.5")
    assert FeeSchedule.from_config(cfg).buy_bps == 12.5
    monkeypatch.delenv("EXECSCREEN_FEE_BUY_BPS")
    bad = {"fees": {"buy_bps": -1, "sell_bps": 15, "sell_tax_bps": 10}}
    with pytest.raises(ValueError):
        FeeSchedule.from_config(bad)


def test_cost_and_obi_ignore_noncontinuous_rows(mock_df, cfg):
    days = sorted(mock_df["trade_date"].unique())
    t = decision_timestamp(days[-2], "10:30")
    base = compute_features(mock_df, t, cfg)

    poisoned = mock_df.copy()
    mask = (poisoned["trade_date"] == days[-2]) & (poisoned["phase"] != "CONTINUOUS")
    poisoned.loc[mask, ["bid1_p", "ask1_p", "bid2_p", "ask2_p"]] = 1e9
    poisoned.loc[mask, ["bid1_v", "ask1_v", "bid2_v", "ask2_v"]] = 1e9
    got = compute_features(poisoned, t, cfg)

    cols = ["cost_p50_bps", "cost_p90_bps", "obi3", "n_snaps", "spread_med_bps"]
    pd.testing.assert_frame_equal(base[cols], got[cols])


# ---------- Nhóm 2: vận hành NEO ----------
def _jwt(exp: float) -> str:
    body = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"h.{body}.s"


def test_token_refreshes_before_expiry(monkeypatch):
    calls = []

    def refresh():
        calls.append(1)
        return _jwt(time.time() + 3600)

    monkeypatch.setenv("NEO_ACCESS_TOKEN", _jwt(time.time() + 600))   # còn 10 phút
    tp = TokenProvider(refresh_fn=refresh)
    assert tp.get() != "" and calls == [1]

    monkeypatch.setenv("NEO_ACCESS_TOKEN", _jwt(time.time() + 3600))
    tp2 = TokenProvider(refresh_fn=lambda: pytest.fail("token còn hạn, không được làm mới"))
    assert tp2.get() != ""


def test_http_refresher_needs_credentials(monkeypatch):
    monkeypatch.setenv("NEO_REST_BASE_URL", "https://example.invalid")
    for k in ("NEO_REFRESH_TOKEN", "NEO_USERNAME", "NEO_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    fn = make_http_refresher({"base_url_env": "NEO_REST_BASE_URL",
                              "endpoints": {"token": "/auth/token"}})
    with pytest.raises(MissingCredentials):
        fn()


def test_http_refresher_sends_browser_user_agent(monkeypatch):
    import execscreen.neo_api.auth as auth

    seen = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b'{"access_token": "abc"}'

    def fake_urlopen(req, timeout=None):
        seen["headers"] = dict(req.header_items())
        return FakeResponse()

    monkeypatch.setattr(auth.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv("NEO_REST_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("NEO_REFRESH_TOKEN", "refresh")
    fn = make_http_refresher({"base_url_env": "NEO_REST_BASE_URL",
                              "endpoints": {"token": "/auth/token"}})
    assert fn() == "abc"
    headers = {k.lower(): v for k, v in seen["headers"].items()}
    assert "Mozilla/5.0" in headers["user-agent"]


def test_token_provider_uses_alias_without_refresh(monkeypatch):
    monkeypatch.delenv("NEO_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("NEO_API_KEY", _jwt(time.time() + 3600))
    tp = TokenProvider(refresh_fn=lambda: pytest.fail("token còn hạn, không được làm mới"))
    assert tp.get() != ""


def test_http_refresher_uses_auth_host(monkeypatch):
    monkeypatch.setenv("NEO_AUTH_BASE_URL", "https://auth.example")
    fn = make_http_refresher({"auth_base_url_env": "NEO_AUTH_BASE_URL",
                              "endpoints": {"token": "/auth/token"}})
    assert fn.url == "https://auth.example/auth/token"
    monkeypatch.delenv("NEO_AUTH_BASE_URL", raising=False)
    fn2 = make_http_refresher({"endpoints": {"token": "/auth/token"}})
    assert fn2.url == "https://external.vpbanks.com.vn/auth/token"


def test_storage_has_lookup_indexes(tmp_path):
    st = Store(tmp_path / "idx.db")
    names = {r[0] for r in st.conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"idx_snapshots_symbol_ts", "idx_snapshots_ts"} <= names
    st.close()


def test_collector_reports_latency_and_drop_rate(tmp_path, mock_df, cfg):
    st = Store(tmp_path / "tel.db")
    df = mock_df[mock_df["trade_date"] == mock_df["trade_date"].iloc[0]].head(800)
    tel = Telemetry()
    out = asyncio.run(run_collector(
        FrameSource(df), st, QualityChecker(SessionCalendar.from_config(cfg), check_future=False),
        interval_s=60, telemetry=tel))
    status = st.get_status()
    assert int(status["received"]) == len(df) == out["received"]
    assert status["accepted"] != ""
    assert "avg_latency_ms" in status and "packet_drop_rate" in status
    assert 0.0 <= float(status["packet_drop_rate"]) <= 1.0
    st.close()


# ---------- Nhóm 3: capacity curve & benchmark ----------
def test_capacity_curve_ranks_same_cut_across_capitals(mock_df, cfg):
    days = sorted(mock_df["trade_date"].unique())
    t = decision_timestamp(days[-1], "10:00")
    curve = capacity_curve(mock_df, cfg, t, capitals=[100e6, 5e9], top_n=3)
    assert list(curve["capital_vnd"]) == [100e6, 5e9]
    assert all(isinstance(xs, list) and len(xs) <= 3 for xs in curve["top_symbols"])
    assert curve.loc[0, "delta_cost_p90_bps"] == pytest.approx(0.0)
    assert {"n_eligible", "n_cost_high", "n_beyond_depth", "median_cost_p90_bps"} <= set(curve.columns)


def test_benchmark_csv_and_returns(tmp_path):
    p = tmp_path / "bench.csv"
    p.write_text("date,symbol,close\n2026-11-10,VNINDEX,1000\n2026-11-11,VNINDEX,1010\n"
                 "2026-11-12,VNINDEX,990\n", encoding="utf-8")
    bench = load_benchmark_csv(p)
    rets = benchmark_returns(bench, "2026-11-10", "2026-11-11", ["VNINDEX"])
    assert rets["VNINDEX"] == pytest.approx(0.01)
    # thiếu đúng ngày thoát thì lấy close gần nhất trước đó
    assert benchmark_returns(bench, "2026-11-10", "2026-11-13", ["VNINDEX"])["VNINDEX"] == pytest.approx(-0.01)


def test_parse_dchart_maps_vn_dates():
    payload = {"t": [1795132800, 1795392000], "c": [1688.79, None]}
    out = parse_dchart(payload, "vnindex")
    assert len(out) == 1
    row = out.iloc[0]
    assert row["symbol"] == "VNINDEX"
    assert row["trade_date"] == "2026-11-20"
    assert row["close"] == pytest.approx(1688.79)


def test_fetch_dchart_closes_sends_only_browser_ua(monkeypatch):
    import execscreen.data.benchmarks as bm

    seen = {}

    class FakeResponse:
        status_code = 200
        text = ""

        def json(self):
            return {"t": [1795132800, 1795392000], "c": [1688.79, 1697.14]}

    def fake_get(url, params=None, headers=None, timeout=None):
        seen.update(url=url, params=params, headers=headers)
        return FakeResponse()

    monkeypatch.setattr(bm.requests, "get", fake_get)
    out = bm.fetch_dchart_closes(["VNINDEX"], days=10)
    assert seen["params"]["symbol"] == "VNINDEX"
    assert seen["params"]["resolution"] == "D"
    assert "User-Agent" in seen["headers"] and "Accept" not in seen["headers"]
    assert list(out["trade_date"]) == ["2026-11-20", "2026-11-23"]
    assert out["close"].tolist() == pytest.approx([1688.79, 1697.14])


def test_evaluate_run_reports_benchmark_excess(filled_store, mock_df, cfg):
    from execscreen.analytics.forward_test import freeze_picks, load_picks
    from execscreen.analytics.pipeline import run_screen

    days = sorted(mock_df["trade_date"].unique())
    t0 = decision_timestamp(days[3], "10:00")
    ranked, _ = run_screen(mock_df, t0, cfg)
    freeze_picks(filled_store.conn, ranked, t0, cfg, 2e8)
    bench = pd.DataFrame({
        "symbol": "VNINDEX", "trade_date": [days[3], days[4]], "close": [1000.0, 1010.0],
    })
    res = evaluate_run(load_picks(filled_store.conn), mock_df, cfg, horizon=1, benchmarks=bench)
    assert res["status"] == "OK"
    assert res["benchmark_symbol"] == "VNINDEX"
    assert res["benchmark_return"] == pytest.approx(0.01)
    assert res["excess_vs_benchmark"] == pytest.approx(res["mean_net_pick"] - 0.01)
    assert res["benchmarks"][0]["excess_vs_benchmark"] == pytest.approx(res["excess_vs_benchmark"])


def test_benchmarks_table_roundtrip(tmp_path):
    st = Store(tmp_path / "b.db")
    n = st.upsert_benchmarks([
        {"symbol": "vnindex", "trade_date": "2026-11-17", "close": 1200.5},
        {"symbol": "VN30", "trade_date": "2026-11-17", "close": 1300.0},
    ])
    assert n == 2
    back = st.read_benchmarks()
    assert set(back["symbol"]) == {"VNINDEX", "VN30"}
    assert st.upsert_benchmarks([{"symbol": "VNINDEX", "trade_date": "2026-11-17", "close": 1201.0}]) == 1
    assert float(st.read_benchmarks().set_index("symbol").loc["VNINDEX", "close"]) == 1201.0
    st.close()
