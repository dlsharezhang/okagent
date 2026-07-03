"""网页摄入（#32）：抓正文 + 辅助 LLM 翻译入库 + 摘要/核心价值。

策略：跨语言检索的成本前移到摄入——英文网页摄入时翻译成中文入库，检索直接吃现有
中文栈，原文靠保留的 URL 跳转。翻译复用 agent.auxiliary_client.call_llm
（task=web_extract，读用户已配置的 provider），不引入新的 LLM 接入。
"""
import json
import logging

logger = logging.getLogger(__name__)

# 单次送翻译的正文上限（控制 token；超长截断，MVP 不分段，分段翻译留后续）。
_MAX_TRANSLATE_CHARS = 20000

_BRIEF_SYSTEM = (
    "你是中文知识库整理助手。把给定网页正文整理成中文知识条目，严格只输出 JSON 对象："
    '{"translated":"<正文的中文全文翻译；若原文已是中文则做规范化整理。完整保留事实、'
    "数字、术语、结构，不要概括或省略细节>\",\"summary\":\"<一句话摘要>\","
    '"core_value":"<这篇文章的核心价值：能用来解决什么问题、适用什么场景>"}。'
    "只输出 JSON，不要额外说明、不要代码块标记。"
)


_DOC_SUMMARY_SYSTEM = (
    "你是中文知识库整理助手。给定一篇文档的正文，提炼成检索用的文档级摘要，"
    "严格只输出 JSON 对象："
    '{"summary":"<约250字：这篇文档是关于什么的、规定/涵盖了哪些核心事项、'
    '适用范围，便于在"有哪些/总结/涵盖哪些方面"类问题里代表本文档>",'
    '"key_points":["<该文档涉及的主要方面/条目，每条用"方面：简要说明"的半句'
    '形式（如"内容生成限制：禁止恶意代码、武器制造、用药剂量指导"），'
    '按信息密度给 5~12 条>"]}。'
    "只输出 JSON，不要额外说明、不要代码块标记。"
)

# 送摘要的正文上限（控 token；文档摘要看全局结构，截断头部即可）。
_MAX_SUMMARY_CHARS = 12000


def summarize_document(text: str, timeout: float = 120.0) -> dict:
    """辅助 LLM：把文档正文提炼成文档级摘要 + 主要方面清单（分层检索的文档摘要层）。
    返回 {summary, key_points}；失败/非 JSON 时 summary 空（调用方降级用标题兜底）。"""
    from agent.auxiliary_client import call_llm, _read_main_model, _read_main_provider

    if not text or not text.strip():
        return {"summary": "", "key_points": []}
    messages = [
        {"role": "system", "content": _DOC_SUMMARY_SYSTEM},
        {"role": "user", "content": text[:_MAX_SUMMARY_CHARS]},
    ]
    # provider+model 解析同 translate_and_brief（用主对话 provider，避开 aux 任务在
    # Codex 账号下 fallback 不兼容 deepseek 的坑，见经验 C11）。
    resp = call_llm(
        provider=_read_main_provider(),
        model=_read_main_model(),
        messages=messages,
        temperature=0.2,
        max_tokens=1600,
        timeout=timeout,
    )
    content = (resp.choices[0].message.content or "").strip()
    if content.startswith("```"):
        parts = content.split("```")
        if len(parts) >= 2:
            content = parts[1]
        content = content.removeprefix("json").strip()
    try:
        data = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        logger.warning("doc summary: 结果非 JSON，摘要置空降级")
        return {"summary": "", "key_points": []}
    kps = data.get("key_points") or []
    if not isinstance(kps, list):
        kps = []
    return {
        "summary": (data.get("summary") or "").strip(),
        "key_points": [str(k).strip() for k in kps if str(k).strip()][:12],
    }


_REWRITE_SYSTEM = (
    "你是知识库检索查询改写助手。把用户的问题改写成 2~4 个更适合检索系统命中的查询，"
    "手段：①术语标准化（口语→规范词，如“工资条”→“薪酬 工资构成”）；②补全省略的主体/"
    "限定；③一问多意图时拆成多条；④同义/近义扩展。严格只输出 JSON 字符串数组，"
    '如 ["查询1","查询2"]，每条是独立的检索查询（短语即可、不要整句、不要解释），'
    "不要输出原问题本身、不要代码块标记。"
)


