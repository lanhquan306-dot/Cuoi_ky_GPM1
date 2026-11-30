"""Bộ thu thập: nguồn (NEO WebSocket / mô phỏng) -> kiểm tra chất lượng -> lấy mẫu -> SQLite.

Lấy mẫu theo THỜI GIAN SỰ KIỆN (không theo đồng hồ máy): mỗi mã ghi snapshot cuối cùng của mỗi
khoảng `interval_s`. Nhờ vậy cùng một logic chạy cho dữ liệu thật lẫn phát lại nhanh.
"""
from __future__ import annotations

import logging
from typing import AsyncIterator, Callable

from ..neo_api.models import Snapshot
from ..timeutil import to_vn
from .quality import QualityChecker
from .storage import Store

log = logging.getLogger("execscreen.collector")


class Telemetry:
    """Bộ đếm vận hành: độ trễ, tỷ lệ gói thiếu ước tính, tin hỏng, số lần nối lại.

    Tỷ lệ rơi gói là ƯỚC LƯỢNG: đếm số khoảng lấy mẫu bị thiếu giữa hai bản tin liên tiếp
    của cùng một mã. Mã thanh khoản thấp cũng có thể tạo khoảng trống, nên chỉ dùng làm chỉ báo.
    """

    def __init__(self):
        self.received = 0
        self.accepted = 0
        self.rejected = 0
        self.gaps = 0
        self.buckets = 0
        self.parse_errors = 0
        self.reconnects = 0
        self._last_bucket: dict[str, int] = {}
        self._lat_sum = 0.0
        self._lat_n = 0

    def observe_latency(self, snap: Snapshot) -> None:
        if snap.ingest_ts is None:
            return
        ms = (snap.ingest_ts - snap.ts).total_seconds() * 1000.0
        if 0 <= ms <= 3_600_000:  # bỏ qua đồng hồ lệch bất thường
            self._lat_sum += ms
            self._lat_n += 1

    def observe_bucket(self, symbol: str, bucket: int) -> None:
        prev = self._last_bucket.get(symbol)
        self._last_bucket[symbol] = bucket
        self.buckets += 1
        if prev is not None and bucket > prev + 1:
            self.gaps += bucket - prev - 1

    @property
    def avg_latency_ms(self) -> float | None:
        return round(self._lat_sum / self._lat_n, 1) if self._lat_n else None

    @property
    def packet_drop_rate(self) -> float:
        total = self.buckets + self.gaps
        return round(self.gaps / total, 4) if total else 0.0

    def as_status(self) -> dict:
        out = {
            "received": self.received,
            "accepted": self.accepted,
            "rejected": self.rejected,
            "packet_drop_rate": self.packet_drop_rate,
            "parse_errors": self.parse_errors,
            "reconnects": self.reconnects,
        }
        if self.avg_latency_ms is not None:
            out["avg_latency_ms"] = self.avg_latency_ms
        return out



