"""论文写作（paper.*）—— 工具技能模块「论文写作」工具：上传源材料 → 大纲 IR → 逐节起草 → 导出 Word。

架构A：LLM 只产**结构化论文 IR**（中英文标题/摘要/关键词、多级章节、要素占位），程序逐节起草并用
python-docx 确定性渲染成期刊格式 .docx，**不让模型拼文件**。正文**严格基于上传源材料**（防编造）；
参考文献必须真实（用户提供或联网检索核对，模型臆造的标注「待核实」）。Ok Agent 功能，非上游。
"""
import base64
import json
import logging
import re
import time

from tui_gateway.server import _err, _ok, method

logger = logging.getLogger(__name__)

_ERR_PAPER = 7100  # paper.* 错误码命名空间


def _material_text(p: dict) -> str:
    """取源材料文本：直接给 text，或给 filename+data_b64 由后端解析（复用 office 的提取器）。"""
    if isinstance(p.get("text"), str) and p["text"].strip():
        return p["text"]
    b64 = p.get("data_b64")
    if isinstance(b64, str) and b64:
        if b64.startswith("data:"):
            b64 = b64.split(",", 1)[-1]
        from tui_gateway.office_tools import _extract_text

        return _extract_text(p.get("filename") or "", base64.b64decode(b64))
    return ""


def _parse_json(out: str) -> dict:
    out = out.strip()
    if out.startswith("```"):
        out = re.sub(r"^```[a-zA-Z]*\n", "", out)
        out = re.sub(r"\n```\s*$", "", out)
    i, j = out.find("{"), out.rfind("}")
    if i >= 0 and j > i:
        out = out[i:j + 1]
    return json.loads(out)


_OUTLINE_SYS = """你是中文学术论文（面向普通期刊/行业刊，如《中国标准化》国家电网增刊一类）的写作规划助手。
依据用户给的【源材料】和【写作方向】，规划一篇结构严谨的论文，输出 JSON（仅 JSON，无多余文字）：
{
  "title_cn": "中文标题（紧扣方向、点明主题，20字内为宜）",
  "title_en": "对应英文标题",
  "keywords_cn": ["3-6个中文关键词"],
  "keywords_en": ["对应英文关键词"],
  "abstract_cn": "中文摘要（200-300字：背景与问题、做法/方法、结果/价值，凝练不空泛）",
  "abstract_en": "对应英文摘要",
  "sections": [
    {"num":"1","level":1,"heading":"一级标题（如 绪论 / 引言）","points":["该节要点1","要点2"]},
    {"num":"1.1","level":2,"heading":"二级标题","points":["要点"]},
    {"num":"1.1.1","level":3,"heading":"三级标题(可选)","points":["要点"]}
  ]
}
要求：
- 结构按论文常规：绪论/引言(研究背景·问题·意义·思路) → 现状/理论/背景分析 → 核心方法与实践(主体,占篇幅最大,层级细到二三级) → 应用/效果/对比 → 结论与展望。
- **章节内容必须能从源材料中找到依据**，points 是该节要写的真实要点（基于源材料），不要规划源材料里没有的内容。
- 标题用中文学术风格、可含多级（1 / 1.1 / 1.1.1）；只输出 JSON。"""


