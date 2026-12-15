#!/usr/bin/env python3
import argparse
import logging
import sys
import os

from scraper import QuestionScraper, UserScraper, FeedScraper
from scraper.guard import ScrapeStopped
from renderers import render_question_html, render_user_html
from input_normalizer import normalize_question_input, normalize_user_input
from export_utils import build_question_export_meta, build_user_export_meta
from storage import (
    find_existing_html_for_json,
    find_existing_question_json,
    find_existing_user_json,
    load_question,
    load_user,
    merge_user_by_content_types,
    merge_question_batches,
    prepare_question_batch_dir,
    JSONStorage,
    save_question,
    save_question_batch,
    save_user,
)
from config import OUTPUT_DIR

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)


def _report_stop(exc: ScrapeStopped) -> None:
    print(f"抓取已停止：{exc}", file=sys.stderr)
    if exc.log_path:
        print(f"停止记录：{exc.log_path}", file=sys.stderr)


def _trial_settings(args) -> tuple[bool, int | None]:
    limit = getattr(args, "trial_limit", None)
    trial = bool(getattr(args, "trial", False) or limit is not None)
    if limit is not None and limit < 1:
        print("--trial-limit 必须是正整数", file=sys.stderr)
        sys.exit(2)
    return trial, limit


def _can_reuse_existing_mode(existing_mode: str, requested_mode: str) -> bool:
    existing_mode = existing_mode or "full"
    if requested_mode == "full":
        return existing_mode == "full"
    if requested_mode in {"text", "fast"}:
        return existing_mode in {"text", "fast", "full"}
    return False


def _can_reuse_user_content_types(existing_types: list[str], requested_types: list[str]) -> bool:
    return set(requested_types or []).issubset(set(existing_types or []))


def cmd_question(args):
    question_id = normalize_question_input(args.question_id)
    profile = "conservative" if args.conservative else args.profile
    trial, trial_limit = _trial_settings(args)
    if not args.force:
        existing_json = find_existing_question_json(question_id)
        if existing_json:
            existing_question = load_question(existing_json)
            existing_mode = existing_question.content_mode or (existing_question.export_meta or {}).get("content_mode", "full")
            if _can_reuse_existing_mode(existing_mode, args.mode):
                print(f"检测到本地已有问题归档，跳过重复抓取: {existing_json}")
                html_path = find_existing_html_for_json(existing_json, "questions", args.html_variant)
                if args.mode == "full" and not html_path:
                    html_path = render_question_html(
                        existing_question,
                        conservative_mode=profile == "conservative",
                        progress_callback=print,
                        variant=args.html_variant,
                    )
                if html_path:
                    print(f"浏览页: {html_path}")
                return
    scraper = QuestionScraper(
        conservative_mode=profile == "conservative",
        fast_mode=profile == "fast",
    )
    batch_dir = prepare_question_batch_dir(question_id)
    print(f"分批保存目录: {batch_dir}")
    print(f"抓取节奏: {'保守模式（更慢、更稳）' if profile == 'conservative' else ('快速模式（更快，可能不完整）' if profile == 'fast' else '标准模式')}")
    if trial:
        print(f"小批量试运行：最多抓取 {trial_limit or '默认'} 条，确认请求状态后再去掉 --trial 做全量抓取")
    if question_id != args.question_id:
        print(f"已识别问题 ID: {question_id}")
    try:
        question = scraper.fetch_all(
            question_id,
            batch_callback=save_question_batch,
            content_mode=args.mode,
            trial=trial,
            trial_limit=trial_limit,
        )
    except ScrapeStopped as exc:
        _report_stop(exc)
        sys.exit(2)
    finally:
        scraper.close()
    if not question:
        print("无法获取问题内容，可能需要完成知乎安全验证", file=sys.stderr)
        sys.exit(1)
    html_path = render_question_html(
        question,
        conservative_mode=profile == "conservative",
        progress_callback=print,
        variant=args.html_variant,
    )
    question.export_meta = build_question_export_meta(
        question,
        crawl_profile=profile,
        html_variant=args.html_variant,
        source_input=args.question_id,
        output_html=html_path,
    )
    path = save_question(question, question_id)
    print(f"保存至: {path}")
    print(f"浏览页: {html_path}")
    print(f"问题: {question.title}")
    print(f"回答数: {len(question.answers)} / {question.answer_count}")
    if trial:
        print("试运行通过：请求状态正常。确认结果后，去掉 --trial 再进行全量抓取。")


