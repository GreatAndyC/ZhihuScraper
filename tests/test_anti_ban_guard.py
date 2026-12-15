import json

import pytest

from config import request_interval
from gui import _create_task
from main import build_parser
from scraper.base import BaseScraper
from scraper.feed import FeedScraper
from scraper.guard import ScrapeStopped, classify_page_view, classify_response
from scraper.question import QuestionScraper
from scraper.user import UserScraper
from models import Activity


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        if isinstance(payload, str):
            self.text = payload
            self._json = None
        else:
            self.text = json.dumps(payload, ensure_ascii=False)
            self._json = payload

    def json(self):
        if self._json is None:
            raise ValueError("not json")
        return self._json


def _answer(item_id):
    return {
        "id": str(item_id),
        "author": {"name": "作者", "url_token": "author"},
        "content": "<p>正文</p>",
        "voteup_count": 1,
        "comment_count": 0,
        "created_time": 1710000000,
        "updated_time": 1710000000,
    }


def _question_detail(answer_count=40):
    return {
        "title": "测试问题",
        "detail": "<p>描述</p>",
        "answer_count": answer_count,
        "comment_count": 0,
        "follower_count": 0,
        "created": 1710000000,
        "updated_time": 1710000000,
    }


def test_classify_block_and_leave_normal_json_alone():
    assert classify_response(429, "", expect_json=True) == "rate_limited"
    assert classify_response(403, "forbidden", expect_json=True) == "http_client_error"
    assert classify_response(503, "unavailable", expect_json=True) == "http_server_error"
    assert classify_response(403, "<html>安全验证</html>", expect_json=True) == "security_verification"
    assert classify_response(403, "请输入验证码", expect_json=True) == "captcha"
    assert classify_response(200, "<html>出错了</html>", expect_json=True) == "page_anomaly"
    assert classify_response(200, json.dumps({"error": {"message": "请求过于频繁"}}), expect_json=True) == "rate_limited"
    normal = json.dumps({"data": [{"content": "讨论验证码并不是拦截页"}]})
    assert classify_response(200, normal, expect_json=True) is None
    assert classify_page_view(200, "安全验证 - 知乎") == "security_verification"
    assert classify_page_view(500, "知乎") == "http_server_error"
    assert classify_page_view(200, "一个正常标题 - 知乎") is None


def test_http_429_and_5xx_are_not_retried(monkeypatch, tmp_path):
    scraper = BaseScraper(cookie="", stop_log_path=str(tmp_path / "stop.log"))
    retry = scraper.session.get_adapter("https://").max_retries
    assert 429 not in set(retry.status_forcelist)
    assert not any(code >= 500 for code in retry.status_forcelist)
    assert retry.status == 0

    calls = []

    def fake_request(*args, **kwargs):
        calls.append(kwargs.get("url") or args)
        return FakeResponse(429, "too many requests")

    monkeypatch.setattr(scraper, "_delay", lambda: None)
    monkeypatch.setattr(scraper.session, "request", fake_request)
    browser = type("Browser", (), {"closed": False, "close": lambda self: setattr(self, "closed", True)})()
    scraper._playwright_browser = browser

    with pytest.raises(ScrapeStopped) as exc:
        scraper.get("https://www.zhihu.com/api/v4/questions/1")

    assert len(calls) == 1
    assert exc.value.reason == "rate_limited"
    assert browser.closed is True
    assert scraper._playwright_browser is None


def test_request_interval_env_is_base_plus_jitter(monkeypatch):
    monkeypatch.setenv("REQUEST_INTERVAL_BASE", "2.5")
    monkeypatch.setenv("REQUEST_INTERVAL_JITTER", "0.5")
    sampled = []

    def fake_uniform(low, high):
        sampled.append((low, high))
        return 0.2

    monkeypatch.setattr("scraper.guard.random.uniform", fake_uniform)
    slept = []
    monkeypatch.setattr("scraper.base.time.sleep", slept.append)
    scraper = BaseScraper(cookie="")
    scraper._delay()

    assert request_interval("standard") == (2.5, 0.5)
    assert sampled == [(0.0, 0.5)]
    assert slept == [2.7]


