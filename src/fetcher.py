"""RSS 新闻采集：并发抓取、48 小时过滤、URL/标题去重、领域归类。"""
from __future__ import annotations

import calendar
import difflib
import html
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import feedparser
import requests

from . import config

log = logging.getLogger("fetcher")

UA = "Mozilla/5.0 (compatible; daily-news-bot/1.0; +https://github.com)"


@dataclass
class NewsItem:
    title: str
    url: str
    summary: str
    published: str          # 原始时间字符串
    published_ts: float     # UTC 时间戳
    source: str
    category_key: str = ""
    _title_norm: str = field(default="", repr=False)


def _clean_text(text: str, limit: int = 600) -> str:
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _normalize_url(url: str) -> str:
    """去除跟踪参数、锚点、尾斜杠，用于去重。"""
    if not url:
        return ""
    try:
        p = urlparse(url.strip())
        q = [(k, v) for k, v in parse_qsl(p.query) if not k.lower().startswith(("utm_", "fbclid", "gclid", "spm", "from"))]
        path = p.path.rstrip("/")
        return urlunparse((p.scheme.lower(), p.netloc.lower(), path, "", urlencode(q), ""))
    except Exception:
        return url.strip()


def _normalize_title(title: str) -> str:
    t = title.lower()
    t = re.sub(r"[\s\W_]+", "", t, flags=re.UNICODE)
    return t


