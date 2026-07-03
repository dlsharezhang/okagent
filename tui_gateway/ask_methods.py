"""Quick-ask JSON-RPC method (ask.*) — bare LLM call for the「问AI」panel.

``ask.complete`` wraps ``agent.auxiliary_client.call_llm``: NO SOUL persona,
skills, tools, KB, or main conversation history — only a light teaching system
prompt plus the panel's own messages (the frontend passes the whole ephemeral
conversation each turn, so multi-turn context is carried without any agent
context). Registered by importing this module from ``tui_gateway.server``.
Ok Agent feature — not upstream.
"""
import logging
import re

from tui_gateway.server import _err, _ok, method

logger = logging.getLogger(__name__)

_ERR_ASK = 6400  # error code namespace for ask.* methods

_TEACH_SYSTEM = (
    "你是学习助手。用通俗中文解释 / 讲解用户给的内容，帮助理解；必要时举例或类比；"
    "不确定就说不确定，不要编造。"
)

# 软上限：本面板是临时速记对话，不需要无限上下文；只保留最近 N 轮防失控。
_MAX_MESSAGES = 30


def _friendly_error(e: Exception) -> str:
    """把 provider 原始报错（多为英文）翻成面向用户的中文提示。

    通知标题已是「问AI 调用失败」，这里只返回简洁的原因，不再加前缀。
    """
    msg = str(e)
    low = msg.lower()
    status = str(getattr(e, "status_code", "") or getattr(e, "code", "") or "")

    # 用量 / 额度上限（如 ChatGPT·Codex plus 套餐 429 usage_limit_reached）
    if "usage_limit_reached" in low or ("usage" in low and "limit" in low):
        m = re.search(r"resets_in_seconds['\"]?\s*[:=]\s*(\d+)", msg)
        when = f"约 {max(1, round(int(m.group(1)) / 60))} 分钟后恢复" if m else "请稍后再试"
        return f"当前模型的使用额度已用尽，{when}。可在底部状态栏切换其它模型 / Provider 后再问。"

    # 限流
    if status == "429" or "rate limit" in low or "too many requests" in low:
        return "请求太频繁或触发限流，请稍后再试。"

    # 鉴权
    if status in ("401", "403") or "unauthor" in low or "invalid api key" in low or "authentication" in low:
        return "鉴权失败：当前模型的 Provider 凭据无效或已过期，请到「设置」重新登录 / 配置后再问。"

    # 超时 / 网络
    if "timed out" in low or "timeout" in low or "connection error" in low or "connection aborted" in low:
        return "请求超时或网络异常，请稍后重试。"

    # 兜底：中文提示 + 截断的原始信息便于排查
    raw = " ".join(msg.split())
    if len(raw) > 160:
        raw = raw[:160] + "…"
    return f"调用失败：{raw}"


@method("ask.complete")
def _(rid, params: dict) -> dict:
    """裸 LLM 调用：[教学 system] + 前端传来的多轮 messages → call_llm → 回答。"""
    raw = (params or {}).get("messages")
    if not isinstance(raw, list) or not raw:
        return _err(rid, _ERR_ASK + 1, "缺少 messages")

    messages = []
    for m in raw:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        content = m.get("content")
        if role in ("user", "assistant", "system") and isinstance(content, str) and content.strip():
            messages.append({"role": role, "content": content})
    if not messages:
        return _err(rid, _ERR_ASK + 1, "messages 为空")
    messages = messages[-_MAX_MESSAGES:]

    try:
        from agent.auxiliary_client import _read_main_model, _read_main_provider, call_llm

        resp = call_llm(
            messages=[{"role": "system", "content": _TEACH_SYSTEM}, *messages],
            provider=_read_main_provider(),
            model=_read_main_model(),
            max_tokens=2000,
        )
        content = (resp.choices[0].message.content or "") if resp and resp.choices else ""
        return _ok(rid, {"content": content})
    except Exception as e:
        logger.exception("ask.complete failed")
        return _err(rid, _ERR_ASK, _friendly_error(e))
