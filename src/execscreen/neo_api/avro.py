"""Giải mã gói tin nhị phân (Avro) của kênh WebSocket NEO thành trường chuẩn.

Dùng chung cho cả thu thập trực tiếp (`stream.NeoStreamClient`) lẫn script giải mã
lại file thô (`scripts/decode_ws_to_db.py`) để hai đường đi cho cùng một kết quả.
"""
from __future__ import annotations

import struct


class AvroReader:
    def __init__(self, buf: bytes):
        self.buf = buf
        self.pos = 0

    def read_varint(self) -> int:
        shift = 0
        res = 0
        while True:
            b = self.buf[self.pos]
            self.pos += 1
            res |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        return (res >> 1) ^ -(res & 1)

    def read_str(self) -> str:
        n = self.read_varint()
        s = self.buf[self.pos : self.pos + n].decode("utf-8", errors="replace")
        self.pos += n
        return s

    def read_f32(self) -> float:
        v = struct.unpack_from("<f", self.buf, self.pos)[0]
        self.pos += 4
        return v

    def read_f64(self) -> float:
        v = struct.unpack_from("<d", self.buf, self.pos)[0]
        self.pos += 8
        return v

    def opt(self, kind: str):
        idx = self.read_varint()
        if idx == 0:
            return None
        if kind == "f32":
            return self.read_f32()
        if kind == "f64":
            return self.read_f64()
        if kind == "str":
            return self.read_str()
        if kind == "long":
            return self.read_varint()
        if kind == "ref":
            # Trường ref dùng union [null, float, double]
            return self.read_f32() if idx == 1 else self.read_f64()
        raise ValueError(kind)


def to_float(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(v)
    except ValueError:
        return None


def decode_packet(raw: bytes) -> dict:
    """Giải mã một gói tin nhị phân; trả về dict gồm `symbol` và các trường chuẩn."""
    r = AvroReader(raw)
    r.pos = 1  # bỏ byte header 0x03
    sym = r.read_str()
    ceiling = r.opt("f64")
    floor = r.opt("f32")
    ref = r.opt("ref")
    bid3_p, bid3_v = r.opt("f32"), r.opt("f32")
    bid2_p, bid2_v = r.opt("f32"), r.opt("f32")
    bid1_p, bid1_v = to_float(r.opt("str")), r.opt("f32")
    last = r.opt("f32")
    _last_v = r.opt("f32")
    _chg = r.opt("f32")
    _chg_pct = r.opt("f32")
    ask1_p, ask1_v = to_float(r.opt("str")), r.opt("f32")
    ask2_p, ask2_v = r.opt("f32"), r.opt("f32")
    ask3_p, ask3_v = r.opt("f32"), r.opt("f32")
    cum_vol = r.opt("long")
    cum_val = r.opt("f64")
    _avg_p = r.opt("f64")
    open_p = r.opt("f32")
    high_p = r.opt("f32")
    low_p = r.opt("f32")
    fbuy_vol = r.opt("f64")
    fsell_vol = r.opt("f64")
    room_cur = r.opt("long")
    room_total = r.opt("long")
    _u1 = r.opt("f64")
    _u2 = r.opt("f64")
    fbuy_val = r.opt("f64")
    fsell_val = r.opt("f64")

    return {
        "symbol": sym,
        "ref": ref, "ceiling": ceiling, "floor": floor,
        "last": last, "open": open_p, "high": high_p, "low": low_p,
        "cum_volume": cum_vol, "cum_value": cum_val,
        "bid1_p": bid1_p, "bid1_v": bid1_v,
        "bid2_p": bid2_p, "bid2_v": bid2_v,
        "bid3_p": bid3_p, "bid3_v": bid3_v,
        "ask1_p": ask1_p, "ask1_v": ask1_v,
        "ask2_p": ask2_p, "ask2_v": ask2_v,
        "ask3_p": ask3_p, "ask3_v": ask3_v,
        "fbuy_vol": fbuy_vol, "fsell_vol": fsell_vol,
        "fbuy_val": fbuy_val, "fsell_val": fsell_val,
        "room_cur": room_cur, "room_total": room_total,
    }
