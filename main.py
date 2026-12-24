"""daily-news-bot 主入口：采集 → 去重 → AI 分析 → 生成日报 → 微信推送。"""
from __future__ import annotations

import argparse
import logging
import os
import sys

from src import analyzer, config, fetcher, pusher, reporter, state

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
    stream=sys.stdout,
)
log = logging.getLogger("main")


def run(dry_run: bool = False) -> int:
    spt = os.getenv("WXPUSHER_SPT", "").strip()
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    use_state = os.getenv("ENABLE_STATE_CACHE", "1") != "0"

    log.info("=" * 52)
    log.info("daily-news-bot 启动 | 采集窗口 %dh | 干运行=%s", config.LOOKBACK_HOURS, dry_run)
    log.info("=" * 52)

    # 1. 采集
    categorized, stats = fetcher.fetch_categorized()
    log.info(
        "采集完成：有效源 %d/%d，原始 %d 条，去重后 %d 条，归类 %d 条",
        stats["feeds_ok"], stats["feeds_total"], stats["raw_items"],
        stats["unique_items"], stats["categorized"],
    )

    # 2. 跨天去重
    state_data = state.load_state() if use_state else {}
    if use_state and state_data:
        categorized, state_data, skipped = state.filter_unseen(categorized, state_data)
        log.info("跨天去重过滤 %d 条", skipped)

    # 3. Gemini 深度分析
    analyzed, info = analyzer.analyze_all(api_key, categorized)
    if info["degraded"]:
        log.warning("AI 分析降级：%s", "; ".join(info["errors"][:3]) or "未知原因")
    else:
        log.info("AI 分析完成，使用模型：%s", ", ".join(info["models"]))

    # 4. 生成日报
    reason = "; ".join(info["errors"][:2]) if info["degraded"] else ""
    messages = reporter.build_report(
        analyzed, categorized, stats,
        degraded=info["degraded"], degraded_reason=reason,
    )
    log.info("日报生成完成：%d 段，最大段 %d 字节", len(messages), max(len(m.encode("utf-8")) for m in messages))

    if dry_run:
        out = ".cache/preview.html"
        os.makedirs(".cache", exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            f.write("\n<hr/>\n".join(messages))
        log.info("干运行：预览已写入 %s，未推送", out)
        return 0

    # 5. WxPusher 推送
    if not spt:
        log.error("缺少 WXPUSHER_SPT，无法推送。请在 GitHub Secrets 中配置。")
        return 2
    ok = pusher.push_html(spt, messages)
    if not ok:
        log.error("推送失败，请检查 WXPUSHER_SPT 与网络。")
        return 1
    if use_state:
        state.save_state(state_data)
    log.info("全部完成 ✅")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="每日深度新闻日报机器人")
    ap.add_argument("--dry-run", action="store_true", help="只采集并生成预览，不推送微信")
    args = ap.parse_args()
    sys.exit(run(dry_run=args.dry_run))


if __name__ == "__main__":
    main()