@method("paper.outline")
def _(rid, params: dict) -> dict:
    """源材料 + 写作方向 → 论文 IR（中英文标题/摘要/关键词 + 多级章节大纲）。"""
    p = params or {}
    direction = (p.get("direction") or p.get("requirement") or "").strip()
    if not direction:
        return _err(rid, _ERR_PAPER + 1, "请填写论文写作方向/主题")
    try:
        material = _material_text(p)
    except Exception as e:  # noqa: BLE001
        return _err(rid, _ERR_PAPER + 2, f"源材料解析失败：{' '.join(str(e).split())[:160]}")
    if not material.strip():
        return _err(rid, _ERR_PAPER + 3, "请提供源材料（上传文件或粘贴文本）")

    from tui_gateway.office_tools import _llm_text

    # provider 链路对单次"长生成"有约 60s 连接超时（实测 outline 跑满 ~60s 即被掐断）；
    # 故把输入与生成都收小，让单次调用稳进 60s 墙内（踩坑见 docs/工具模块踩坑与经验）。
    mat = material[:7000]
    user = f"【写作方向】{direction}\n\n【源材料（据此规划，勿超出材料编造）】\n{mat}"
    try:
        ir = _parse_json(_llm_text(_OUTLINE_SYS, user, max_tokens=1300))
    except Exception as e:  # noqa: BLE001
        logger.exception("paper.outline 解析失败")
        return _err(rid, _ERR_PAPER + 4, f"生成大纲失败：{' '.join(str(e).split())[:160]}")
    secs = ir.get("sections")
    if not isinstance(secs, list) or not secs:
        return _err(rid, _ERR_PAPER + 5, "未生成有效章节大纲，请调整方向后重试")
    # 同时回传提取后的源材料文本，逐节起草时复用（免重复上传文件）。
    return _ok(rid, {"paper": ir, "material": mat})


# 去 AI 腔写作约束（生成期 + 后处理 naturalize 共用）。定位：自然化润色、不改事实，非规避检测。
_ANTI_AI = (
    "【去 AI 腔（务必在不改变事实、数据、引用与论点的前提下做到）】"
    "①少用机械的起承转合词（如「首先/其次/再者/最后/综上所述/总而言之」），改用自然衔接或直接陈述，连接词不要密集；"
    "②长短句结合、句式多样，避免整段排比、对称堆叠与节奏雷同；"
    "③不用空泛套话（如「有效提升」「极大优化」「具有重要意义」「奠定坚实基础」「提供有力支撑」之类），"
    "改成具体、有信息量的表述；④有取舍、突出重点，不面面俱到地罗列；段落开头不要每段都用同一模式；"
    "⑤保持中文学术规范与专业度，不口语化、不夸张、不堆砌形容词。"
)

_DRAFT_SYS = """你是中文学术论文写作助手。给你论文整体大纲、当前要写的某一节、以及【源材料】，
请写出**这一节的正文**（只写本节，不要写别节、不要重复小标题）。要求：
- 内容**严格基于源材料**，可归纳提炼、组织成学术语言，但**不得编造源材料中没有的事实、数据、指标**；源材料没提的具体数字一律不杜撰。
- 学术、客观、连贯；与论文整体方向一致；术语规范。
- """ + _ANTI_AI + """
- 篇幅约 {words} 字；只输出该节正文文本（不带标题、不带 markdown 符号）。"""


_NATURALIZE_SYS = (
    "你是中文学术编辑。请在**完全不改变事实、数据、引用、论点与专业术语**的前提下，把给定的论文文字改写得更自然、"
    "更像人写的、降低机器腔。" + _ANTI_AI +
    "改写须保持原意、学术规范与篇幅大致相当，不得新增原文没有的信息，不得删改数据与引用。只输出改写后的正文，不要解释、不加标题。"
)


