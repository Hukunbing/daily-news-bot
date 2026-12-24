"""跨天去重：保存近期已推送标题指纹，避免连续两天重复推送同一新闻。"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from pathlib import Path

from .fetcher import NewsItem, _normalize_title

log = logging.getLogger("state")
DEFAULT_STATE_FILE = ".cache/state.json"
FINGERPRINT_TTL_HOURS = 72


def _fingerprint(title: str) -> str:
    return hashlib.md5(_normalize_title(title).encode("utf-8")).hexdigest()


def load_state(path: str = DEFAULT_STATE_FILE) -> dict[str, float]:
    p = Path(path)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        cutoff = time.time() - FINGERPRINT_TTL_HOURS * 3600
        return {k: float(v) for k, v in data.items() if float(v) >= cutoff}
    except Exception as exc:  # noqa: BLE001
        log.warning("读取去重状态失败（将忽略）：%s", exc)
        return {}


def save_state(state: dict[str, float], path: str = DEFAULT_STATE_FILE) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    cutoff = time.time() - FINGERPRINT_TTL_HOURS * 3600
    cleaned = {k: v for k, v in state.items() if v >= cutoff}
    p.write_text(json.dumps(cleaned, ensure_ascii=False), encoding="utf-8")


def filter_unseen(
    categorized: dict[str, list[NewsItem]], state: dict[str, float]
) -> tuple[dict[str, list[NewsItem]], dict[str, float], int]:
    """过滤掉已推送过的标题，返回 (新候选, 更新后的状态, 过滤掉的数量)。"""
    updated = dict(state)
    out: dict[str, list[NewsItem]] = {}
    skipped = 0
    now = time.time()
    for key, items in categorized.items():
        fresh = []
        for it in items:
            fp = _fingerprint(it.title)
            if fp in updated:
                skipped += 1
                continue
            updated[fp] = now
            fresh.append(it)
        out[key] = fresh
    return out, updated, skipped
