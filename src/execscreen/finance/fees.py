"""Phí và thuế giao dịch (đơn vị bps).

Thứ tự ưu tiên khi đọc cấu hình: preset của nhà cung cấp < khối fees.* < biến môi trường
EXECSCREEN_FEE_BUY_BPS / EXECSCREEN_FEE_SELL_BPS / EXECSCREEN_FEE_SELL_TAX_BPS.
Nhờ vậy có thể dùng đúng biểu phí VPBankS hiện hành mà không phải sửa mã.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

_FEE_KEYS = ("buy_bps", "sell_bps", "sell_tax_bps")
_DEFAULTS = {"buy_bps": 15.0, "sell_bps": 15.0, "sell_tax_bps": 10.0}


@dataclass(frozen=True)
class FeeSchedule:
    buy_bps: float = 15.0
    sell_bps: float = 15.0
    sell_tax_bps: float = 10.0
    provider: str = "custom"

    @classmethod
    def from_config(cls, cfg: dict) -> "FeeSchedule":
        f = cfg.get("fees") or {}
        provider = str(f.get("provider") or "custom")
        preset = dict((f.get("presets") or {}).get(provider) or {})
        values = {**preset, **{k: f[k] for k in _FEE_KEYS if k in f}}
        for key in _FEE_KEYS:
            raw = os.environ.get(f"EXECSCREEN_FEE_{key.upper()}")
            if raw not in (None, ""):
                values[key] = raw
        kwargs = {key: float(values.get(key, _DEFAULTS[key])) for key in _FEE_KEYS}
        if any(v < 0 for v in kwargs.values()):
            raise ValueError("Phí/thuế không được âm")
        return cls(**kwargs, provider=provider)

    @property
    def round_trip_bps(self) -> float:
        return self.buy_bps + self.sell_bps + self.sell_tax_bps