def cmd_merge_question(args):
    question_id = normalize_question_input(args.question_id)
    path = merge_question_batches(question_id)
    if not path:
        print(f"没有找到问题 {question_id} 的批次文件", file=sys.stderr)
        sys.exit(1)
    print(f"已合并至: {path}")


def cmd_user(args):
    user_id = normalize_user_input(args.user_id)
    profile = "conservative" if args.conservative else args.profile
    trial, trial_limit = _trial_settings(args)
    existing_user = None
    if not args.force:
        existing_json = find_existing_user_json(user_id)
        if existing_json:
            existing_user = load_user(existing_json)
            existing_mode = existing_user.content_mode or (existing_user.export_meta or {}).get("content_mode", "full")
            if _can_reuse_existing_mode(existing_mode, args.mode) and _can_reuse_user_content_types(existing_user.content_types, args.types):
                print(f"检测到本地已有用户归档，跳过重复抓取: {existing_json}")
                html_path = find_existing_html_for_json(existing_json, "users", args.html_variant)
                if args.mode == "full" and not html_path:
                    html_path = render_user_html(
                        existing_user,
                        conservative_mode=profile == "conservative",
                        progress_callback=print,
                        variant=args.html_variant,
                    )
                if html_path:
                    print(f"浏览页: {html_path}")
                return
    else:
        existing_json = find_existing_user_json(user_id)
        if existing_json:
            try:
                existing_user = load_user(existing_json)
                preserved_types = [
                    item for item in (existing_user.content_types or [])
                    if item not in set(args.types or [])
                ]
                if preserved_types:
                    print("强制重抓将仅替换所选类型，保留本地其他类型内容: " + ", ".join(preserved_types))
            except Exception as exc:
                print(f"读取本地用户归档失败，本次将按整份结果覆盖保存: {exc}")
                existing_user = None
    scraper = UserScraper(
        conservative_mode=profile == "conservative",
        fast_mode=profile == "fast",
    )
    print(f"抓取节奏: {'保守模式（更慢、更稳）' if profile == 'conservative' else ('快速模式（更快，可能不完整）' if profile == 'fast' else '标准模式')}")
    if trial:
        print(f"小批量试运行：每种内容最多抓取 {trial_limit or '默认'} 条，确认请求状态后再去掉 --trial 做全量抓取")
    if user_id != args.user_id:
        print(f"已识别用户 ID: {user_id}")
    try:
        user = scraper.fetch_all(
            user_id,
            content_mode=args.mode,
            content_types=args.types,
            trial=trial,
            trial_limit=trial_limit,
        )
    except ScrapeStopped as exc:
        _report_stop(exc)
        sys.exit(2)
    finally:
        scraper.close()
    if not user:
        print(f"无法获取用户 {user_id}", file=sys.stderr)
        sys.exit(1)
    if existing_user and args.types:
        user = merge_user_by_content_types(existing_user, user, args.types)
        print("已按所选类型合并本地旧归档，当前保留内容类型: " + ", ".join(user.content_types or args.types))
    html_path = render_user_html(
        user,
        conservative_mode=profile == "conservative",
        progress_callback=print,
        variant=args.html_variant,
    )
    user.export_meta = build_user_export_meta(
        user,
        crawl_profile=profile,
        html_variant=args.html_variant,
        source_input=args.user_id,
        output_html=html_path,
    )
    path = save_user(user, user_id)
    print(f"保存至: {path}")
    print(f"浏览页: {html_path}")
    print(f"用户: {user.name}")
    print(f"动态数: {len(user.activities)}")
    if trial:
        print("试运行通过：请求状态正常。确认结果后，去掉 --trial 再进行全量抓取。")


def cmd_hot_list(args):
    trial, trial_limit = _trial_settings(args)
    scraper = FeedScraper()
    if trial:
        print(f"小批量试运行：热榜最多抓取 {trial_limit or '默认'} 条")
    try:
        items = scraper.fetch_hot_list(limit=args.limit, trial=trial, trial_limit=trial_limit)
    except ScrapeStopped as exc:
        _report_stop(exc)
        sys.exit(2)
    finally:
        scraper.close()
    print(f"热榜条目数: {len(items)}")
    for item in items:
        parsed = scraper.parse_feed_item(item)
        if parsed["title"]:
            print(f"  [{parsed['id']}] {parsed['title'][:50]} | 回答:{parsed['answer_count']} 关注:{parsed['follower_count']}")

    # 保存
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    path = os.path.join(OUTPUT_DIR, "hot-list.json")
    JSONStorage().save(items, path)
    print(f"\n已保存至 {path}")
    if trial:
        print("试运行通过：请求状态正常。确认结果后，去掉 --trial 再进行全量抓取。")


