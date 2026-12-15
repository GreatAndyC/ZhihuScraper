import requests
import random
import time
import logging
import os
import shutil
from typing import Optional, Dict, Any, Callable
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from config import (
    COOKIE,
    MAX_RETRIES,
    REQUEST_TIMEOUT,
    browser_interval,
    request_interval,
    scrape_stop_log_path,
    trial_batch_size,
)
from .guard import (
    ResponseView,
    ScrapeStopped,
    classify_page_view,
    classify_response,
    default_stop_message,
    record_stop,
    sample_interval,
)

logger = logging.getLogger(__name__)

USER_AGENTS = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
]


class BaseScraper:
    def __init__(
        self,
        cookie: Optional[str] = None,
        conservative_mode: bool = False,
        fast_mode: bool = False,
        stop_log_path: Optional[str] = None,
    ):
        self.cookie = cookie if cookie is not None else os.getenv("ZHIHU_COOKIE", "") or COOKIE
        self.conservative_mode = conservative_mode
        # 保守模式优先，避免调用方误传两个互斥策略时意外加速请求。
        self.fast_mode = bool(fast_mode) and not self.conservative_mode
        self.stop_log_path = stop_log_path or scrape_stop_log_path()
        self._position: Dict[str, Any] = {}
        self.session = self._create_session()
        self._playwright_browser = None

    def _create_session(self) -> requests.Session:
        session = requests.Session()
        # HTTP 429 和 5xx 表示限流或服务端拒绝，立即停止，不在传输层重试。
        # 连接和读取失败仍可重试，那些不是页面拦截。
        retry = Retry(
            total=MAX_RETRIES,
            connect=MAX_RETRIES,
            read=MAX_RETRIES,
            status=0,
            backoff_factor=0.5,
            status_forcelist=(),
            allowed_methods=frozenset(["GET", "POST"]),
            respect_retry_after_header=False,
        )
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        return session

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        active_cookie = self.cookie or os.getenv("ZHIHU_COOKIE", "")
        headers = {
            "User-Agent": random.choice(USER_AGENTS),
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": "https://www.zhihu.com/",
            "Origin": "https://www.zhihu.com",
        }
        if active_cookie:
            headers["Cookie"] = active_cookie
        if extra:
            headers.update(extra)
        return headers

    def _cookie_dicts(self) -> list[dict]:
        cookies = []
        active_cookie = self.cookie or os.getenv("ZHIHU_COOKIE", "")
        for part in active_cookie.split(";"):
            part = part.strip()
            if "=" not in part or not part:
                continue
            name, value = part.split("=", 1)
            cookies.append(
                {
                    "name": name.strip(),
                    "value": value.strip(),
                    "domain": ".zhihu.com",
                    "path": "/",
                }
            )
        return cookies

    def _playwright_launch_args(self) -> dict:
        return {"args": ["--no-sandbox"]}

    def _available_browser_channels(self) -> list[tuple[str, str]]:
        launchers = []
        chrome_paths = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            shutil.which("google-chrome"),
            shutil.which("google-chrome-stable"),
            shutil.which("chrome"),
        ]
        if any(path for path in chrome_paths if path):
            launchers.append(("系统 Chrome", "chrome"))

        edge_paths = [
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            shutil.which("microsoft-edge"),
            shutil.which("microsoft-edge-stable"),
            shutil.which("msedge"),
        ]
        if any(path for path in edge_paths if path):
            launchers.append(("系统 Edge", "msedge"))

        return launchers

    def _launch_browser(self, playwright):
        errors = []
        available = self._available_browser_channels()
        if not available:
            raise RuntimeError("未检测到可用的系统 Chrome 或 Edge，请先安装其中一个浏览器")
        for label, channel in available:
            try:
                browser = playwright.chromium.launch(channel=channel, **self._playwright_launch_args())
                logger.info(f"已启动浏览器: {label}")
                return browser
            except Exception as exc:
                errors.append(f"{label}: {exc}")
        raise RuntimeError("无法启动系统浏览器，请确认已安装且可正常打开 Chrome/Edge；" + "；".join(errors))

    def _launch_persistent_context(self, playwright, user_data_dir: str, headless: bool = False):
        errors = []
        available = self._available_browser_channels()
        if not available:
            raise RuntimeError("未检测到可用的系统 Chrome 或 Edge，请先安装其中一个浏览器")
        for label, channel in available:
            try:
                context = playwright.chromium.launch_persistent_context(
                    user_data_dir,
                    headless=headless,
                    viewport=None,
                    channel=channel,
                    **self._playwright_launch_args(),
                )
                logger.info(f"已启动持久化浏览器上下文: {label}")
                return context
            except Exception as exc:
                errors.append(f"{label}: {exc}")
        raise RuntimeError("无法启动可见浏览器登录窗口，请确认已安装且可正常打开 Chrome/Edge；" + "；".join(errors))

    def _active_profile(self) -> str:
        if self.conservative_mode:
            return "conservative"
        if self.fast_mode:
            return "fast"
        return "standard"

    def _delay(self):
        base, jitter = request_interval(self._active_profile())
        time.sleep(sample_interval(base, jitter))

    def _browser_delay(self):
        base, jitter = browser_interval(self._active_profile())
        time.sleep(sample_interval(base, jitter))

    def note_position(self, **fields) -> Dict[str, Any]:
        for key, value in fields.items():
            if value is not None:
                self._position[key] = value
        return dict(self._position)

    @property
    def position(self) -> Dict[str, Any]:
        return dict(self._position)

    def resolve_trial_limit(self, trial: bool, trial_limit: Optional[int]) -> int:
        if not trial and trial_limit is None:
            return 0
        size = trial_batch_size() if trial_limit is None else int(trial_limit)
        if size < 1:
            raise ValueError("trial limit must be greater than or equal to 1")
        return size

    def stop(
        self,
        reason: str,
        position: Optional[Dict[str, Any]] = None,
        status_code: Optional[int] = None,
        message: Optional[str] = None,
    ) -> None:
        position = dict(position or self.position)
        message = message or default_stop_message(reason)
        log_path = record_stop(
            reason=reason,
            message=message,
            position=position,
            status_code=status_code,
            log_path=self.stop_log_path,
        )
        logger.error(
            "抓取已停止: reason=%s status=%s position=%s log=%s",
            reason,
            status_code,
            position,
            log_path,
        )
        try:
            self.close()
        except Exception as exc:
            logger.warning("关闭浏览器时出现异常: %s", type(exc).__name__)
        raise ScrapeStopped(
            reason=reason,
            message=message,
            position=position,
            status_code=status_code,
            log_path=log_path,
        )

    def ensure_http_ok(self, response, position: Optional[Dict[str, Any]] = None, expect_json: bool = False) -> None:
        status = getattr(response, "status_code", None)
        try:
            text = response.text or ""
        except Exception:
            text = ""
        reason = classify_response(status, text, expect_json=expect_json)
        if reason:
            self.stop(reason, position or self.position, status_code=status)

    def ensure_browser_payload(self, result, position: Optional[Dict[str, Any]] = None) -> None:
        if not isinstance(result, dict):
            self.stop(
                "page_anomaly",
                position or self.position,
                message="浏览器接口无响应，已停止抓取，不会切换到页面抓取",
            )
        self.ensure_http_ok(
            ResponseView(result.get("status"), result.get("text") or ""),
            position or self.position,
            expect_json=True,
        )

    def read_browser_json(self, fetch, page, path: str, params: Optional[dict], position: Dict[str, Any]) -> dict:
        self.note_position(**position)
        result = fetch(page, path, params)
        self.ensure_browser_payload(result, self.position)
        return result

    def ensure_page(self, response, page, position: Optional[Dict[str, Any]] = None) -> None:
        status = getattr(response, "status", None) if response is not None else None
        try:
            title = page.title() or ""
        except Exception:
            title = ""
        reason = classify_page_view(status, title)
        if reason:
            self.stop(reason, position or self.position, status_code=status)

    def _request(
        self, method: str, url: str, **kwargs
    ) -> requests.Response:
        self._delay()
        extra_headers = kwargs.pop("headers", None)
        timeout = kwargs.pop("timeout", REQUEST_TIMEOUT)
        headers = self._headers(extra_headers)
        logger.info(f"{method} {url}")
        response = self.session.request(method, url, headers=headers, timeout=timeout, **kwargs)
        self.ensure_http_ok(response, self.position, expect_json=False)
        return response

    def get(self, url: str, **kwargs) -> requests.Response:
        return self._request("GET", url, **kwargs)

    def post(self, url: str, **kwargs) -> requests.Response:
        return self._request("POST", url, **kwargs)

    def get_with_playwright(self, url: str, selector: str = "h1", timeout: int = 10000) -> Optional[str]:
        """Open one page. A block or error status stops the scrape instead of trying another path."""
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            logger.warning("Playwright 未安装，无法打开页面")
            return None

        if self._playwright_browser is None:
            self._playwright_browser = self._launch_browser(sync_playwright().start())

        context = self._playwright_browser.contexts[0] if self._playwright_browser.contexts else self._playwright_browser.new_context(
            user_agent=random.choice(USER_AGENTS)
        )
        page = context.new_page()
        try:
            self.note_position(interface="page", url=url)
            resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout)
            self.ensure_page(resp, page, self.position)
            if resp and resp.status == 200:
                page.wait_for_selector(selector, timeout=timeout)
                return page.content()
            self.stop("page_anomaly", self.position, status_code=getattr(resp, "status", None))
        except ScrapeStopped:
            raise
        finally:
            try:
                page.close()
            except Exception:
                pass
        return None

    def close(self):
        if self._playwright_browser:
            self._playwright_browser.close()
            self._playwright_browser = None