@method("paper.draft_section")
def _(rid, params: dict) -> dict:
    """基于大纲 + 源材料，起草某一节的正文（严格依材料、不编造）。"""
    p = params or {}
    paper = p.get("paper") if isinstance(p.get("paper"), dict) else None
    num = str(p.get("num") or "").strip()
    if not paper or not num:
        return _err(rid, _ERR_PAPER + 6, "缺少大纲或章节编号")
    sec = next((s for s in (paper.get("sections") or []) if str(s.get("num")) == num), None)
    if not sec:
        return _err(rid, _ERR_PAPER + 7, f"章节不存在：{num}")
    try:
        material = _material_text(p)
    except Exception as e:  # noqa: BLE001
        return _err(rid, _ERR_PAPER + 8, f"源材料解析失败：{' '.join(str(e).split())[:160]}")

    from tui_gateway.office_tools import _llm_text

    words = int(p.get("words") or 500)
    outline_brief = "；".join(f"{s.get('num')} {s.get('heading')}" for s in (paper.get("sections") or []))
    points = "、".join(sec.get("points") or [])
    user = (
        f"【论文标题】{paper.get('title_cn', '')}\n【整体大纲】{outline_brief}\n\n"
        f"【当前要写的节】{num} {sec.get('heading')}\n【本节要点】{points}\n\n"
        f"【源材料】\n{material[:8000]}"
    )
    try:
        body = _llm_text(_DRAFT_SYS.format(words=words), user, max_tokens=max(900, words * 3))
    except Exception as e:  # noqa: BLE001
        logger.exception("paper.draft_section 失败")
        return _err(rid, _ERR_PAPER + 9, f"起草失败：{' '.join(str(e).split())[:160]}")
    return _ok(rid, {"num": num, "heading": sec.get("heading"), "body": body.strip()})


@method("paper.naturalize")
def _(rid, params: dict) -> dict:
    """去 AI 味：在不改事实/数据/引用的前提下，把一段正文自然化改写、降低机器腔。"""
    p = params or {}
    text = (p.get("text") or "").strip()
    if not text:
        return _err(rid, _ERR_PAPER + 12, "请提供要改写的正文")
    from tui_gateway.office_tools import _llm_text

    try:
        out = _llm_text(_NATURALIZE_SYS, text, max_tokens=max(900, int(len(text) * 1.6)))
    except Exception as e:  # noqa: BLE001
        logger.exception("paper.naturalize 失败")
        return _err(rid, _ERR_PAPER + 13, f"自然化改写失败：{' '.join(str(e).split())[:160]}")
    return _ok(rid, {"text": out.strip(), "original_len": len(text), "new_len": len(out.strip())})


# ── 导出 .docx（期刊格式：中英文要素 + 多级标题 + 参考文献 + 作者简介）────────────────────────

def _set_font(run, name="宋体", size=None, bold=None):
    from docx.oxml.ns import qn

    run.font.name = name
    rpr = run._element.get_or_add_rPr()
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        from docx.oxml import OxmlElement

        rf = OxmlElement("w:rFonts")
        rpr.append(rf)
    for a in ("w:eastAsia", "w:ascii", "w:hAnsi"):
        rf.set(qn(a), name)
    if size is not None:
        from docx.shared import Pt

        run.font.size = Pt(size)
    if bold is not None:
        run.font.bold = bold