def rewrite_query(query: str, timeout: float = 30.0) -> list:
    """辅助 LLM：把用户问题改写成多个标准化检索查询（#32 查询改写，提升非标准问法的召回）。
    返回改写列表（不含原查询）；失败/无 provider 返回 []（调用方退回仅用原查询）。"""
    from agent.auxiliary_client import call_llm, _read_main_model, _read_main_provider

    q = (query or "").strip()
    if not q or len(q) < 2:
        return []
    messages = [
        {"role": "system", "content": _REWRITE_SYSTEM},
        {"role": "user", "content": q},
    ]
    try:
        resp = call_llm(
            provider=_read_main_provider(),
            model=_read_main_model(),
            messages=messages,
            temperature=0.3,
            max_tokens=400,
            timeout=timeout,
        )
    except Exception as exc:
        logger.warning("query rewrite 调用失败，退回原查询: %s", exc)
        return []
    content = (resp.choices[0].message.content or "").strip()
    if content.startswith("```"):
        parts = content.split("```")
        if len(parts) >= 2:
            content = parts[1]
        content = content.removeprefix("json").strip()
    try:
        arr = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        logger.warning("query rewrite 结果非 JSON，退回原查询")
        return []
    if not isinstance(arr, list):
        return []
    out, seen = [], {q}
    for item in arr:
        s = str(item).strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out[:4]


_OPTIMIZE_SYSTEM = (
    "你是提问优化助手。把用户输入的问题改写得更清晰、完整、易于理解和检索回答："
    "补全省略的主体与背景、术语规范化、消除歧义、必要时合并或拆分意图，但**严格保持"
    "用户原意**，不要新增用户没提的需求、不要回答问题本身、不要寒暄。只输出优化后的"
    "问题文本（一段，可含换行），不要任何解释或前后缀、不要代码块标记。"
)


def optimize_prompt(text: str, timeout: float = 30.0) -> str:
    """辅助 LLM：把用户问题优化成更清晰易答的提问（聊天框"优化提问"按钮，#37 用户按需触发）。
    返回优化后的文本；失败/无 provider 返回原文（调用方据此提示"未变化"）。"""
    from agent.auxiliary_client import call_llm, _read_main_model, _read_main_provider

    src = (text or "").strip()
    if not src:
        return ""
    try:
        resp = call_llm(
            provider=_read_main_provider(),
            model=_read_main_model(),
            messages=[
                {"role": "system", "content": _OPTIMIZE_SYSTEM},
                {"role": "user", "content": src[:4000]},
            ],
            temperature=0.3,
            max_tokens=800,
            timeout=timeout,
        )
    except Exception as exc:
        logger.warning("prompt optimize 调用失败，返回原文: %s", exc)
        return src
    out = (resp.choices[0].message.content or "").strip()
    if out.startswith("```"):
        parts = out.split("```")
        if len(parts) >= 2:
            out = parts[1].strip()
    return out or src


def fetch_web(url: str) -> dict:
    """trafilatura 抓网页正文。返回 {title, text}；失败 raise ValueError（中文）。"""
    import trafilatura

    downloaded = trafilatura.fetch_url(url)
    if not downloaded:
        raise ValueError("无法访问该网址（网络不通或被反爬/登录墙拦截）")
    text = trafilatura.extract(downloaded, include_comments=False, include_tables=True)
    if not text or not text.strip():
        raise ValueError("未能从网页提取到正文内容（可能是动态渲染页或纯图片页）")
    meta = trafilatura.extract_metadata(downloaded)
    title = (getattr(meta, "title", "") if meta else "") or url
    return {"title": title.strip(), "text": text.strip()}


def translate_and_brief(text: str, timeout: float = 180.0) -> dict:
    """辅助 LLM：全文翻译成中文 + 一句话摘要 + 核心价值。
    返回 {translated, summary, core_value}；非 JSON 时整体作译文兜底。"""
    from agent.auxiliary_client import call_llm, _read_main_model, _read_main_provider

    messages = [
        {"role": "system", "content": _BRIEF_SYSTEM},
        {"role": "user", "content": text[:_MAX_TRANSLATE_CHARS]},
    ]
    # 用主对话的 provider+model（同源、自洽、当前可用）。不用辅助任务（title_generation 等）的
    # 解析——本机 Codex 账号下 aux_model_for_provider 为空，aux 任务会 fallback 到不兼容的
    # deepseek 默认模型，经 Codex 账号调用即 400（实测）。
    resp = call_llm(
        provider=_read_main_provider(),
        model=_read_main_model(),
        messages=messages,
        temperature=0.2,
        max_tokens=8000,
        timeout=timeout,
    )
    content = (resp.choices[0].message.content or "").strip()
    # 容忍 ```json ... ``` 包裹
    if content.startswith("```"):
        parts = content.split("```")
        if len(parts) >= 2:
            content = parts[1]
        content = content.removeprefix("json").strip()
    try:
        data = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        logger.warning("web ingest: 翻译结果非 JSON，整体作译文兜底")
        data = {"translated": content or text, "summary": "", "core_value": ""}
    return {
        "translated": (data.get("translated") or text).strip(),
        "summary": (data.get("summary") or "").strip(),
        "core_value": (data.get("core_value") or "").strip(),
    }
