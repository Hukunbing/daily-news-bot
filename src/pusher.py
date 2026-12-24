"""WxPusher 极简推送（SPT）：分片发送、重试、错误码处理、脱敏日志。"""
from __future__ import annotations

import logging
import time

import requests

from . import config

log = logging.getLogger("pusher")

SIMPLE_PUSH_URL = "https://wxpusher.zjiecode.com/api/send/message/simple-push"


def _mask_spt(spt: str) -> str:
    if len(spt) <= 10:
        return "***"
    return spt[:6] + "***" + spt[-4:]


def _send_once(spt: str, content: str, summary: str) -> dict:
    body = {
        "spt": spt,
        "content": content,
        "contentType": 2,   # HTML（body 内部内容）
        "summary": summary[:100],
    }
    resp = requests.post(
        SIMPLE_PUSH_URL,
        json=body,
        timeout=config.REQUEST_TIMEOUT,
        headers={"Content-Type": "application/json"},
    )
    resp.raise_for_status()
    return resp.json()


def push_html(spt: str, messages: list[str], summary: str = "每日深度新闻日报") -> bool:
    """逐段推送，全部成功返回 True。对网络错误与限流自动重试。"""
    if not spt:
        log.error("缺少 WXPUSHER_SPT，无法推送")
        return False
    log.info("使用 SPT %s 推送 %d 段消息", _mask_spt(spt), len(messages))
    all_ok = True
    for idx, content in enumerate(messages, 1):
        part_summary = summary if len(messages) == 1 else f"{summary}（{idx}/{len(messages)}）"
        sent = False
        for attempt in range(1, config.MAX_RETRIES + 1):
            try:
                data = _send_once(spt, content, part_summary)
                code = data.get("code")
                # 顶层 code=1000 表示受理；也兼容返回 data 列表逐项校验
                targets = data.get("data") or []
                target_ok = all(t.get("code") == 1000 for t in targets) if targets else True
                if code == 1000 and target_ok:
                    log.info("第 %d/%d 段推送受理成功", idx, len(messages))
                    sent = True
                    break
                log.warning("第 %d 段返回异常 code=%s msg=%s", idx, code, data.get("msg"))
                # 1001 内容超限等不可通过重试解决
                if code in (1001, 1003, 1004):
                    break
                time.sleep(2 * attempt)
            except Exception as exc:  # noqa: BLE001
                log.warning("第 %d 段推送异常（第 %d 次）：%s", idx, attempt, exc)
                time.sleep(2 * attempt)
        if not sent:
            all_ok = False
    return all_ok
