"""Render/API cho bộ chọn chu kỳ Forward-test và Capacity Curve (on-demand)."""
from fastapi.testclient import TestClient
import pytest

from execscreen.analytics.forward_test import freeze_picks
from execscreen.analytics.pipeline import decision_timestamp, run_screen
from execscreen.app.main import app, load_snaps
from execscreen.data.storage import Store


@pytest.fixture()
def app_db(tmp_path, monkeypatch, mock_df, cfg):
    db = tmp_path / "web.db"
    store = Store(db)
    store.insert_frame(mock_df)
    days = sorted(mock_df["trade_date"].unique())
    t0 = decision_timestamp(days[3], "10:00")
    ranked, _ = run_screen(mock_df, t0, cfg, 2e8)
    freeze_picks(store.conn, ranked, t0, cfg, 2e8)
    store.upsert_benchmarks([
        {"symbol": "VNINDEX", "trade_date": days[3], "close": 1000.0},
        {"symbol": "VNINDEX", "trade_date": days[4], "close": 1005.0},
        {"symbol": "VNINDEX", "trade_date": days[5], "close": 1010.0},
        {"symbol": "VN30", "trade_date": days[3], "close": 1500.0},
        {"symbol": "VN30", "trade_date": days[4], "close": 1505.0},
        {"symbol": "VN30", "trade_date": days[5], "close": 1515.0},
    ])
    store.close()
    monkeypatch.setenv("EXECSCREEN_DB", str(db))
    return {"db": db, "days": days}


def test_dashboard_prefers_neo_and_falls_back_to_mock(app_db):
    db = app_db["db"]
    assert set(load_snaps(str(db), 0)["source"]) == {"mock"}   # DB demo thuần mock
    store = Store(db)
    try:
        neo = store.read_snapshots().head(25).assign(source="neo")
        store.insert_frame(neo)
    finally:
        store.close()
    out = load_snaps(str(db), 0)
    assert set(out["source"]) == {"neo"}
    assert len(out) == 25


def test_page_has_horizon_selector_and_lazy_capacity_card(app_db):
    with TestClient(app) as client:
        html = client.get("/").text
    assert 'id="horizon-select"' in html
    assert "T+1 (Phiên kế tiếp)" in html
    assert "T+2.5 (13:30 ngày T+2)" in html
    assert 'id="forward-results"' in html
    assert "Vượt VNINDEX cùng kỳ" in html          # horizon mặc định = 1
    assert 'id="capacity-run"' in html
    assert "Chạy so sánh (100tr / 1 tỷ / 5 tỷ)" in html
    assert "Chưa chạy so sánh" in html             # không tự tính khi tải trang


def test_forward_api_switches_horizon(app_db):
    days = app_db["days"]
    base = {"date": days[-1], "time": "10:00", "capital_m": "200"}
    with TestClient(app) as client:
        r1 = client.post("/api/forward-test", data={**base, "horizon": "1"})
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["horizon"] == 1.0 and d1["results"]
        assert d1["results"][0]["status"] == "OK"
        assert "Vượt VNINDEX cùng kỳ" in d1["html"]
        assert d1["summary"]["n_runs"] >= 1
        assert "VNINDEX" in d1["summary"]["benchmark_excess"]

        r2 = client.post("/api/forward-test", data={**base, "horizon": "2.5"})
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["horizon"] == 2.5 and d2["results"]
        assert all(r["horizon"] == 2.5 for r in d2["results"])
        assert d2["results"][0]["status"] == "OK"

        bad = client.post("/api/forward-test", data={**base, "horizon": "3"})
        assert bad.status_code == 422


def test_capacity_curve_api(app_db):
    days = app_db["days"]
    with TestClient(app) as client:
        resp = client.get("/api/capacity-curve", params={"date": days[-1], "time": "10:00"})
    assert resp.status_code == 200
    data = resp.json()
    rows = data["rows"]
    assert data["top_n"] == 10 and len(rows) == 3
    assert [r["capital_label"] for r in rows] == ["100 triệu", "1 tỷ", "5 tỷ"]
    for row in rows:
        assert {"n_eligible", "n_cost_high", "n_beyond_depth",
                "median_cost_p90_bps", "delta_cost_p90_bps", "top_symbols"} <= set(row)
        assert isinstance(row["top_symbols"], list)
    assert rows[0]["delta_cost_p90_bps"] == pytest.approx(0.0)