class Sampler:
    def __init__(self, interval_s: int):
        self.interval = interval_s
        self._pending: dict[str, tuple[int, Snapshot, str, str]] = {}

    def offer(self, snap: Snapshot, phase: str, flags: str) -> tuple[Snapshot, str, str] | None:
        """Trả về snapshot của khoảng trước nếu khoảng mới bắt đầu; luôn nhớ bản mới nhất."""
        bucket = int(to_vn(snap.ts).timestamp() // self.interval)
        prev = self._pending.get(snap.symbol)
        self._pending[snap.symbol] = (bucket, snap, phase, flags)
        if prev is not None and prev[0] < bucket:
            return prev[1], prev[2], prev[3]
        return None

    def flush(self) -> list[tuple[Snapshot, str, str]]:
        out = [(s, p, f) for (_, s, p, f) in self._pending.values()]
        self._pending.clear()
        return out


async def run_collector(source: AsyncIterator[Snapshot], store: Store, checker: QualityChecker,
                        interval_s: int = 5, batch_size: int = 500, heartbeat_every: int = 200,
                        telemetry: Telemetry | None = None,
                        status_source: Callable[[], dict] | None = None) -> dict:
    """Tiêu thụ `source` đến khi hết (mô phỏng) hoặc bị hủy (thật). Trả về thống kê."""
    sampler, buf = Sampler(interval_s), []
    tel = telemetry or Telemetry()
    n_in = 0
    src_name = "?"
    quality_day: str | None = None

    def flush_quality() -> None:
        """Ghi số đếm chất lượng tích lũy vào đúng ngày của chúng; không bỏ số đếm nào."""
        if quality_day is None:
            return
        counts = checker.drain_counts()
        if counts:
            store.add_quality(quality_day, src_name, counts)

    def status(connected: bool, **extra) -> None:
        payload = {"connected": "true" if connected else "false",
                   "received": tel.received, "accepted": tel.accepted, "rejected": tel.rejected,
                   "avg_latency_ms": tel.avg_latency_ms, "packet_drop_rate": tel.packet_drop_rate,
                   "parse_errors": tel.parse_errors, "reconnects": tel.reconnects}
        if status_source is not None:
            payload.update(status_source())
        payload.update(extra)
        store.set_status(**{k: v for k, v in payload.items() if v is not None})

    store.set_status(connected="true")
    try:
        async for snap in source:
            n_in += 1
            src_name = snap.source
            # Sang ngày mới: chốt số đếm của ngày trước TRƯỚC khi tính bản tin này.
            snap_day = to_vn(snap.ts).strftime("%Y-%m-%d") if snap.ts is not None else quality_day
            if snap_day is not None and snap_day != quality_day:
                flush_quality()
                quality_day = snap_day
            tel.received += 1
            tel.observe_latency(snap)
            ok, flags = checker.check(snap)
            if ok:
                tel.accepted += 1
                bucket = int(to_vn(snap.ts).timestamp() // interval_s)
                tel.observe_bucket(snap.symbol, bucket)
                phase = checker.phase_of(snap)
                done = sampler.offer(snap, phase, ",".join(f for f in flags))
                if done:
                    s, p, f = done
                    buf.append(s.to_row(p, f))
            else:
                tel.rejected += 1
            if len(buf) >= batch_size:
                store.insert_rows(buf); buf.clear()
            if n_in % heartbeat_every == 0:
                flush_quality()  # ghi định kỳ: kill cứng cũng không mất số đếm đã tích lũy
                status(True, last_msg_ts=to_vn(snap.ts).isoformat(), msgs=n_in, source=src_name)
    except Exception as e:  # mất kết nối / lỗi nguồn: ghi trạng thái để giao diện hiển thị rõ ràng
        log.exception("Collector gặp lỗi: %s", e)
        status(False, last_error=repr(e))
        raise
    finally:
        for s, p, f in sampler.flush():
            buf.append(s.to_row(p, f))
        store.insert_rows(buf)
        flush_quality()
        status(False, msgs=n_in)
    return {"received": n_in, "stored": store.count(),
            "avg_latency_ms": tel.avg_latency_ms, "packet_drop_rate": tel.packet_drop_rate,
            "reconnects": tel.reconnects, "rejected": tel.rejected}


class FrameSource:
    """Phát lại một DataFrame snapshot như một nguồn bất đồng bộ (dùng cho mô phỏng/kiểm thử)."""

    def __init__(self, df):
        from ..neo_api.models import snapshot_from_row
        self._rows = df.sort_values(["ts", "symbol"]).to_dict("records")
        self._conv = snapshot_from_row

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        import pandas as pd
        for r in self._rows:
            r = {k: (None if (isinstance(v, float) and v != v) else v) for k, v in r.items()}
            r["ts"] = r["ts"].isoformat() if hasattr(r["ts"], "isoformat") else r["ts"]
            if r.get("ingest_ts") is not None and hasattr(r["ingest_ts"], "isoformat"):
                r["ingest_ts"] = r["ingest_ts"].isoformat()
            yield self._conv(r)
