"""Client ghi dữ liệu thật từ WebSocket NEO (kèm timestamp) để giải mã sau phiên."""
from __future__ import annotations

import asyncio
import base64
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import random
import struct
from typing import AsyncIterator, Callable

from ..timeutil import now_vn
from .auth import TokenProvider, mask
from .avro import decode_packet
from .field_map import FieldMapper, ParseError, StateMerger
from .models import NUMERIC_FIELDS, Snapshot

log = logging.getLogger("execscreen.neo.stream")

RAW_DIR = "data"


def raw_log_path(day: str | None = None) -> str:
    """Đường dẫn file JSONL thô, mặc định theo ngày Việt Nam hiện tại."""
    day = day or now_vn().strftime("%Y%m%d")
    return os.path.join(RAW_DIR, f"ws_raw_{day}.jsonl")


def check_raw_log_path(path: str) -> None:
    """Chặn file log phụ trùng file ws_raw_<ngày>.jsonl do client tự ghi."""
    p = Path(path)
    if p.name.startswith("ws_raw_") and p.resolve().parent == Path(RAW_DIR).resolve():
        raise ValueError(
            "--raw-log phải là file riêng, không dùng chung data/ws_raw_<ngày>.jsonl. "
            "Client đã tự ghi JSON kèm ts; hãy chọn ví dụ --raw-log data/raw/payload.log"
        )


def backoff_delays(min_s: float, max_s: float, rng: random.Random | None = None):
    rng = rng or random.Random()
    d = min_s
    while True:
        yield min(max_s, d) * (0.8 + 0.4 * rng.random())
        d = min(max_s, d * 2)


class NeoStreamClient:
    def __init__(self, url: str, token: TokenProvider, mapper: FieldMapper, symbols: list[str],
                 conn_cfg: dict, raw_sink: Callable[[str], None] | None = None,
                 on_status: Callable[[str, dict], None] | None = None):
        self.url, self.token, self.mapper, self.symbols = url, token, mapper, symbols
        self.cfg = conn_cfg
        self.raw_sink = raw_sink
        self.on_status = on_status or (lambda ev, info: None)
        self.merger = StateMerger("neo")
        self.parse_errors = 0
        self.reconnects = 0
        self.messages = 0
        os.makedirs(RAW_DIR, exist_ok=True)
        self._raw_fh = None
        self._raw_day: str | None = None
        self.out_path = raw_log_path()

    def _close_raw(self) -> None:
        if self._raw_fh is not None:
            self._raw_fh.close()
        self._raw_fh = None
        self._raw_day = None

    def _write_raw(self, raw: str | bytes, now: datetime | None = None) -> dict:
        """Ghi một tin thô; tự xoay file khi sang ngày mới theo giờ Việt Nam."""
        now = now or now_vn()
        day = now.strftime("%Y%m%d")
        if day != self._raw_day:
            self._close_raw()
            self._raw_day = day
            self.out_path = raw_log_path(day)
            os.makedirs(os.path.dirname(self.out_path), exist_ok=True)
            self._raw_fh = open(self.out_path, "a", encoding="utf-8")
            log.info("Ghi dữ liệu thật vào %s", self.out_path)
        rec = {
            "ts": now.timestamp(),
            "fmt": "bin" if isinstance(raw, bytes) else "txt",
            "data": base64.b64encode(raw).decode("ascii") if isinstance(raw, bytes) else raw,
        }
        self._raw_fh.write(json.dumps(rec) + "\n")
        return rec

    def _handle(self, raw: str | bytes) -> Snapshot | None:
        """Giải mã một tin; tin hỏng chỉ tăng bộ đếm, không làm rơi kết nối.

        Khung nhị phân (Avro) được giải mã trực tiếp để ghi DB ngay trong phiên; khung
        văn bản (JSON) vẫn đi qua ánh xạ trường cấu hình.
        """
        try:
            if isinstance(raw, bytes):
                d = decode_packet(raw)
                symbol = str(d.pop("symbol", "")).upper()
                if not symbol:
                    raise ParseError("gói nhị phân không có mã")
                vals = {k: d[k] for k in NUMERIC_FIELDS if d.get(k) is not None}
                return self.merger.update(symbol, None, vals)
            payload = json.loads(raw)
            symbol, ts, vals = self.mapper.parse(payload)
        except (ValueError, ParseError, UnicodeDecodeError, TypeError, IndexError, struct.error):
            self.parse_errors += 1
            return None
        return self.merger.update(symbol, ts, vals)

    async def _renew_token_loop(self, ws) -> None:
        """Làm mới token trước khi hết hạn và xác thực lại trên kết nối đang mở."""
        every = float(self.cfg.get("token_check_s", 30))
        while True:
            await asyncio.sleep(every)
            try:
                before = self.token.current
                token = self.token.get()
                if token != before:
                    await ws.send(json.dumps({"action": "auth", "data": token}))
                    log.info("Đã làm mới token và xác thực lại kết nối")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("Không làm mới được token (%s); sẽ thử lại", type(e).__name__)

    def _subscribe_message(self) -> str:
        tpl = self.cfg["subscribe_template"]
        return tpl.replace("{symbols_json}", json.dumps(self.symbols))

    def _headers(self) -> dict:
        return {self.cfg["auth_header"]: f'{self.cfg["auth_scheme"]} {self.token.get()}'.strip()}

    async def snapshots(self) -> AsyncIterator[Snapshot]:
        import websockets
        delays = backoff_delays(self.cfg.get("reconnect_min_s", 1), self.cfg.get("reconnect_max_s", 60))
        while True:
            try:
                log.info("Kết nối WS %s (token %s)", self.url, mask(self.token.get()))
                async with websockets.connect(self.url, additional_headers=self._headers(),
                                              ping_interval=self.cfg.get("ping_interval_s", 20)) as ws:
                    await ws.send(json.dumps({"action": "auth", "data": self.token.get()}))
                    try:
                        await asyncio.wait_for(ws.recv(), timeout=2)
                    except asyncio.TimeoutError:
                        pass

                    await ws.send(self._subscribe_message())
                    log.info("Đã đăng ký %d mã. Ghi dữ liệu thật vào %s (tự xoay theo ngày) ...",
                             len(self.symbols), raw_log_path())
                    self.on_status("connected", {"reconnects": self.reconnects,
                                                 "parse_errors": self.parse_errors})
                    delays = backoff_delays(self.cfg.get("reconnect_min_s", 1),
                                            self.cfg.get("reconnect_max_s", 60))
                    renew = asyncio.create_task(self._renew_token_loop(ws))

                    try:
                        async for raw in ws:
                            self.messages += 1
                            rec = self._write_raw(raw)
                            if self.raw_sink is not None:
                                self.raw_sink(rec["data"])
                            if self.messages % 10 == 0:
                                self._raw_fh.flush()
                            if self.messages == 1 or self.messages % 100 == 0:
                                log.info("Đã ghi %d gói tin thật vào %s", self.messages, self.out_path)
                            snap = self._handle(raw)
                            if snap is not None:
                                yield snap
                    finally:
                        self._close_raw()
                        renew.cancel()
                        try:
                            await renew
                        except (asyncio.CancelledError, Exception):
                            pass
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.reconnects += 1
                wait = next(delays)
                log.warning("Mất kết nối (%s: %s). Thử lại sau %.1fs", type(e).__name__, e, wait)
                self.on_status("disconnected", {"error": type(e).__name__, "retry_in": wait,
                                                "reconnects": self.reconnects,
                                                "parse_errors": self.parse_errors})
                await asyncio.sleep(wait)