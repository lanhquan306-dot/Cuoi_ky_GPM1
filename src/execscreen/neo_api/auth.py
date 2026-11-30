"""Quản lý mã truy cập JWT. Khóa chỉ đọc từ biến môi trường, không bao giờ ghi vào mã/nhật ký."""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.parse
import urllib.request
from typing import Callable, Mapping

# Làm mới sớm 12 phút trước khi hết hạn để không đứt kết nối giữa phiên.
DEFAULT_REFRESH_SKEW_S = 720
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
# Host đăng nhập/làm mới token tách khỏi host API gateway (NEO_REST_BASE_URL).
DEFAULT_AUTH_BASE = "https://external.vpbanks.com.vn"


class MissingCredentials(RuntimeError):
    pass


def mask(secret: str) -> str:
    """Che khóa khi ghi log."""
    return "***" if not secret else f"{secret[:3]}…({len(secret)} ký tự)"


class TokenProvider:
    """Cung cấp token; nếu có `refresh_fn` thì tự làm mới khi sắp hết hạn."""

    def __init__(self, env_var: str = "NEO_ACCESS_TOKEN", refresh_fn: Callable[[], str] | None = None,
                 skew_seconds: int = DEFAULT_REFRESH_SKEW_S,
                 alias_env_vars: tuple[str, ...] = ("NEO_API_KEY",)):
        self.env_var = env_var
        self.refresh_fn = refresh_fn
        self.skew = skew_seconds
        # Bản triển khai này lưu JWT đang dùng dưới NEO_API_KEY; nhận cả tên đó
        # để token có sẵn được dùng luôn thay vì kích hoạt làm mới.
        names = (env_var, *alias_env_vars)
        self._token = next((os.environ.get(n, "") for n in names if os.environ.get(n, "")), "")

    @staticmethod
    def expiry_of(token: str) -> float | None:
        """Đọc trường `exp` của JWT (không xác thực chữ ký, chỉ để biết khi nào hết hạn)."""
        try:
            payload = token.split(".")[1]
            payload += "=" * (-len(payload) % 4)
            return float(json.loads(base64.urlsafe_b64decode(payload))["exp"])
        except Exception:
            return None

    @property
    def current(self) -> str:
        return self._token

    def expires_in(self) -> float | None:
        exp = self.expiry_of(self._token) if self._token else None
        return None if exp is None else exp - time.time()

    def get(self) -> str:
        remaining = self.expires_in()
        if self.refresh_fn and (not self._token or (remaining is not None and remaining < self.skew)):
            self._token = self.refresh_fn()
        if not self._token:
            raise MissingCredentials(f"Chưa có token: đặt biến môi trường {self.env_var} (xem .env.example)")
        return self._token


def _extract_token(data: dict) -> str:
    for key in ("access_token", "token", "accessToken"):
        if data.get(key):
            return str(data[key])
    for nest in ("data", "result"):
        inner = data.get(nest)
        if isinstance(inner, dict):
            try:
                return _extract_token(inner)
            except MissingCredentials:
                pass
    raise MissingCredentials("Phản hồi /auth/token không có access_token")


def make_http_refresher(rest_cfg: dict, env: Mapping[str, str] | None = None) -> Callable[[], str]:
    """Tạo hàm làm mới token qua endpoint `/auth/token`.

    Ưu tiên refresh-token grant; nếu không có, dùng username/password. Không ghi token ra log.
    """
    env = env if env is not None else os.environ
    rc = rest_cfg or {}
    refresh_cfg = rc.get("refresh") or {}
    # Endpoint đăng nhập nằm ở host riêng (external.vpbanks.com.vn), không phải
    # gateway NEO_REST_BASE_URL — dùng sai host sẽ trả 404.
    base = (env.get(rc.get("auth_base_url_env", "NEO_AUTH_BASE_URL"), "") or DEFAULT_AUTH_BASE).rstrip("/")
    path = (rc.get("endpoints") or {}).get("token", "/auth/token")
    url = f"{base}{path}" if base else ""
    timeout = float(refresh_cfg.get("timeout_s", 10))
    as_form = str(refresh_cfg.get("token_content_type", "form")).lower() == "form"

    def _post(body: dict) -> dict:
        if not url.startswith("http"):
            raise MissingCredentials("Thiếu NEO_AUTH_BASE_URL để làm mới token")
        if as_form:
            raw = urllib.parse.urlencode(body).encode()
            headers = {"Content-Type": "application/x-www-form-urlencoded"}
        else:
            raw = json.dumps(body).encode()
            headers = {"Content-Type": "application/json"}
        headers["User-Agent"] = BROWSER_UA
        req = urllib.request.Request(url, data=raw, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def refresh() -> str:
        client_id = env.get(refresh_cfg.get("client_id_env", "NEO_CLIENT_ID"), "")
        refresh_token = env.get(refresh_cfg.get("refresh_token_env", "NEO_REFRESH_TOKEN"), "")
        if refresh_token:
            body = {"grant_type": "refresh_token", "refresh_token": refresh_token}
        else:
            user = env.get(refresh_cfg.get("username_env", "NEO_USERNAME"), "")
            pwd = env.get(refresh_cfg.get("password_env", "NEO_PASSWORD"), "")
            if not (user and pwd):
                raise MissingCredentials(
                    "Chưa có NEO_REFRESH_TOKEN hoặc NEO_USERNAME/NEO_PASSWORD để tự làm mới token")
            body = {"grant_type": "password", "username": user, "password": pwd}
        if client_id:
            body["client_id"] = client_id
        data = _post(body)
        new_refresh = data.get("refresh_token")
        if new_refresh and refresh_cfg.get("refresh_token_env", "NEO_REFRESH_TOKEN") in os.environ:
            os.environ[refresh_cfg.get("refresh_token_env", "NEO_REFRESH_TOKEN")] = str(new_refresh)
        return _extract_token(data)

    refresh.url = url  # để chẩn đoán/test, không chứa khóa
    return refresh
