import os
from dotenv import load_dotenv

load_dotenv()
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# 知乎 Cookie（可选，不提供则使用公开接口）
COOKIE = os.getenv("ZHIHU_COOKIE", "")

# 旧版请求间隔（秒）。未设置对应的 BASE/JITTER 时，
# 实际等待 = MIN + random(0, MAX - MIN)。
REQUEST_DELAY_MIN = float(os.getenv("REQUEST_DELAY_MIN", "1"))
REQUEST_DELAY_MAX = float(os.getenv("REQUEST_DELAY_MAX", "2"))

# 快速模式请求间隔（更快，但更容易遇到限流或返回不完整）
FAST_REQUEST_DELAY_MIN = float(os.getenv("FAST_REQUEST_DELAY_MIN", "0.5"))
FAST_REQUEST_DELAY_MAX = float(os.getenv("FAST_REQUEST_DELAY_MAX", "1.0"))

# 浏览器接口请求间隔（秒）
BROWSER_DELAY_MIN = float(os.getenv("BROWSER_DELAY_MIN", "0.4"))
BROWSER_DELAY_MAX = float(os.getenv("BROWSER_DELAY_MAX", "0.8"))

# 快速模式下的浏览器接口请求间隔
FAST_BROWSER_DELAY_MIN = float(os.getenv("FAST_BROWSER_DELAY_MIN", "0.2"))
FAST_BROWSER_DELAY_MAX = float(os.getenv("FAST_BROWSER_DELAY_MAX", "0.4"))

# 保守模式下的请求间隔（秒）
CONSERVATIVE_REQUEST_DELAY_MIN = float(os.getenv("CONSERVATIVE_REQUEST_DELAY_MIN", "2.0"))
CONSERVATIVE_REQUEST_DELAY_MAX = float(os.getenv("CONSERVATIVE_REQUEST_DELAY_MAX", "4.0"))
CONSERVATIVE_BROWSER_DELAY_MIN = float(os.getenv("CONSERVATIVE_BROWSER_DELAY_MIN", "1.2"))
CONSERVATIVE_BROWSER_DELAY_MAX = float(os.getenv("CONSERVATIVE_BROWSER_DELAY_MAX", "2.4"))


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return float(default)
    return float(raw)


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return int(default)
    return int(raw)


def _interval_pair(base_env: str, jitter_env: str, legacy_min: float, legacy_max: float) -> tuple[float, float]:
    """Resolve delay as base + random(0, jitter).

    Explicit ``*_INTERVAL_BASE`` / ``*_INTERVAL_JITTER`` values win. Otherwise
    base is the legacy minimum and jitter is the gap up to the legacy maximum.
    """
    base = _env_float(base_env, legacy_min)
    jitter = _env_float(jitter_env, max(0.0, legacy_max - legacy_min))
    if base < 0 or jitter < 0:
        raise ValueError(f"{base_env} and {jitter_env} must be greater than or equal to 0")
    return base, jitter


def request_interval(profile: str = "standard") -> tuple[float, float]:
    if profile == "conservative":
        return _interval_pair(
            "CONSERVATIVE_REQUEST_INTERVAL_BASE",
            "CONSERVATIVE_REQUEST_INTERVAL_JITTER",
            _env_float("CONSERVATIVE_REQUEST_DELAY_MIN", CONSERVATIVE_REQUEST_DELAY_MIN),
            _env_float("CONSERVATIVE_REQUEST_DELAY_MAX", CONSERVATIVE_REQUEST_DELAY_MAX),
        )
    if profile == "fast":
        return _interval_pair(
            "FAST_REQUEST_INTERVAL_BASE",
            "FAST_REQUEST_INTERVAL_JITTER",
            _env_float("FAST_REQUEST_DELAY_MIN", FAST_REQUEST_DELAY_MIN),
            _env_float("FAST_REQUEST_DELAY_MAX", FAST_REQUEST_DELAY_MAX),
        )
    return _interval_pair(
        "REQUEST_INTERVAL_BASE",
        "REQUEST_INTERVAL_JITTER",
        _env_float("REQUEST_DELAY_MIN", REQUEST_DELAY_MIN),
        _env_float("REQUEST_DELAY_MAX", REQUEST_DELAY_MAX),
    )


def browser_interval(profile: str = "standard") -> tuple[float, float]:
    if profile == "conservative":
        return _interval_pair(
            "CONSERVATIVE_BROWSER_INTERVAL_BASE",
            "CONSERVATIVE_BROWSER_INTERVAL_JITTER",
            _env_float("CONSERVATIVE_BROWSER_DELAY_MIN", CONSERVATIVE_BROWSER_DELAY_MIN),
            _env_float("CONSERVATIVE_BROWSER_DELAY_MAX", CONSERVATIVE_BROWSER_DELAY_MAX),
        )
    if profile == "fast":
        return _interval_pair(
            "FAST_BROWSER_INTERVAL_BASE",
            "FAST_BROWSER_INTERVAL_JITTER",
            _env_float("FAST_BROWSER_DELAY_MIN", FAST_BROWSER_DELAY_MIN),
            _env_float("FAST_BROWSER_DELAY_MAX", FAST_BROWSER_DELAY_MAX),
        )
    return _interval_pair(
        "BROWSER_INTERVAL_BASE",
        "BROWSER_INTERVAL_JITTER",
        _env_float("BROWSER_DELAY_MIN", BROWSER_DELAY_MIN),
        _env_float("BROWSER_DELAY_MAX", BROWSER_DELAY_MAX),
    )


def trial_batch_size() -> int:
    value = _env_int("TRIAL_BATCH_SIZE", 5)
    if value < 1:
        raise ValueError("TRIAL_BATCH_SIZE must be greater than or equal to 1")
    return value


def scrape_stop_log_path() -> str:
    raw = os.getenv("SCRAPE_STOP_LOG", "").strip()
    if raw:
        return raw
    return os.path.join(OUTPUT_DIR, "scrape-stop.log")

# 导出 HTML 时图片下载间隔（秒）
ASSET_DOWNLOAD_DELAY_MIN = float(os.getenv("ASSET_DOWNLOAD_DELAY_MIN", "0.15"))
ASSET_DOWNLOAD_DELAY_MAX = float(os.getenv("ASSET_DOWNLOAD_DELAY_MAX", "0.35"))
CONSERVATIVE_ASSET_DOWNLOAD_DELAY_MIN = float(os.getenv("CONSERVATIVE_ASSET_DOWNLOAD_DELAY_MIN", "0.6"))
CONSERVATIVE_ASSET_DOWNLOAD_DELAY_MAX = float(os.getenv("CONSERVATIVE_ASSET_DOWNLOAD_DELAY_MAX", "1.2"))

# 失败重试次数
MAX_RETRIES = 3

# 单次请求超时（秒）
REQUEST_TIMEOUT = float(os.getenv("REQUEST_TIMEOUT", "30"))

# 问题回答分批保存大小
QUESTION_BATCH_SIZE = int(os.getenv("QUESTION_BATCH_SIZE", "50"))

# 输出目录
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