def test_legacy_min_max_becomes_base_plus_jitter(monkeypatch):
    monkeypatch.delenv("REQUEST_INTERVAL_BASE", raising=False)
    monkeypatch.delenv("REQUEST_INTERVAL_JITTER", raising=False)
    monkeypatch.setenv("REQUEST_DELAY_MIN", "4")
    monkeypatch.setenv("REQUEST_DELAY_MAX", "7")
    monkeypatch.setattr("scraper.guard.random.uniform", lambda low, high: 1)
    slept = []
    monkeypatch.setattr("scraper.base.time.sleep", slept.append)

    BaseScraper(cookie="")._delay()

    assert slept == [5]


def test_negative_interval_is_rejected(monkeypatch):
    monkeypatch.setenv("REQUEST_INTERVAL_JITTER", "-0.1")
    with pytest.raises(ValueError):
        request_interval("standard")


def test_question_403_stops_without_switching_interface(monkeypatch, tmp_path):
    scraper = QuestionScraper(cookie="cookie=secret", stop_log_path=str(tmp_path / "stop.log"))

    def fake_get(url, **kwargs):
        return FakeResponse(403, "forbidden")

    def fail_browser(*args, **kwargs):
        raise AssertionError("should not open another interface")

    monkeypatch.setattr(scraper, "get", fake_get)
    monkeypatch.setattr(scraper, "_fetch_question_via_playwright_api", fail_browser)
    monkeypatch.setattr(scraper, "_fetch_question_via_playwright", fail_browser)
    monkeypatch.setattr(scraper, "_launch_browser", fail_browser)

    with pytest.raises(ScrapeStopped) as exc:
        scraper.fetch_all("q-403")

    record = json.loads((tmp_path / "stop.log").read_text(encoding="utf-8").strip())
    assert exc.value.reason == "http_client_error"
    assert record["reason"] == "http_client_error"
    assert record["status_code"] == 403
    assert record["position"]["question_id"] == "q-403"
    assert record["position"]["interface"] == "api"
    assert "secret" not in json.dumps(record)


def test_question_incomplete_api_result_does_not_switch_interface(monkeypatch, tmp_path):
    scraper = QuestionScraper(cookie="", stop_log_path=str(tmp_path / "stop.log"))
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        if "/answers" in url:
            return FakeResponse(200, {"data": [_answer(1)], "paging": {"is_end": True}})
        return FakeResponse(200, _question_detail(10))

    monkeypatch.setattr(scraper, "get", fake_get)
    monkeypatch.setattr(scraper, "_launch_browser", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("browser")))

    question = scraper.fetch_all("q-partial")

    assert question is not None
    assert question.title == "测试问题"
    assert len(question.answers) == 1
    assert question.answer_count == 10
    assert len(calls) == 2
    assert not (tmp_path / "stop.log").exists()


def test_question_trial_stops_after_small_batch(monkeypatch, tmp_path):
    scraper = QuestionScraper(cookie="", stop_log_path=str(tmp_path / "stop.log"))
    answer_calls = []

    def fake_get(url, **kwargs):
        if "/answers" in url:
            answer_calls.append(kwargs.get("params"))
            return FakeResponse(
                200,
                {
                    "data": [_answer(index) for index in range(1, 21)],
                    "paging": {"is_end": False, "next": "https://www.zhihu.com/api/v4/questions/q/answers?offset=20"},
                },
            )
        return FakeResponse(200, _question_detail(100))

    monkeypatch.setattr(scraper, "get", fake_get)
    question = scraper.fetch_all("q-trial", trial=True, trial_limit=5)

    assert len(answer_calls) == 1
    assert question is not None
    assert [answer.id for answer in question.answers] == ["1", "2", "3", "4", "5"]


def test_question_non_json_page_is_anomaly(monkeypatch, tmp_path):
    scraper = QuestionScraper(cookie="", stop_log_path=str(tmp_path / "stop.log"))
    monkeypatch.setattr(scraper, "get", lambda url, **kwargs: FakeResponse(200, "<html><title>出错了</title></html>"))

    with pytest.raises(ScrapeStopped) as exc:
        scraper.fetch_all("q-html")

    assert exc.value.reason == "page_anomaly"
    record = json.loads((tmp_path / "stop.log").read_text(encoding="utf-8").strip())
    assert record["position"]["content_type"] == "question"
    assert "<html>" not in (tmp_path / "stop.log").read_text(encoding="utf-8")


