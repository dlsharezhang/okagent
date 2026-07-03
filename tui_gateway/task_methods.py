"""办公任务模式（task.*）—— 一句话目标 → LLM 编排工具链(plan IR) → 程序确定性执行 → 交付。

架构A 用在「任务编排」：模型只产"执行计划"、不跑代码；程序按**白名单工具**逐步执行、串接前后步输出、
并把计划展示给用户。对标豆包"办公任务模式"。把已有 8 个工具变成 agent 可一句话自主调用的积木。
工具在进程内经 server._methods 直接调用（同 dashboard 进程）。Ok Agent 功能，非上游。
"""
import json
import logging
import re

from tui_gateway.server import _err, _methods, _ok, method

logger = logging.getLogger(__name__)
_ERR_TASK = 6800

_TOOLS_DESC = """可用工具（每步选一个；前一步的文字输出可作后一步输入）：
- summarize：把文档或文字总结。输入：文件 或 文字。params: mode ∈ summary/keypoints/contract。
- polish：把文字润色成邮件/周报。输入：文字。params: kind ∈ email/weekly/general，tone ∈ formal/friendly/concise。
- ppt：把内容做成 PPT。输入：文字(作 PPT 素材，可空)。params: requirement(必填，描述做成什么样的PPT)，pages(可选)。
- ocr：从图片提取文字(可翻译)。输入：图片文件。params: translate ∈ none/zh/en。
- transcribe：音频/视频转文字/会议纪要。输入：音视频文件。params: minutes(true/false)。
- excel：按要求处理表格。输入：xlsx/csv 文件。params: request(处理要求文字)。"""

_TASK_SYS = (
    "你是办公任务编排助手。把用户的目标拆成一串可执行步骤，每步调用一个工具，串起来达成目标。\n"
    + _TOOLS_DESC
    + "\n\n只输出一个 JSON 对象（不要解释、不要 markdown 围栏）：\n"
    '{"steps": [{"tool": "summarize", "use_file": 0, "params": {"mode": "summary"}}, '
    '{"tool": "ppt", "use_prev_text": true, "params": {"requirement": "做成10页面向管理层的汇报", "pages": 10}}]}\n'
    "规则：\n"
    "- use_file:N → 用第 N 个上传文件作输入（从 0 开始）；use_prev_text:true → 用上一步文字输出作输入；都不填则用用户原始请求文字。\n"
    "- ocr/transcribe/excel 必须 use_file 指向合适文件；没有对应文件就别用该工具。\n"
    "- 步骤尽量少且能达成目标，不需要的工具不要加。只返回 JSON。"
)

_TOOL_RPC = {
    "summarize": "office.summarize",
    "polish": "office.polish",
    "ppt": "ppt.create",
    "ocr": "office.ocr",
    "transcribe": "office.transcribe",
    "excel": "office.excel",
}


def _plan(request, files):
    from agent.auxiliary_client import _read_main_model, _read_main_provider, call_llm

    fdesc = "\n".join(f"文件{i}: {f.get('filename') or '未命名'}" for i, f in enumerate(files)) or "（无上传文件）"
    resp = call_llm(
        messages=[{"role": "system", "content": _TASK_SYS},
                  {"role": "user", "content": f"用户目标：{request}\n附件：\n{fdesc}"}],
        provider=_read_main_provider(), model=_read_main_model(), max_tokens=1200,
    )
    t = (resp.choices[0].message.content or "").strip() if resp and resp.choices else ""
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\n", "", t)
        t = re.sub(r"\n```\s*$", "", t)
    i, j = t.find("{"), t.rfind("}")
    if i >= 0 and j > i:
        t = t[i:j + 1]
    obj = json.loads(t)
    steps = obj.get("steps") if isinstance(obj, dict) else None
    if not isinstance(steps, list) or not steps:
        raise ValueError("没规划出可执行步骤")
    return steps[:8]  # 防失控


def _call(name, params, rid):
    res = _methods[name](rid, params)
    if not isinstance(res, dict):
        raise RuntimeError("工具返回异常")
    if res.get("error"):
        raise RuntimeError(res["error"].get("message") or "执行失败")
    return res.get("result") or {}


