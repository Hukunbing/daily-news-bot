"""多 AI 提供商中文深度分析：Gemini / 智谱GLM / 硅基流动 / OpenRouter 自动回退。
带重试、JSON 容错解析、全部失败降级为原始摘要。"""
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


def _check_status(resp: requests.Response) -> None:
    """统一 HTTP 状态码判定，抛出的异常信息含错误类别前缀。"""
    if resp.status_code in (200, 201):
        return
    if resp.status_code == 429:
        raise RuntimeError(f"RATE_LIMIT: {resp.text[:250]}")
    if resp.status_code in (401, 403):
        raise RuntimeError(f"FORBIDDEN: {resp.text[:350]}")
    raise RuntimeError(f"HTTP_{resp.status_code}: {resp.text[:250]}")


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
        url, params={"key": api_key}, json=body, timeout=90,
        headers={"Content-Type": "application/json"},
    )
    _check_status(resp)
    data = resp.json()
    candidates = data.get("candidates") or []
    if not candidates:
        reason = data.get("promptFeedback", {}).get("blockReason", "无候选输出")
        raise RuntimeError(f"EMPTY: {reason}")
    parts = candidates[0].get("content", {}).get("parts", [])
    return "".join(p.get("text", "") for p in parts)


def _call_openai_once(endpoint: str, api_key: str, model: str, prompt: str) -> str:
    """OpenAI 兼容协议（智谱 GLM / 硅基流动 / OpenRouter 通用）。"""
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": config.SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.35,
        "max_tokens": 4096,
        "response_format": {"type": "json_object"},
    }
    resp = requests.post(
        endpoint, json=body, timeout=90,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
    )
    _check_status(resp)
    data = resp.json()
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"EMPTY: {str(data)[:200]}")
    return choices[0].get("message", {}).get("content", "")


def _build_prompt(cat_name: str, items: list[NewsItem]) -> str:
    material = []
    for i, it in enumerate(items, 1):
        material.append(
            f"[{i}] 标题：{it.title}\n    来源：{it.source}\n    时间：{it.published}\n    链接：{it.url}\n    摘要：{it.summary or '（无摘要）'}"
        )
    return (
        f"领域：【{cat_name}】\n"
        f"以下是过去 {config.LOOKBACK_HOURS} 小时的候选新闻，请挑选最有价值的 "
        f"2-{config.MAX_ITEMS_PER_CATEGORY} 条，按上述 JSON 格式输出深度分析：\n\n"
        + "\n\n".join(material)
    )


def _parse_rows(raw: str, items: list[NewsItem]) -> list[AnalyzedItem]:
    rows = _extract_json(raw)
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


def _call_with_retry(caller, *args) -> str:
    """对单次 API 调用做退避重试；401/403 直接抛出不重试。"""
    for attempt in range(1, config.MAX_RETRIES + 1):
        try:
            return caller(*args)
        except RuntimeError as exc:
            code = str(exc)
            if code.startswith("FORBIDDEN") or code.startswith("EMPTY"):
                raise
            if code.startswith("RATE_LIMIT"):
                time.sleep(4 * attempt)
                continue
            if attempt < config.MAX_RETRIES:
                time.sleep(2 * attempt)
            else:
                raise
    raise RuntimeError("ALL_RETRIES_FAILED")


def analyze_all(api_key: str, categorized: dict[str, list[NewsItem]]) -> tuple[dict[str, list[AnalyzedItem]], dict]:
    """返回 (领域 -> 分析结果, 元信息含所用 provider/model 与降级标记)。"""
    result: dict[str, list[AnalyzedItem]] = {k: [] for k in categorized}
    info = {"models": [], "degraded": False, "errors": [], "provider": ""}

    # 构建可用provider列表：GEMINI_API_KEY 保持兼容，同时扫描其他免费 provider 的 key
    import os
    candidates = []
    for p in config.AI_PROVIDERS:
        key = api_key if p["env"] == "GEMINI_API_KEY" and api_key else os.getenv(p["env"], "").strip()
        if not key:
            continue
        for model in p["models"]:
            if p["protocol"] == "gemini":
                caller = _call_gemini_once
                args = (key, model)
            else:
                caller = _call_openai_once
                args = (p["endpoint"], key, model)
            candidates.append((p["name"], model, caller, args))

    if not candidates:
        info["degraded"] = True
        info["errors"].append("未配置任何 AI API Key（支持 GEMINI_API_KEY / ZHIPU_API_KEY / SILICONFLOW_API_KEY / OPENROUTER_API_KEY）")
        log.warning(info["errors"][0])
        return result, info

    # 逐个候选模型尝试，成功即返回；某个模型 401/403 立即切下一个（可能是换账号/key 的问题）
    for provider_name, model, caller, args in candidates:
        log.info("尝试 AI 服务：%s / %s", provider_name, model)
        cur: dict[str, list[AnalyzedItem]] = {k: [] for k in categorized}
        errs: list[str] = []
        hard_fail = False
        for cat in config.CATEGORIES:
            items = categorized.get(cat.key, [])
            if not items:
                continue
            try:
                raw = _call_with_retry(caller, *args, _build_prompt(cat.name, items))
                cur[cat.key] = _parse_rows(raw, items)
                log.info("  [%s] 分析完成 %d 条", cat.name, len(cur[cat.key]))
            except Exception as exc:  # noqa: BLE001
                msg = f"{provider_name}/{model}/{cat.key}: {str(exc)[:200]}"
                errs.append(msg)
                log.warning("  [%s] 分析失败：%s", cat.name, str(exc)[:200])
                if str(exc).startswith("FORBIDDEN"):
                    hard_fail = True
                    break
        info["models"].append(f"{provider_name}/{model}")
        if not hard_fail and not errs:
            info["provider"] = provider_name
            return cur, info
        info["errors"].extend(errs)
        if not hard_fail and cur and any(cur.values()):
            # 部分领域成功但非鉴权问题：返回已成功部分
            info["provider"] = provider_name
            info["degraded"] = True
            return cur, info

    info["degraded"] = True
    return result, info
