"""Gemini API 中文深度分析：多模型回退、重试、JSON 容错解析、失败降级。"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass

import requests

from . import config
from .fetcher import NewsItem

log = logging.getLogger("analyzer")

GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


@dataclass
class AnalyzedItem:
    title: str
    url: str
    source: str
    published: str
    fact: str
    change: str
    analysis: str
    impact: str
    opportunity_risk: str


def _extract_json(text: str) -> list[dict]:
    """从模型输出中提取 JSON 数组，容忍代码块包裹与前后多余文字。"""
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("[")
    end = text.rfind("]")
    if start != -1 and end != -1 and end > start:
        text = text[start : end + 1]
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict)]
    except json.JSONDecodeError:
        # 逐个对象解析，容忍输出被截断（含最后一个未闭合的对象）
        out = []
        pos = 0
        while True:
            s = text.find("{", pos)
            if s == -1:
                break
            e = text.find("}", s)
            if e == -1:
                # 尾部被截断，尝试补引号/括号挽救最后一个对象
                frag = text[s:].rstrip()
                frag = re.sub(r",\s*$", "", frag)
                for suffix in ("}", '"}'):
                    try:
                        out.append(json.loads(frag + suffix))
                        break
                    except json.JSONDecodeError:
                        continue
                break
            try:
                out.append(json.loads(text[s : e + 1]))
            except json.JSONDecodeError:
                pass
            pos = e + 1
        return out
    return []


def _call_gemini_once(api_key: str, model: str, prompt: str) -> str:
    url = GEMINI_ENDPOINT.format(model=model)
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "systemInstruction": {"parts": [{"text": config.SYSTEM_PROMPT}]},
        "generationConfig": {
            "temperature": 0.35,
            "maxOutputTokens": 4096,
            "responseMimeType": "application/json",
        },
    }
    resp = requests.post(
        url,
        params={"key": api_key},
        json=body,
        timeout=90,
        headers={"Content-Type": "application/json"},
    )
    if resp.status_code == 429:
        raise RuntimeError(f"RATE_LIMIT: {resp.text[:300]}")
    if resp.status_code == 403:
        raise RuntimeError(f"FORBIDDEN: {resp.text[:400]}")
    if resp.status_code >= 400:
        raise RuntimeError(f"HTTP_{resp.status_code}: {resp.text[:300]}")
    data = resp.json()
    candidates = data.get("candidates") or []
    if not candidates:
        reason = data.get("promptFeedback", {}).get("blockReason", "无候选输出")
        raise RuntimeError(f"EMPTY: {reason}")
    parts = candidates[0].get("content", {}).get("parts", [])
    return "".join(p.get("text", "") for p in parts)


def _analyze_category(api_key: str, model: str, cat_name: str, items: list[NewsItem]) -> list[AnalyzedItem]:
    material = []
    for i, it in enumerate(items, 1):
        material.append(
            f"[{i}] 标题：{it.title}\n    来源：{it.source}\n    时间：{it.published}\n    链接：{it.url}\n    摘要：{it.summary or '（无摘要）'}"
        )
    prompt = (
        f"领域：【{cat_name}】\n"
        f"以下是过去 {config.LOOKBACK_HOURS} 小时的候选新闻，请挑选最有价值的 "
        f"2-{config.MAX_ITEMS_PER_CATEGORY} 条，按上述 JSON 格式输出深度分析：\n\n"
        + "\n\n".join(material)
    )
    raw = _call_gemini_once(api_key, model, prompt)
    rows = _extract_json(raw)
    # 映射回原始链接，防止模型改写 URL
    url_by_title = {it.title: it for it in items}
    out: list[AnalyzedItem] = []
    for r in rows:
        title = str(r.get("title") or "").strip()
        src = url_by_title.get(title)
        fact = str(r.get("fact") or "").strip()
        if not fact:
            continue
        out.append(
            AnalyzedItem(
                title=title or (src.title if src else "未命名新闻"),
                url=(src.url if src else str(r.get("url") or "")),
                source=(src.source if src else str(r.get("source") or "")),
                published=(src.published if src else str(r.get("published") or "")),
                fact=fact,
                change=str(r.get("change") or "—").strip(),
                analysis=str(r.get("analysis") or "—").strip(),
                impact=str(r.get("impact") or "—").strip(),
                opportunity_risk=str(r.get("opportunity_risk") or "—").strip(),
            )
        )
    return out[: config.MAX_ITEMS_PER_CATEGORY]


def analyze_all(api_key: str, categorized: dict[str, list[NewsItem]]) -> tuple[dict[str, list[AnalyzedItem]], dict]:
    """返回 (领域 -> 分析结果, 元信息含所用模型与降级标记)。"""
    result: dict[str, list[AnalyzedItem]] = {k: [] for k in categorized}
    info = {"models": [], "degraded": False, "errors": []}

    if not api_key:
        info["degraded"] = True
        info["errors"].append("未配置 GEMINI_API_KEY")
        log.warning("未配置 GEMINI_API_KEY，切换到无 AI 分析降级模式")
        return result, info

    # 按顺序尝试模型：某个模型不可用时，整体切到下一个模型
    for model in config.GEMINI_MODELS:
        log.info("使用 Gemini 模型：%s", model)
        ok = True
        result = {k: [] for k in categorized}
        errs: list[str] = []
        for cat in config.CATEGORIES:
            items = categorized.get(cat.key, [])
            if not items:
                continue
            try:
                analyzed = None
                for attempt in range(1, config.MAX_RETRIES + 1):
                    try:
                        analyzed = _analyze_category(api_key, model, cat.name, items)
                        break
                    except RuntimeError as exc:
                        code = str(exc)
                        if code == "RATE_LIMIT":
                            time.sleep(4 * attempt)
                            continue
                        if code == "FORBIDDEN":
                            raise
                        if attempt < config.MAX_RETRIES:
                            time.sleep(2 * attempt)
                        else:
                            raise
                result[cat.key] = analyzed or []
                log.info("  [%s] 分析完成 %d 条", cat.name, len(result[cat.key]))
            except Exception as exc:  # noqa: BLE001
                msg = f"{model}/{cat.key}: {exc}"
                errs.append(msg)
                log.warning("  [%s] 分析失败：%s", cat.name, exc)
                if "FORBIDDEN" in str(exc):
                    ok = False
                    info["errors"].append(msg)
                    break
        info["models"].append(model)
        if ok and not errs:
            return result, info
        info["errors"].extend(errs)
        if ok:
            # 部分领域失败，但模型可用，直接返回已成功的部分
            info["degraded"] = True
            return result, info

    info["degraded"] = True
    return result, info