def _render_docx(paper: dict):
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "宋体"
    from docx.oxml.ns import qn
    from docx.shared import Pt

    normal.element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
    normal.font.size = Pt(10.5)

    def para(text, *, align=None, size=10.5, bold=False, font="宋体", space_before=0, space_after=4):
        pr = doc.add_paragraph()
        if align:
            pr.alignment = align
        pr.paragraph_format.space_before = Pt(space_before)
        pr.paragraph_format.space_after = Pt(space_after)
        if text:
            _set_font(pr.add_run(text), name=font, size=size, bold=bold)
        return pr

    C = WD_ALIGN_PARAGRAPH.CENTER
    # 标题块
    para(paper.get("title_cn", ""), align=C, size=16, bold=True, font="黑体", space_before=6, space_after=6)
    authors = paper.get("authors") or paper.get("author_line") or ""
    if isinstance(authors, list):
        authors = "，".join(a.get("name", a) if isinstance(a, dict) else str(a) for a in authors)
    para(authors, align=C, size=12)
    para(paper.get("affiliation_cn", ""), align=C, size=9)
    # 中文摘要/关键词
    ab = para("", space_after=4)
    _set_font(ab.add_run("摘  要："), bold=True)
    _set_font(ab.add_run(paper.get("abstract_cn", "")))
    kw = para("", space_after=8)
    _set_font(kw.add_run("关键词："), bold=True)
    _set_font(kw.add_run("；".join(paper.get("keywords_cn") or [])))
    # 英文块
    if paper.get("title_en"):
        para(paper.get("title_en", ""), align=C, size=12, bold=True, font="Times New Roman")
    if paper.get("affiliation_en"):
        para(paper.get("affiliation_en", ""), align=C, size=9, font="Times New Roman")
    if paper.get("abstract_en"):
        ae = para("", space_after=4)
        _set_font(ae.add_run("Abstract: "), name="Times New Roman", bold=True)
        _set_font(ae.add_run(paper.get("abstract_en", "")), name="Times New Roman")
    if paper.get("keywords_en"):
        ke = para("", space_after=8)
        _set_font(ke.add_run("Key words: "), name="Times New Roman", bold=True)
        _set_font(ke.add_run("; ".join(paper.get("keywords_en") or [])), name="Times New Roman")
    if paper.get("fund"):
        para(f"基金项目：{paper['fund']}", size=9)

    # 正文：按 section 渲染（多级标题 + body）
    hsize = {1: 13, 2: 11.5, 3: 10.5}
    for s in paper.get("sections") or []:
        lvl = int(s.get("level") or 1)
        head = f"{s.get('num', '')} {s.get('heading', '')}".strip()
        para(head, size=hsize.get(lvl, 10.5), bold=True, font="黑体",
             space_before=8 if lvl == 1 else 4, space_after=3)
        body = (s.get("body") or "").strip()
        for seg in [x for x in body.split("\n") if x.strip()]:
            p = para("", space_after=4)
            p.paragraph_format.first_line_indent = Pt(21)
            _set_font(p.add_run(seg.strip()))

    # 参考文献
    refs = paper.get("references") or []
    if refs:
        para("参考文献", size=13, bold=True, font="黑体", space_before=10, space_after=3)
        for i, r in enumerate(refs, 1):
            txt = r if isinstance(r, str) else (r.get("raw") or "")
            txt = txt.strip()
            if not re.match(r"^\[\d+\]", txt):
                txt = f"[{i}] {txt}"
            para(txt, size=9)

    # 作者简介 / 联系方式 / 声明
    if paper.get("author_bio"):
        bp = para("", size=9, space_before=8)
        _set_font(bp.add_run("作者简介："), size=9, bold=True)
        _set_font(bp.add_run(paper["author_bio"]), size=9)
    if paper.get("contact"):
        para(f"联系方式：{paper['contact']}", size=9)
    if paper.get("note"):
        para(paper["note"], size=8)
    return doc


@method("paper.export")
def _(rid, params: dict) -> dict:
    """论文 IR（含各节 body、作者要素、参考文献）→ 渲染期刊格式 .docx，落盘并返回。"""
    p = params or {}
    paper = p.get("paper") if isinstance(p.get("paper"), dict) else None
    if not paper or not paper.get("sections"):
        return _err(rid, _ERR_PAPER + 10, "缺少论文内容")
    try:
        import io

        doc = _render_docx(paper)
        buf = io.BytesIO()
        doc.save(buf)
        data = buf.getvalue()
    except Exception as e:  # noqa: BLE001
        logger.exception("paper.export 渲染失败")
        return _err(rid, _ERR_PAPER + 11, f"导出失败：{' '.join(str(e).split())[:160]}")

    path = ""
    try:
        from hermes_constants import get_hermes_home

        pdir = get_hermes_home() / "papers"
        pdir.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^\w一-鿿-]+", "_", (paper.get("title_cn") or "论文"))[:40]
        path = str(pdir / f"{safe}_{int(time.time())}.docx")
        with open(path, "wb") as f:
            f.write(data)
    except Exception:  # noqa: BLE001
        path = ""

    return _ok(rid, {
        "filename": f"{(paper.get('title_cn') or '论文')}.docx",
        "docx_b64": base64.b64encode(data).decode(),
        "path": path,
        "size": len(data),
    })
