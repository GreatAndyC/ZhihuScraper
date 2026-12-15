from pathlib import Path

from gui import _is_within_directory, _output_web_path
from scraper.base import BaseScraper


def _clear_interval_overrides(monkeypatch):
    for name in (
        "REQUEST_INTERVAL_BASE",
        "REQUEST_INTERVAL_JITTER",
        "FAST_REQUEST_INTERVAL_BASE",
        "FAST_REQUEST_INTERVAL_JITTER",
        "CONSERVATIVE_REQUEST_INTERVAL_BASE",
        "CONSERVATIVE_REQUEST_INTERVAL_JITTER",
        "BROWSER_INTERVAL_BASE",
        "BROWSER_INTERVAL_JITTER",
        "FAST_BROWSER_INTERVAL_BASE",
        "FAST_BROWSER_INTERVAL_JITTER",
        "CONSERVATIVE_BROWSER_INTERVAL_BASE",
        "CONSERVATIVE_BROWSER_INTERVAL_JITTER",
    ):
        monkeypatch.delenv(name, raising=False)


def test_fast_scraper_profile_uses_fast_base_plus_jitter(monkeypatch):
    _clear_interval_overrides(monkeypatch)
    monkeypatch.setenv("FAST_REQUEST_DELAY_MIN", "0.5")
    monkeypatch.setenv("FAST_REQUEST_DELAY_MAX", "1.0")
    monkeypatch.setenv("FAST_BROWSER_DELAY_MIN", "0.2")
    monkeypatch.setenv("FAST_BROWSER_DELAY_MAX", "0.4")
    sampled = []

    monkeypatch.setattr(
        "scraper.guard.random.uniform",
        lambda low, high: sampled.append((low, high)) or 0,
    )
    slept = []
    monkeypatch.setattr("scraper.base.time.sleep", slept.append)

    scraper = BaseScraper(cookie="", fast_mode=True)
    scraper._delay()
    scraper._browser_delay()

    assert sampled == [(0.0, 0.5), (0.0, 0.2)]
    assert slept == [0.5, 0.2]


def test_conservative_profile_takes_precedence_over_fast(monkeypatch):
    _clear_interval_overrides(monkeypatch)
    monkeypatch.setenv("CONSERVATIVE_REQUEST_DELAY_MIN", "2.0")
    monkeypatch.setenv("CONSERVATIVE_REQUEST_DELAY_MAX", "4.0")
    monkeypatch.setenv("CONSERVATIVE_BROWSER_DELAY_MIN", "1.2")
    monkeypatch.setenv("CONSERVATIVE_BROWSER_DELAY_MAX", "2.4")
    monkeypatch.setattr("scraper.guard.random.uniform", lambda low, high: 0)
    slept = []
    monkeypatch.setattr("scraper.base.time.sleep", slept.append)

    scraper = BaseScraper(cookie="", conservative_mode=True, fast_mode=True)
    scraper._delay()
    scraper._browser_delay()

    assert scraper.fast_mode is False
    assert slept == [2.0, 1.2]


def test_gui_path_boundary_rejects_sibling_prefix(tmp_path):
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    inside = output_dir / "html" / "page.html"
    sibling = tmp_path / "output-other" / "secret.txt"

    assert _is_within_directory(str(output_dir), str(inside)) is True
    assert _is_within_directory(str(output_dir), str(sibling)) is False


def test_output_web_path_uses_output_route_only_for_real_children(tmp_path, monkeypatch):
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    inside = output_dir / "html" / "page.html"
    outside = tmp_path / "output-other" / "page.html"

    monkeypatch.setattr("gui.OUTPUT_DIR", str(output_dir))

    assert _output_web_path(str(inside)) == "/output/html/page.html"
    assert _output_web_path(str(outside)) == f"/file?path={Path(outside).resolve()}"