def _parse_ts(entry: dict) -> tuple[float, str]:
    """从 RSS entry 解析发布时间，返回 (UTC 时间戳, 原始字符串)。"""
    for attr in ("published_parsed", "updated_parsed"):
        tp = entry.get(attr)
        if tp:
            try:
                return calendar.timegm(tp), str(entry.get("published") or entry.get("updated") or "")
            except Exception:
                pass
    raw = str(entry.get("published") or entry.get("updated") or "")
    if raw:
        try:
            from email.utils import parsedate_to_datetime
            dt = parsedate_to_datetime(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp(), raw
        except Exception:
            pass
    # 无时间：按当前时间处理，避免因缺失日期而漏掉新内容
    return time.time(), raw


def _fetch_one(feed_url: str, cutoff_ts: float) -> list[NewsItem]:
    """抓取单个 RSS 源，带重试与超时；失败返回空列表，不影响整体。"""
    last_err = None
    for attempt in range(1, config.MAX_RETRIES + 1):
        try:
            resp = requests.get(
                feed_url,
                timeout=config.REQUEST_TIMEOUT,
                headers={"User-Agent": UA, "Accept": "application/rss+xml, application/xml, application/atom+xml, */*"},
            )
            resp.raise_for_status()
            parsed = feedparser.parse(resp.content)
            source = (parsed.feed.get("title") if parsed.feed else "") or urlparse(feed_url).netloc
            items: list[NewsItem] = []
            for entry in parsed.entries[:40]:
                title = _clean_text(entry.get("title", ""), limit=200)
                url = (entry.get("link") or "").strip()
                if not title or not url:
                    continue
                ts, raw_time = _parse_ts(entry)
                if ts < cutoff_ts:
                    continue
                summary = _clean_text(
                    entry.get("summary") or entry.get("description") or entry.get("content", [{}])[0].get("value", ""),
                    limit=500,
                )
                items.append(
                    NewsItem(
                        title=title,
                        url=url,
                        summary=summary,
                        published=raw_time,
                        published_ts=ts,
                        source=source.strip(),
                        _title_norm=_normalize_title(title),
                    )
                )
            log.info("RSS %-55s -> %d 条（近 %dh）", feed_url, len(items), config.LOOKBACK_HOURS)
            return items
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt < config.MAX_RETRIES:
                time.sleep(1.2 * attempt)
    log.warning("RSS 抓取失败（已重试 %d 次）：%s | %s", config.MAX_RETRIES, feed_url, last_err)
    return []


def _is_duplicate(item: NewsItem, seen_urls: set[str], seen_titles: list[str]) -> bool:
    nu = _normalize_url(item.url)
    if nu and nu in seen_urls:
        return True
    t = item._title_norm
    if not t:
        return False
    if t in seen_titles:
        return True
    # 标题高度相似视为重复（同一新闻不同媒体转载）
    for prev in seen_titles[-400:]:
        if abs(len(prev) - len(t)) <= max(len(prev), len(t)) * 0.25:
            if difflib.SequenceMatcher(None, prev, t).ratio() >= 0.86:
                return True
    return False


def fetch_categorized() -> tuple[dict[str, list[NewsItem]], dict]:
    """返回 (领域 -> 候选新闻列表, 统计信息)。"""
    cutoff_ts = time.time() - config.LOOKBACK_HOURS * 3600
    all_feeds = sorted({u for c in config.CATEGORIES for u in c.feeds})

    by_feed: dict[str, list[NewsItem]] = {}
    with ThreadPoolExecutor(max_workers=10) as pool:
        futs = {pool.submit(_fetch_one, u, cutoff_ts): u for u in all_feeds}
        for fut in as_completed(futs):
            u = futs[fut]
            try:
                by_feed[u] = fut.result()
            except Exception as exc:  # noqa: BLE001
                log.warning("线程异常 %s: %s", u, exc)
                by_feed[u] = []

    # 全局去重：同源优先，按时间倒序保证最新的在前
    flat: list[NewsItem] = []
    for u in all_feeds:
        flat.extend(by_feed.get(u, []))
    flat.sort(key=lambda x: x.published_ts, reverse=True)

    seen_urls: set[str] = set()
    seen_titles: list[str] = []
    unique: list[NewsItem] = []
    for it in flat:
        if _is_duplicate(it, seen_urls, seen_titles):
            continue
        seen_urls.add(_normalize_url(it.url))
        seen_titles.append(it._title_norm)
        unique.append(it)

    # 领域归类：按该条所属源 + 关键词命中打分，避免跨领域重复
    feed_to_cats: dict[str, list[str]] = {}
    for c in config.CATEGORIES:
        for u in c.feeds:
            feed_to_cats.setdefault(u, []).append(c.key)
    feed_url_to_netloc = {u: urlparse(u).netloc for u in all_feeds}

    buckets: dict[str, list[NewsItem]] = {c.key: [] for c in config.CATEGORIES}
    for it in unique:
        scores: dict[str, float] = {}
        # 关键词命中
        blob = (it.title + " " + it.summary).lower()
        for c in config.CATEGORIES:
            hits = sum(1 for kw in c.keywords if kw.lower() in blob)
            if hits:
                scores[c.key] = scores.get(c.key, 0.0) + hits * 1.0
        # 来源归属：用 URL 反查所属源
        best_key = ""
        best_score = 0.0
        for u, keys in feed_to_cats.items():
            if feed_url_to_netloc[u] in it.url or it.source in u:
                for k in keys:
                    scores[k] = scores.get(k, 0.0) + 3.0
        if scores:
            best_key = max(scores.items(), key=lambda kv: kv[1])[0]
            best_score = scores[best_key]
        if best_key and best_score >= 1.0:
            it.category_key = best_key
            buckets[best_key].append(it)

    # 若某领域候选不足，从全局池按关键词补位
    for c in config.CATEGORIES:
        if len(buckets[c.key]) < config.MAX_CANDIDATES_PER_CATEGORY:
            for it in unique:
                if it in buckets[c.key]:
                    continue
                if any(kw.lower() in (it.title + " " + it.summary).lower() for kw in c.keywords):
                    buckets[c.key].append(it)
                if len(buckets[c.key]) >= config.MAX_CANDIDATES_PER_CATEGORY:
                    break

    result = {k: v[: config.MAX_CANDIDATES_PER_CATEGORY] for k, v in buckets.items()}
    stats = {
        "feeds_total": len(all_feeds),
        "feeds_ok": sum(1 for v in by_feed.values() if v),
        "raw_items": len(flat),
        "unique_items": len(unique),
        "categorized": sum(len(v) for v in result.values()),
        "cutoff": (datetime.now(timezone.utc) - timedelta(hours=config.LOOKBACK_HOURS)).strftime("%Y-%m-%d %H:%M UTC"),
    }
    return result, stats
