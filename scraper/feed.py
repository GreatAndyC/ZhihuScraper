from typing import Optional, List
import logging

from .base import BaseScraper
from .guard import ScrapeStopped

logger = logging.getLogger(__name__)


class FeedScraper(BaseScraper):
    """爬取知乎热榜和推荐流"""

    def fetch_hot_list(self, limit: int = 20, trial: bool = False, trial_limit: Optional[int] = None) -> List[dict]:
        """获取热榜。4xx/5xx、限流或异常响应会停止，而不是返回空列表。"""
        if trial:
            limit = min(limit, self.resolve_trial_limit(True, trial_limit))
            logger.info(f"小批量试运行：热榜最多抓取 {limit} 条")
        self.note_position(
            scraper="feed",
            interface="api",
            content_type="hot-list",
            page=0,
            offset=0,
            limit=limit,
        )
        try:
            resp = self.get(
                "https://api.zhihu.com/topstory/hot-list",
                params={"limit": limit},
            )
            self.ensure_http_ok(resp, self.position, expect_json=True)
        except ScrapeStopped:
            self.close()
            raise
        data = resp.json().get("data", [])
        if not isinstance(data, list):
            self.stop(
                "page_anomaly",
                self.position,
                status_code=resp.status_code,
                message="热榜响应缺少 data 列表，已停止抓取",
            )
        return data[:limit] if trial else data

    def fetch_recommend(
        self,
        page: int = 0,
        per_page: int = 10,
        trial: bool = False,
        trial_limit: Optional[int] = None,
    ) -> List[dict]:
        """获取推荐流。4xx/5xx、限流或异常响应会停止，而不是返回空列表。"""
        if trial:
            per_page = min(per_page, self.resolve_trial_limit(True, trial_limit))
            logger.info(f"小批量试运行：推荐流最多抓取 {per_page} 条")
        self.note_position(
            scraper="feed",
            interface="api",
            content_type="recommend",
            page=page,
            offset=page * per_page,
            limit=per_page,
        )
        try:
            resp = self.get(
                "https://api.zhihu.com/topstory/recommend",
                params={"page": page, "per_page": per_page},
            )
            self.ensure_http_ok(resp, self.position, expect_json=True)
        except ScrapeStopped:
            self.close()
            raise
        data = resp.json().get("data", [])
        if not isinstance(data, list):
            self.stop(
                "page_anomaly",
                self.position,
                status_code=resp.status_code,
                message="推荐流响应缺少 data 列表，已停止抓取",
            )
        return data[:per_page] if trial else data

    def parse_feed_item(self, item: dict) -> dict:
        """解析单个 feed 条目"""
        target = item.get("target", {})
        return {
            "id": target.get("id"),
            "type": target.get("type"),
            "title": target.get("title"),
            "url": target.get("url"),
            "answer_count": target.get("answer_count", 0),
            "follower_count": target.get("follower_count", 0),
            "comment_count": target.get("comment_count", 0),
            "excerpt": target.get("excerpt", ""),
            "created": target.get("created"),
        }