def cmd_recommend(args):
    trial, trial_limit = _trial_settings(args)
    scraper = FeedScraper()
    if trial:
        print(f"小批量试运行：推荐流最多抓取 {trial_limit or '默认'} 条")
    try:
        items = scraper.fetch_recommend(page=args.page, per_page=args.per_page, trial=trial, trial_limit=trial_limit)
    except ScrapeStopped as exc:
        _report_stop(exc)
        sys.exit(2)
    finally:
        scraper.close()
    print(f"推荐条目数: {len(items)}")
    for item in items[:10]:
        parsed = scraper.parse_feed_item(item)
        if parsed["title"]:
            print(f"  [{parsed['id']}] {parsed['title'][:50]}")

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    path = os.path.join(OUTPUT_DIR, "recommend.json")
    JSONStorage().save(items, path)
    print(f"\n已保存至 {path}")
    if trial:
        print("试运行通过：请求状态正常。确认结果后，去掉 --trial 再进行全量抓取。")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="知乎爬虫")
    trial_parser = argparse.ArgumentParser(add_help=False)
    trial_parser.add_argument(
        "--trial",
        action="store_true",
        help="小批量试运行：只抓取少量数据以确认请求状态，不继续全量抓取",
    )
    trial_parser.add_argument(
        "--trial-limit",
        type=int,
        default=None,
        help="试运行最多抓取的条目数，默认读取 TRIAL_BATCH_SIZE",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_question = subparsers.add_parser("question", parents=[trial_parser], help="爬取问题及全部回答")
    p_question.add_argument("question_id", help="问题 ID 或完整知乎问题链接")
    p_question.add_argument("--mode", choices=["full", "text", "fast"], default="full", help="保存模式")
    p_question.add_argument("--conservative", action="store_true", help="保守模式，更慢、更稳")
    p_question.add_argument("--profile", choices=["standard", "fast"], default="standard", help="抓取策略")
    p_question.add_argument("--html-variant", choices=["dir", "single"], default="dir", help="HTML 导出模式")
    p_question.add_argument("--force", action="store_true", help="忽略本地已有归档，强制重新抓取")

    p_merge_question = subparsers.add_parser("merge-question", help="合并已保存的问题回答批次文件")
    p_merge_question.add_argument("question_id", help="问题 ID 或完整知乎问题链接")

    p_user = subparsers.add_parser("user", parents=[trial_parser], help="爬取用户主页及动态")
    p_user.add_argument("user_id", help="用户 ID、url_token 或完整知乎用户链接")
    p_user.add_argument("--mode", choices=["full", "text", "fast"], default="full", help="保存模式")
    p_user.add_argument("--conservative", action="store_true", help="保守模式，更慢、更稳")
    p_user.add_argument("--profile", choices=["standard", "fast"], default="standard", help="抓取策略")
    p_user.add_argument("--html-variant", choices=["dir", "single"], default="dir", help="HTML 导出模式")
    p_user.add_argument("--force", action="store_true", help="忽略本地已有归档，强制重新抓取")
    p_user.add_argument(
        "--types",
        nargs="+",
        choices=["answer", "article", "pin"],
        default=["answer", "article", "pin"],
        help="抓取的用户内容类型",
    )

    p_hot = subparsers.add_parser("hot-list", parents=[trial_parser], help="爬取热榜")
    p_hot.add_argument("--limit", type=int, default=20, help="条数限制(默认20)")

    p_rec = subparsers.add_parser("recommend", parents=[trial_parser], help="爬取推荐流")
    p_rec.add_argument("--page", type=int, default=0, help="页码(默认0)")
    p_rec.add_argument("--per-page", type=int, default=10, help="每页条数(默认10)")
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    if args.command == "question":
        cmd_question(args)
    elif args.command == "merge-question":
        cmd_merge_question(args)
    elif args.command == "user":
        cmd_user(args)
    elif args.command == "hot-list":
        cmd_hot_list(args)
    elif args.command == "recommend":
        cmd_recommend(args)


if __name__ == "__main__":
    main()