@method("task.run")
def _(rid, params: dict) -> dict:
    """一句话目标(+附件) → 规划工具链 → 逐步执行 → 返回 计划 + 各步结果 + 交付物。"""
    p = params or {}
    request = (p.get("request") or "").strip()
    if not request:
        return _err(rid, _ERR_TASK + 1, "请描述要完成的任务")
    files = [f for f in (p.get("files") or []) if isinstance(f, dict) and f.get("data_b64")]

    try:
        steps = _plan(request, files)
    except Exception as e:  # noqa: BLE001
        logger.exception("task 规划失败")
        return _err(rid, _ERR_TASK + 2, f"理解任务失败：{' '.join(str(e).split())[:160]}")

    def _file(idx):
        return files[idx] if isinstance(idx, int) and 0 <= idx < len(files) else None

    prev_text = ""
    results, deliverables = [], []
    for st in steps:
        tool = (st or {}).get("tool")
        sp = st.get("params") or {}
        rpc = _TOOL_RPC.get(tool)
        if not rpc:
            results.append({"tool": tool or "?", "ok": False, "note": "未知工具，跳过"})
            continue
        f = _file(st.get("use_file"))
        text_in = prev_text if st.get("use_prev_text") else request
        try:
            if tool == "summarize":
                pr = {"mode": sp.get("mode", "summary")}
                pr.update({"filename": f.get("filename"), "data_b64": f.get("data_b64")}) if f else pr.update({"text": text_in})
                prev_text = _call(rpc, pr, rid).get("summary", "")
                results.append({"tool": "总结", "ok": True, "preview": prev_text[:120]})
            elif tool == "polish":
                pr = {"text": text_in, "kind": sp.get("kind", "general"), "tone": sp.get("tone", "formal"),
                      "length": sp.get("length", "keep"), "lang": sp.get("lang", "keep")}
                prev_text = _call(rpc, pr, rid).get("text", "")
                results.append({"tool": "润色", "ok": True, "preview": prev_text[:120]})
            elif tool == "ocr":
                pr = {"translate": sp.get("translate")}
                if f:
                    pr.update({"filename": f.get("filename"), "data_b64": f.get("data_b64")})
                r = _call(rpc, pr, rid)
                prev_text = r.get("translation") or r.get("text") or ""
                results.append({"tool": "截图取字", "ok": True, "preview": prev_text[:120]})
            elif tool == "transcribe":
                pr = {"minutes": bool(sp.get("minutes", True))}
                if f:
                    pr.update({"filename": f.get("filename"), "data_b64": f.get("data_b64")})
                r = _call(rpc, pr, rid)
                prev_text = r.get("minutes") or r.get("transcript") or ""
                results.append({"tool": "录音转写", "ok": True, "preview": prev_text[:120]})
            elif tool == "excel":
                pr = {"request": sp.get("request") or request}
                if f:
                    pr.update({"filename": f.get("filename"), "data_b64": f.get("data_b64")})
                r = _call(rpc, pr, rid)
                deliverables.append({"kind": "excel", "filename": "处理结果.xlsx", "xlsx_b64": r.get("xlsx_b64")})
                results.append({"tool": "Excel", "ok": True, "preview": f"{r.get('total_rows', '?')} 行结果"})
            elif tool == "ppt":
                pr = {"requirement": sp.get("requirement") or request, "pages": sp.get("pages")}
                if prev_text:
                    pr["source_text"] = prev_text
                deck = _call(rpc, pr, rid).get("deck") or {}
                deliverables.append({"kind": "ppt", "deck_id": deck.get("id"), "title": deck.get("title"),
                                     "slide_count": deck.get("slide_count")})
                results.append({"tool": "PPT", "ok": True, "preview": f"《{deck.get('title')}》{deck.get('slide_count')} 页"})
        except Exception as e:  # noqa: BLE001
            logger.exception("task 步骤失败：%s", tool)
            results.append({"tool": tool, "ok": False, "note": " ".join(str(e).split())[:120]})

    if not any(r.get("ok") for r in results):
        return _err(rid, _ERR_TASK + 3, "任务执行失败，请换种说法或检查附件")
    return _ok(rid, {"steps": steps, "results": results, "deliverables": deliverables, "final_text": prev_text[:4000]})
