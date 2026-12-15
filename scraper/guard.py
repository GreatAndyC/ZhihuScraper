"""Stop a scrape when the platform blocks or the response is unusable.

This module records the stop and classifies responses. It does not retry,
switch interfaces, or try to get around a block.
"""

import json
import os
import random
from datetime import datetime
from typing import Optional

REASON_CAPTCHA = "captcha"
REASON_SECURITY = "security_verification"
REASON_RATE_LIMITED = "rate_limited"
REASON_HTTP_CLIENT = "http_client_error"
REASON_HTTP_SERVER = "http_server_error"
REASON_PAGE_ANOMALY = "page_anomaly"

_REASON_MESSAGES = {
    REASON_CAPTCHA: "遇到验证码，已停止抓取并关闭浏览器，不会切换其他接口重试",
    REASON_SECURITY: "遇到安全验证，已停止抓取并关闭浏览器，不会切换其他接口重试",
    REASON_RATE_LIMITED: "遇到限流，已停止抓取并关闭浏览器，不会切换其他接口重试",
    REASON_HTTP_CLIENT: "遇到 HTTP 4xx，已停止抓取并关闭浏览器，不会切换其他接口重试",
    REASON_HTTP_SERVER: "遇到 HTTP 5xx，已停止抓取并关闭浏览器，不会切换其他接口重试",
    REASON_PAGE_ANOMALY: "遇到页面异常，已停止抓取并关闭浏览器，不会切换其他接口重试",
}

_FORBIDDEN_POSITION_KEYS = {
    "cookie",
    "cookies",
    "authorization",
    "set-cookie",
    "headers",
    "header",
}


class ScrapeStopped(Exception):
    """Raised when scraping must stop instead of trying another path."""

    def __init__(
        self,
        reason: str,
        message: str,
        position: Optional[dict] = None,
        status_code: Optional[int] = None,
        log_path: str = "",
    ):
        self.reason = reason
        self.message = message
        self.position = position or {}
        self.status_code = status_code
        self.log_path = log_path
        super().__init__(self._format())

    def _format(self) -> str:
        details = []
        if self.status_code:
            details.append(f"HTTP {self.status_code}")
        for key, value in self.position.items():
            if value is None or value == "":
                continue
            details.append(f"{key}={value}")
        suffix = f"（{'，'.join(details)}）" if details else ""
        return f"{self.message}{suffix}"


class ResponseView:
    def __init__(self, status_code: Optional[int], text: str = ""):
        self.status_code = status_code
        self.text = text or ""


def default_stop_message(reason: str) -> str:
    return _REASON_MESSAGES.get(reason, "抓取已停止，不会切换其他接口重试")


def sample_interval(base: float, jitter: float) -> float:
    """Return base plus a uniform random value in ``[0, jitter]``."""
    base = max(0.0, float(base))
    jitter = max(0.0, float(jitter))
    if jitter == 0:
        return base
    return base + random.uniform(0.0, jitter)


def _marker_reason(sample: str) -> Optional[str]:
    text = sample or ""
    lowered = text.lower()
    if "验证码" in text or "captcha" in lowered:
        return REASON_CAPTCHA
    if "安全验证" in text or "人机验证" in text or "安全检查" in text:
        return REASON_SECURITY
    if (
        "请求过于频繁" in text
        or "操作过于频繁" in text
        or "too many requests" in lowered
        or "rate limit" in lowered
    ):
        return REASON_RATE_LIMITED
    return None


def _looks_like_json(text: str) -> bool:
    stripped = (text or "").lstrip()
    return bool(stripped) and stripped[0] in "{["


def classify_response(
    status_code: Optional[int],
    text: str = "",
    expect_json: bool = False,
) -> Optional[str]:
    """Classify a block or anomaly. A normal JSON payload returns None."""
    sample = (text or "")[:2000]
    marker = _marker_reason(sample)
    if status_code == 429:
        return REASON_RATE_LIMITED
    if marker in {REASON_CAPTCHA, REASON_SECURITY, REASON_RATE_LIMITED} and (
        status_code != 200 or not _looks_like_json(sample)
    ):
        return marker
    if status_code is not None and 500 <= status_code < 600:
        return REASON_HTTP_SERVER
    if status_code is not None and 400 <= status_code < 500:
        return REASON_HTTP_CLIENT
    if not expect_json or status_code not in (None, 200):
        return None
    if not _looks_like_json(text or ""):
        return marker or REASON_PAGE_ANOMALY
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return REASON_PAGE_ANOMALY
    if isinstance(data, dict) and data.get("error") and "data" not in data:
        error_text = json.dumps(data.get("error"), ensure_ascii=False)[:500]
        return _marker_reason(error_text) or REASON_PAGE_ANOMALY
    return None


def classify_page_view(status_code: Optional[int], title: str = "") -> Optional[str]:
    """Classify a document navigation using status and title only."""
    title = title or ""
    lowered = title.lower()
    if "验证码" in title or "captcha" in lowered:
        return REASON_CAPTCHA
    if "安全验证" in title or "人机验证" in title:
        return REASON_SECURITY
    if status_code == 429 or "请求过于频繁" in title or "操作过于频繁" in title:
        return REASON_RATE_LIMITED
    if status_code is not None and 500 <= status_code < 600:
        return REASON_HTTP_SERVER
    if status_code is not None and 400 <= status_code < 500:
        return REASON_HTTP_CLIENT
    if any(token in title for token in ("出错了", "页面不存在", "系统繁忙")):
        return REASON_PAGE_ANOMALY
    return None


def clean_position(position: Optional[dict]) -> dict:
    cleaned = {}
    for key, value in (position or {}).items():
        if str(key).lower() in _FORBIDDEN_POSITION_KEYS:
            continue
        if isinstance(value, str) and len(value) > 300:
            continue
        if value is None:
            continue
        cleaned[str(key)] = value
    return cleaned


def record_stop(
    reason: str,
    message: str,
    position: Optional[dict] = None,
    status_code: Optional[int] = None,
    log_path: str = "",
) -> str:
    """Append one JSON line with the stop reason and last position."""
    if not log_path:
        raise ValueError("stop log path is required")
    entry = {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "reason": reason,
        "message": message,
        "status_code": status_code,
        "position": clean_position(position),
    }
    directory = os.path.dirname(os.path.abspath(log_path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
    return log_path