def test_user_profile_403_does_not_scrape_dom(monkeypatch, tmp_path):
    scraper = UserScraper(cookie="", stop_log_path=str(tmp_path / "stop.log"))

    class Page:
        def locator(self, selector):
            raise AssertionError("page scraping is not a fallback")

    monkeypatch.setattr(
        scraper,
        "_browser_fetch_json",
        lambda page, path, params=None: {"status": 403, "data": None, "text": "forbidden"},
    )

    with pytest.raises(ScrapeStopped) as exc:
        scraper._fetch_profile(Page(), "someone")

    assert exc.value.reason == "http_client_error"
    assert exc.value.position["user_id"] == "someone"
    assert exc.value.position["content_type"] == "profile"


def test_user_trial_keeps_one_page_and_one_detail(monkeypatch, tmp_path):
    scraper = UserScraper(cookie="", stop_log_path=str(tmp_path / "stop.log"))
    offsets = []

    def fake_fetch(page, path, params=None):
        offsets.append(params.get("offset"))
        items = []
        for index in range(20):
            items.append(
                {
                    "id": f"a{index}",
                    "question": {"id": "q", "title": "问题"},
                    "content": "<p>正文</p>",
                    "voteup_count": 1,
                    "comment_count": 0,
                    "created_time": 1710000000,
                }
            )
        payload = {"data": items, "paging": {"is_end": False, "totals": 100}}
        return {"status": 200, "data": payload, "text": json.dumps({"ok": True})}

    monkeypatch.setattr(scraper, "_browser_fetch_json", fake_fetch)
    activities = scraper._fetch_content_type(
        page=None,
        user_id="someone",
        content_type="answer",
        content_mode="text",
        can_continue=lambda: True,
        trial=True,
        trial_limit=4,
    )
    assert offsets == [0]
    assert [item.id for item in activities] == ["a0", "a1", "a2", "a3"]

    detail_calls = []

    def fake_detail(page, path, params=None):
        detail_calls.append(path)
        return {
            "status": 200,
            "data": {"content": "<p>详情</p>", "question": {"id": "q", "title": "问题"}},
            "text": json.dumps({"content": "ok"}),
        }

    monkeypatch.setattr(scraper, "_browser_fetch_json", fake_detail)
    enriched = scraper._enrich_activities(
        page=None,
        activities=[
            Activity(id="a0", type="answer", title="问题", target_id="q"),
            Activity(id="a1", type="answer", title="问题", target_id="q"),
            Activity(id="a2", type="answer", title="问题", target_id="q"),
        ],
        can_continue=lambda: True,
        trial=True,
    )
    assert detail_calls == ["/api/v4/answers/a0"]
    assert len(enriched) == 3
    assert "<p>详情</p>" in enriched[0].content_html
    assert enriched[1].content_html == ""


def test_feed_stops_on_server_error_and_trial_limits_the_request(monkeypatch, tmp_path):
    scraper = FeedScraper(cookie="", stop_log_path=str(tmp_path / "stop.log"))

    def fake_get(url, **kwargs):
        if kwargs["params"]["limit"] == 3:
            return FakeResponse(200, {"data": [{"id": index} for index in range(3)]})
        return FakeResponse(500, "bad gateway")

    monkeypatch.setattr(scraper, "get", fake_get)

    with pytest.raises(ScrapeStopped) as exc:
        scraper.fetch_hot_list(limit=20)

    assert exc.value.reason == "http_server_error"
    record = json.loads((tmp_path / "stop.log").read_text(encoding="utf-8").strip())
    assert record["position"]["content_type"] == "hot-list"
    assert record["position"]["page"] == 0

    items = scraper.fetch_hot_list(limit=50, trial=True, trial_limit=3)
    assert items == [{"id": 0}, {"id": 1}, {"id": 2}]


def test_cli_exposes_trial_mode():
    parser = build_parser()
    question = parser.parse_args(["question", "123", "--trial", "--trial-limit", "4"])
    assert question.trial is True
    assert question.trial_limit == 4
    user = parser.parse_args(["user", "abc", "--trial"])
    assert user.command == "user"
    assert user.trial is True
    hot = parser.parse_args(["hot-list", "--limit", "8", "--trial-limit", "2"])
    assert hot.trial_limit == 2
    recommend = parser.parse_args(["recommend", "--trial"])
    assert recommend.trial is True


def test_gui_task_keeps_trial_flag(monkeypatch):
    monkeypatch.setattr("gui._resolve_question_title", lambda question_id: "")
    task = _create_task("question", "123", "text", "", "standard", "dir", "none", False, True)
    assert task["trial"] is True
    assert task["estimated_seconds"] <= 45
    plain = _create_task("question", "123", "text", "", "standard", "dir", "none", False, False)
    assert plain["trial"] is False
