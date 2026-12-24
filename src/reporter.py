"""生成美观的中文 HTML 日报，并按 WxPusher 字节上限智能分片。"""
from __future__ import annotations

import html
from datetime import datetime, timedelta, timezone

from . import config
from .analyzer import AnalyzedItem
from .fetcher import NewsItem

TZ_CN = timezone(timedelta(hours=8))


def _e(text: str) -> str:
    return html.escape(str(text or ""), quote=True)


def _banner(date_str: str, stats: dict, part: int = 1, total: int = 1) -> str:
    suffix = f" · 第 {part}/{total} 段" if total > 1 else ""
    return (
        '<div style="background:linear-gradient(135deg,#1e3a8a 0%,#4f46e5 55%,#7c3aed 100%);'
        'border-radius:14px;padding:20px 18px;margin-bottom:16px;color:#ffffff;">'
        '<div style="font-size:21px;font-weight:700;letter-spacing:1px;">📰 每日深度新闻日报</div>'
        f'<div style="font-size:13px;opacity:.92;margin-top:6px;">{_e(date_str)}{_e(suffix)}</div>'
        f'<div style="font-size:12px;opacity:.85;margin-top:4px;">覆盖过去 {config.LOOKBACK_HOURS} 小时 · 八大领域 · AI 深度解读</div>'
        '<div style="margin-top:10px;font-size:11px;opacity:.9;">'
        f'采集 {stats.get("raw_items", 0)} 条 · 去重后 {stats.get("unique_items", 0)} 条 · '
        f'有效源 {stats.get("feeds_ok", 0)}/{stats.get("feeds_total", 0)}</div>'
        "</div>"
    )


def _footer() -> str:
    now = datetime.now(TZ_CN).strftime("%Y-%m-%d %H:%M")
    return (
        '<div style="margin-top:18px;padding:12px 14px;background:#f8fafc;border-radius:10px;'
        'border:1px solid #e2e8f0;font-size:11px;color:#64748b;line-height:1.7;">'
        "本日报由自动程序采集公开 RSS 新闻并经 AI 分析生成，观点仅供参考，不构成投资建议。<br/>"
        f"生成时间：{_e(now)}（北京时间） · daily-news-bot</div>"
    )


def _clamp(value: str, max_chars: int = 1200) -> str:
    """限制单字段长度，避免极端内容把单条消息撑爆。"""
    value = str(value or "")
    return value if len(value) <= max_chars else value[:max_chars] + "…"


def _field(label: str, value: str, color: str) -> str:
    return (
        '<div style="margin-top:9px;">'
        f'<span style="display:inline-block;background:{color};color:#fff;font-size:11px;font-weight:600;'
        f'padding:2px 8px;border-radius:5px;margin-bottom:4px;">{_e(label)}</span>'
        f'<div style="font-size:13.5px;color:#1e293b;line-height:1.75;">{_e(_clamp(value))}</div>'
        "</div>"
    )


def _card(item: AnalyzedItem) -> str:
    link = (
        f'<a href="{_e(item.url)}" style="color:#1e3a8a;text-decoration:none;font-weight:700;">'
        f"{_e(item.title)}</a>"
        if item.url
        else f'<span style="color:#1e3a8a;font-weight:700;">{_e(item.title)}</span>'
    )
    meta = " · ".join(x for x in (item.source, item.published) if x)
    return (
        '<div style="background:#ffffff;border:1px solid #e2e8f0;border-left:4px solid #4f46e5;'
        'border-radius:10px;padding:13px 15px;margin-bottom:12px;box-shadow:0 1px 3px rgba(15,23,42,.05);">'
        f'<div style="font-size:15px;line-height:1.5;">{link}</div>'
        f'<div style="font-size:11px;color:#94a3b8;margin-top:4px;">{_e(meta)}</div>'
        + _field("新闻事实", item.fact, "#2563eb")
        + _field("核心变化", item.change, "#0891b2")
        + _field("深度分析", item.analysis, "#7c3aed")
        + _field("对普通人的影响", item.impact, "#059669")
        + _field("机会 / 风险", item.opportunity_risk, "#d97706")
        + "</div>"
    )


def _fallback_card(item: NewsItem) -> str:
    link = (
        f'<a href="{_e(item.url)}" style="color:#1e3a8a;text-decoration:none;font-weight:600;">'
        f"{_e(item.title)}</a>"
        if item.url
        else _e(item.title)
    )
    meta = " · ".join(x for x in (item.source, item.published) if x)
    return (
        '<div style="background:#ffffff;border:1px solid #e2e8f0;border-left:4px solid #94a3b8;'
        'border-radius:10px;padding:11px 14px;margin-bottom:10px;">'
        f'<div style="font-size:14px;line-height:1.5;">{link}</div>'
        f'<div style="font-size:11px;color:#94a3b8;margin-top:4px;">{_e(meta)}</div>'
        + (f'<div style="font-size:12.5px;color:#475569;margin-top:6px;line-height:1.6;">{_e(item.summary)}</div>' if item.summary else "")
        + "</div>"
    )


def _section(cat_name: str, cat_icon: str, cards_html: str, count: int) -> str:
    return (
        '<div style="margin:18px 0 8px;">'
        f'<div style="font-size:16px;font-weight:700;color:#0f172a;border-bottom:2px solid #e2e8f0;'
        f'padding-bottom:7px;">{_e(cat_icon)} {_e(cat_name)}'
        f'<span style="font-size:11px;font-weight:500;color:#64748b;margin-left:8px;">{count} 条</span></div>'
        f'<div style="margin-top:10px;">{cards_html}</div>'
        "</div>"
    )


def _byte_len(s: str) -> int:
    return len(s.encode("utf-8"))


def build_report(
    analyzed: dict[str, list[AnalyzedItem]],
    categorized: dict[str, list[NewsItem]],
    stats: dict,
    degraded: bool = False,
    degraded_reason: str = "",
) -> list[str]:
    """返回若干段 HTML 消息，每段都不超过 WxPusher 字节上限。"""
    date_str = datetime.now(TZ_CN).strftime("%Y年%m月%d日 %A")
    weekday_map = {"Monday": "周一", "Tuesday": "周二", "Wednesday": "周三", "Thursday": "周四", "Friday": "周五", "Saturday": "周六", "Sunday": "周日"}
    for en, cn in weekday_map.items():
        date_str = date_str.replace(en, cn)

    # 构建原子块列表：(所属领域标题HTML或空, 卡片HTML)
    # 以「卡片」为最小打包单位，保证任意段落都不超字节上限
    blocks: list[tuple[str, str]] = []
    for cat in config.CATEGORIES:
        items = analyzed.get(cat.key, [])
        if items:
            header = f'<div style="font-size:16px;font-weight:700;color:#0f172a;border-bottom:2px solid #e2e8f0;padding:7px 0 7px;">{_e(cat.icon)} {_e(cat.name)}</div>'
            for it in items:
                blocks.append((header, _card(it)))
        elif degraded:
            raw = categorized.get(cat.key, [])[: config.MAX_ITEMS_PER_CATEGORY]
            if raw:
                header = f'<div style="font-size:16px;font-weight:700;color:#0f172a;border-bottom:2px solid #e2e8f0;padding:7px 0 7px;">{_e(cat.icon)} {_e(cat.name)}</div>'
                for it in raw:
                    blocks.append((header, _fallback_card(it)))

    if not blocks:
        notice = (
            '<div style="background:#fffbeb;border:1px solid #fde68a;border-radius:10px;padding:16px;'
            'font-size:14px;color:#92400e;line-height:1.7;">'
            "今日未能采集到符合条件的近 48 小时新闻，请稍后手动触发重试，或检查 RSS 源连通性。</div>"
        )
        blocks.append(("", notice))
    elif degraded:
        reason = degraded_reason or "AI 分析服务暂不可用"
        notice = (
            '<div style="background:#fffbeb;border:1px solid #fde68a;border-radius:10px;padding:12px 14px;'
            'margin-bottom:12px;font-size:12.5px;color:#92400e;line-height:1.6;">'
            f"⚠️ AI 深度分析暂不可用（{_e(reason)}），本次展示原始新闻摘要。在 GitHub Secrets 配置任意免费 AI Key（推荐 ZHIPU_API_KEY）后即可自动恢复深度分析。</div>"
        )
        blocks.insert(0, ("", notice))

    # 贪心打包：预留 banner + footer 空间，按字节上限切分
    budget = config.WXPUSHER_MAX_BYTES - 2500
    chunks: list[list[str]] = []
    cur: list[str] = []
    cur_bytes = 0
    last_header = ""
    for header, card in blocks:
        parts = []
        if header and header != last_header:
            parts.append(header)
        parts.append(card)
        add = "".join(parts)
        add_bytes = _byte_len(add)
        if cur and cur_bytes + add_bytes > budget:
            chunks.append(cur)
            cur, cur_bytes, last_header = [], 0, ""
            if header:
                cur.append(header)
                cur_bytes += _byte_len(header)
                last_header = header
            cur.append(card)
            cur_bytes += _byte_len(card)
        else:
            cur.append(add)
            cur_bytes += add_bytes
            if header:
                last_header = header
    if cur:
        chunks.append(cur)

    total = len(chunks)
    messages: list[str] = []
    for idx, ch in enumerate(chunks, 1):
        body = _banner(date_str, stats, idx, total) + "".join(ch) + (_footer() if idx == total else "")
        messages.append(body)
    return messages
