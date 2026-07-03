"""PPT 自动制作（ppt.*）—— 一句话/大纲 → LLM 生成 Deck IR(严格 JSON) → python-pptx 确定性渲染 → .pptx。

基于调研报告推荐「架构 A」：不让模型直接写 pptx，而是模型产出结构化中间表示(Deck IR)、
程序确定性渲染——可控、可调试、可沉淀版式。Ok Agent 功能，非上游。

落盘 ``${HERMES_HOME}/ppt/<deck-id>/``：
    deck.json   Deck IR + 元信息
    <title>.pptx 可编辑成品

MVP 范围（用户拍板·选项1）：输入一句话或粘贴大纲 → 内置商务蓝主题 + 6 版式
（封面/目录/章节/要点/对比/结论）。图表/配图/视觉 QA 归后续（#106/#107）。
"""
import base64
import datetime
import json
import logging
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from tui_gateway.server import _err, _ok, method

logger = logging.getLogger(__name__)

_ERR_PPT = 6600  # ppt.* 错误码命名空间
_ID_RE = re.compile(r"[A-Za-z0-9_\-]+")


# ── 落盘 ──────────────────────────────────────────────────────────────────
def _ppt_root() -> Path:
    from hermes_constants import get_hermes_home

    root = get_hermes_home() / "ppt"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_id(v: Any) -> Optional[str]:
    return v if isinstance(v, str) and v and _ID_RE.fullmatch(v) else None


def _new_id() -> str:
    return "deck_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]


def _deck_dir(deck_id: str) -> Path:
    d = _ppt_root() / deck_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _sanitize_filename(s: str) -> str:
    s = re.sub(r'[\\/:\*\?"<>\|\n\r\t]', " ", s or "").strip()
    s = re.sub(r"\s+", " ", s)
    return (s[:40] or "演示文稿")


def _clip(s: str, n: int) -> str:
    """生成期质检：过长文本截断加省略号，防止单页溢出/叠字（#107）。"""
    s = str(s)
    return s if len(s) <= n else s[: n - 1] + "…"


def _num_list(vals, n: int):
    """把图表数据强转成 n 个浮点（不足补 0、多余截断）。"""
    out = []
    for v in vals or []:
        try:
            out.append(float(v))
        except (TypeError, ValueError):
            out.append(0.0)
    out = out[:n]
    return out + [0.0] * (n - len(out))


# ── Deck IR 生成（LLM）────────────────────────────────────────────────────
# 严格 JSON schema：模型只产内容与结构，几何/渲染交给程序。每页一个核心结论 + 3-5 要点。
_DECK_SYSTEM = """你是专业的演示文稿（PPT）内容策划。根据用户需求，输出一份「结论先行、逻辑清晰」的幻灯片大纲。
只输出一个严格的 JSON 对象（不要任何解释、不要 markdown 代码围栏），schema 如下：

{
  "title": "整份PPT标题（简洁有力）",
  "subtitle": "副标题/一句话主旨",
  "audience": "受众（如 管理层/客户/同事）",
  "slides": [
    {"type": "title", "title": "封面标题", "subtitle": "副标题"},
    {"type": "toc", "title": "目录", "items": ["章节一", "章节二", "章节三"]},
    {"type": "section", "title": "章节标题"},
    {"type": "bullets", "title": "页面标题(一句核心结论)", "bullets": ["要点1", "要点2", "要点3"], "notes": "演讲备注(可选)"},
    {"type": "compare", "title": "对比页标题", "left_title": "左栏标题", "left": ["要点"], "right_title": "右栏标题", "right": ["要点"]},
    {"type": "chart", "title": "页面标题(一句结论)", "chart_type": "bar", "categories": ["华东","华北","华南"], "series": [{"name": "销售额", "values": [120, 80, 60]}], "notes": "可选备注"},
    {"type": "conclusion", "title": "结论/行动建议", "bullets": ["结论1", "行动2", "行动3"]}
  ]
}

硬规则：
- 第一页必须是 type=title 封面；通常第二页是 type=toc 目录；最后一页是 type=conclusion 结论。
- 用 section 页分隔大章节；正文页用 bullets，需要并列对照时用 compare。
- 每个 bullets 页标题写「一句核心结论」，bullets 控制在 3-5 条、每条≤30字、短句不堆砌。
- chart 页：当有可量化数据（占比/对比/趋势）时用——chart_type ∈ bar(柱)/line(折线)/pie(饼)；categories 是分类/横轴，series 是数据系列(pie 只用第一个系列)。**只在确有真实数据时用 chart，绝不编造数字**；没有数据就用 bullets/compare。
- 全程中文，专业、简洁、结论先行；不编造具体数字/事实（没有就写方法/框架而非杜撰数据）。
- 总页数贴合用户要求；用户没说就 8-12 页。只返回 JSON。"""


def _gen_deck_ir(requirement: str, pages: Optional[int], source_text: Optional[str] = None) -> Dict[str, Any]:
    """调 call_llm 生成 Deck IR，鲁棒解析 JSON（去围栏/截首尾花括号）。
    source_text 提供时（知识库检索/上传文档），严格依据材料生成、不编造（#106）。"""
    from agent.auxiliary_client import _read_main_model, _read_main_provider, call_llm

    sys = _DECK_SYSTEM
    user = requirement.strip()
    if pages:
        user += f"\n\n（目标约 {int(pages)} 页）"
    if source_text:
        sys = _DECK_SYSTEM + (
            "\n\n特别要求：严格依据下方【参考材料】组织 PPT 内容，忠于材料、"
            "不得编造材料里没有的事实/数字；可对材料做提炼、归纳、结构化。"
        )
        user += "\n\n【参考材料】（PPT 内容请基于此）：\n" + source_text[:16000]
    resp = call_llm(
        messages=[{"role": "system", "content": sys}, {"role": "user", "content": user}],
        provider=_read_main_provider(),
        model=_read_main_model(),
        max_tokens=4000,
    )
    raw = (resp.choices[0].message.content or "") if resp and resp.choices else ""
    text = raw.strip()
    # 去 markdown 代码围栏
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n", "", text)
        text = re.sub(r"\n```\s*$", "", text)
    # 截取首个 { 到最后一个 }
    i, j = text.find("{"), text.rfind("}")
    if i >= 0 and j > i:
        text = text[i : j + 1]
    deck = json.loads(text)  # 失败抛 → 上层捕获报错
    if not isinstance(deck, dict) or not isinstance(deck.get("slides"), list) or not deck["slides"]:
        raise ValueError("Deck IR 结构无效（缺 slides）")
    return deck


# ── python-pptx 渲染（内置商务蓝主题 + 6 版式）──────────────────────────────
def _render_pptx(deck: Dict[str, Any], out_path: Path) -> None:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Inches, Pt

    DARK = RGBColor(0x1B, 0x33, 0x55)
    ACCENT = RGBColor(0x2E, 0x75, 0xB6)
    TEXT = RGBColor(0x22, 0x26, 0x2B)
    MUTED = RGBColor(0x5A, 0x63, 0x6E)
    WHITE = RGBColor(0xFF, 0xFF, 0xFF)
    LIGHT = RGBColor(0xEE, 0xF3, 0xFA)

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    SW, SH = prs.slide_width, prs.slide_height
    blank = prs.slide_layouts[6]

    def _bg(slide, color):
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = color

    def _rect(slide, left, top, width, height, color):
        from pptx.enum.shapes import MSO_SHAPE

        sp = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, left, top, width, height)
        sp.fill.solid()
        sp.fill.fore_color.rgb = color
        sp.line.fill.background()
        sp.shadow.inherit = False
        return sp

    def _text(slide, left, top, width, height, text, size, color, bold=False,
              align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP):
        tb = slide.shapes.add_textbox(left, top, width, height)
        tf = tb.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = anchor
        p = tf.paragraphs[0]
        p.alignment = align
        run = p.add_run()
        run.text = text or ""
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = color
        run.font.name = "微软雅黑"
        return tb

    def _bullets(slide, left, top, width, height, items, size=18, color=TEXT, marker="•", max_items=7):
        # 生成期质检（#107）：限制条数 + 单条截断，防止溢出/叠字。
        items = [_clip(it, 46) for it in (items or [])][:max_items]
        tb = slide.shapes.add_textbox(left, top, width, height)
        tf = tb.text_frame
        tf.word_wrap = True
        for idx, it in enumerate(items):
            p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
            p.space_after = Pt(10)
            run = p.add_run()
            run.text = (f"{marker} " if marker else "") + str(it)
            run.font.size = Pt(size)
            run.font.color.rgb = color
            run.font.name = "微软雅黑"
        return tb

    def _page_header(slide, title):
        # 顶部标题 + 左侧 accent 竖条（正文页统一头部）
        _rect(slide, Inches(0.6), Inches(0.55), Inches(0.12), Inches(0.55), ACCENT)
        _text(slide, Inches(0.85), Inches(0.45), Inches(11.8), Inches(0.85), _clip(title, 34), 26, DARK, bold=True)

    def _side_image(slide, path):
        # 配图（#107）：3:4 竖图贴右侧，等高铺满、不裁切（宽随高自适应、靠右刚好填满）。
        try:
            slide.shapes.add_picture(path, Inches(7.7), Inches(0.0), height=SH)
        except Exception:  # noqa: BLE001
            logger.exception("配图放置失败，跳过：%s", path)

    def _title_slide(s, d):
        _bg(s, DARK)
        img = d.get("_image_path")
        if img:
            _side_image(s, img)
        tw = Inches(6.3) if img else Inches(11.3)
        _rect(s, Inches(0.0), Inches(3.35), tw, Inches(0.06), ACCENT)
        _text(s, Inches(1.0), Inches(2.2), tw, Inches(1.3), _clip(d.get("title") or "", 28), 40, WHITE,
              bold=True, anchor=MSO_ANCHOR.BOTTOM)
        if d.get("subtitle"):
            _text(s, Inches(1.0), Inches(3.6), tw, Inches(1.0), _clip(d["subtitle"], 40), 18, LIGHT)

    def _toc_slide(s, d):
        _bg(s, WHITE)
        _page_header(s, d.get("title") or "目录")
        items = [f"{i + 1:02d}   {x}" for i, x in enumerate(d.get("items") or [])]
        _bullets(s, Inches(1.1), Inches(1.7), Inches(11.0), Inches(5.2), items, size=22, color=TEXT, marker="", max_items=9)

    def _section_slide(s, d):
        _bg(s, DARK)
        img = d.get("_image_path")
        if img:
            _side_image(s, img)
        tw = Inches(6.3) if img else Inches(11.3)
        _rect(s, Inches(1.0), Inches(3.55), Inches(2.2), Inches(0.08), ACCENT)
        _text(s, Inches(1.0), Inches(2.6), tw, Inches(1.2), _clip(d.get("title") or "", 28), 34, WHITE,
              bold=True, anchor=MSO_ANCHOR.BOTTOM)

    def _bullets_slide(s, d):
        _bg(s, WHITE)
        _page_header(s, d.get("title") or "")
        _bullets(s, Inches(1.0), Inches(1.85), Inches(11.3), Inches(5.0), d.get("bullets") or [], size=20, color=TEXT)

    def _compare_slide(s, d):
        _bg(s, WHITE)
        _page_header(s, d.get("title") or "")
        # 左右两栏
        _rect(s, Inches(0.85), Inches(1.85), Inches(5.6), Inches(0.7), LIGHT)
        _text(s, Inches(1.05), Inches(1.95), Inches(5.2), Inches(0.5), d.get("left_title") or "", 18, ACCENT, bold=True)
        _bullets(s, Inches(1.05), Inches(2.75), Inches(5.2), Inches(4.0), d.get("left") or [], size=16, color=TEXT)
        _rect(s, Inches(6.9), Inches(1.85), Inches(5.6), Inches(0.7), LIGHT)
        _text(s, Inches(7.1), Inches(1.95), Inches(5.2), Inches(0.5), d.get("right_title") or "", 18, ACCENT, bold=True)
        _bullets(s, Inches(7.1), Inches(2.75), Inches(5.2), Inches(4.0), d.get("right") or [], size=16, color=TEXT)

    def _conclusion_slide(s, d):
        _bg(s, LIGHT)
        _page_header(s, d.get("title") or "结论")
        _bullets(s, Inches(1.0), Inches(1.85), Inches(11.3), Inches(5.0), d.get("bullets") or [], size=20, color=DARK, marker="✓")

    def _chart_slide(s, d):
        # 原生 python-pptx 图表（#107）：bar 柱 / line 折线 / pie 饼。
        from pptx.chart.data import CategoryChartData
        from pptx.enum.chart import XL_CHART_TYPE

        _bg(s, WHITE)
        _page_header(s, d.get("title") or "")
        cats = [_clip(c, 16) for c in (d.get("categories") or [])][:12] or ["—"]
        series = d.get("series") or []
        ctype = d.get("chart_type")
        xl = {"bar": XL_CHART_TYPE.COLUMN_CLUSTERED, "line": XL_CHART_TYPE.LINE_MARKERS,
              "pie": XL_CHART_TYPE.PIE}.get(ctype, XL_CHART_TYPE.COLUMN_CLUSTERED)
        cd = CategoryChartData()
        cd.categories = cats
        if ctype == "pie":
            ser = series[0] if series else {}
            cd.add_series(str(ser.get("name") or "占比"), _num_list(ser.get("values"), len(cats)))
        else:
            for ser in (series or [{"name": "数值", "values": []}])[:4]:
                cd.add_series(_clip(ser.get("name") or "系列", 12), _num_list(ser.get("values"), len(cats)))
        gf = s.shapes.add_chart(xl, Inches(1.2), Inches(1.75), Inches(10.9), Inches(5.1), cd)
        try:
            ch = gf.chart
            ch.has_title = False
            ch.has_legend = (ctype != "pie") and len(series) > 1
            if ch.has_legend:
                ch.legend.include_in_layout = False
            ch.font.name = "微软雅黑"
            ch.font.size = Pt(11)
        except Exception:  # noqa: BLE001
            pass

    renderers = {
        "title": _title_slide, "toc": _toc_slide, "section": _section_slide,
        "bullets": _bullets_slide, "compare": _compare_slide, "conclusion": _conclusion_slide,
        "chart": _chart_slide,
    }
    for sd in deck.get("slides") or []:
        slide = prs.slides.add_slide(blank)
        fn = renderers.get(sd.get("type"), _bullets_slide)  # 未知类型回退要点页
        try:
            fn(slide, sd)
        except Exception:
            logger.exception("渲染单页失败，跳过：%s", sd.get("type"))
        notes = sd.get("notes")
        if notes:
            slide.notes_slide.notes_text_frame.text = str(notes)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out_path))


def _gen_slide_images(deck: Dict[str, Any], max_n: int = 4):
    """自动配图（#107，opt-in）：给封面/章节页文生图，写进 slide['_image_path']。
    复用创作模块 image provider；返回临时目录列表供调用方清理。慢，故限张数。"""
    try:
        from agent.image_gen_registry import get_active_provider
        from hermes_cli.plugins import _ensure_plugins_discovered

        from tui_gateway.media_methods import _materialize

        _ensure_plugins_discovered()
        provider = get_active_provider()
    except Exception:  # noqa: BLE001
        logger.exception("配图：provider 初始化失败")
        return []
    if provider is None:
        return []

    import tempfile
    from pathlib import Path

    tmpdirs = []
    title = deck.get("title") or ""
    cnt = 0
    for sd in deck.get("slides") or []:
        if cnt >= max_n:
            break
        if sd.get("type") not in ("title", "section"):
            continue
        topic = sd.get("title") or title
        prompt = f"简洁的商务配图，扁平插画风格，主题：{topic}，大量留白、柔和配色、无任何文字"
        try:
            result = provider.generate(prompt, aspect_ratio="3:4")
            if not result or not result.get("success"):
                continue
            tdir = Path(tempfile.mkdtemp())
            fn, _ext = _materialize(result["image"], tdir, "img")
            sd["_image_path"] = str(tdir / fn)
            tmpdirs.append(tdir)
            cnt += 1
        except Exception:  # noqa: BLE001
            logger.exception("配图生成失败，跳过该页")
    return tmpdirs


def _deck_meta(deck_id: str, d: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": deck_id,
        "title": d.get("title") or "演示文稿",
        "subtitle": d.get("subtitle") or "",
        "slide_count": len(d.get("slides") or []),
        "created_at": d.get("_created_at") or "",
        "pptx": d.get("_pptx") or "",
    }


def _load_deck(deck_id: str) -> Optional[Dict[str, Any]]:
    f = _ppt_root() / deck_id / "deck.json"
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return None


# ── RPC ───────────────────────────────────────────────────────────────────
@method("ppt.create")
def _(rid, params: dict) -> dict:
    """一句话/大纲 → Deck IR(LLM) → python-pptx 渲染 → .pptx 落盘。返回 deck 元信息。"""
    p = params or {}
    requirement = (p.get("requirement") or "").strip()
    if not requirement:
        return _err(rid, _ERR_PPT + 1, "请输入要做的 PPT 主题或大纲")
    pages = p.get("pages")
    try:
        pages = int(pages) if pages else None
    except (TypeError, ValueError):
        pages = None

    # 内容来源（#106/#109）：直接给的文字素材(source_text，编排器用) 或 上传文档解析 或 知识库检索。
    source_text = (p.get("source_text") or "").strip()
    try:
        data_b64 = p.get("data_b64")
        kb_name = (p.get("kb") or "").strip()
        if not source_text and isinstance(data_b64, str) and data_b64:
            if data_b64.startswith("data:"):
                data_b64 = data_b64.split(",", 1)[-1]
            from tui_gateway.office_tools import _extract_text

            source_text = _extract_text(p.get("filename") or "", base64.b64decode(data_b64)).strip()
            if not source_text:
                return _err(rid, _ERR_PPT + 5, "上传文档没解析到文字（可能是扫描件，请换可复制文本的文档）")
        elif not source_text and kb_name:
            from tui_gateway.kb import get_manager

            results = get_manager().get_kb(kb_name).search(requirement, top_k=8)
            source_text = "\n\n".join(
                (r.get("full_text") or r.get("text") or "").strip() for r in (results or [])
            ).strip()
            if not source_text:
                return _err(rid, _ERR_PPT + 6, f"知识库「{kb_name}」没检索到相关内容，换个主题或选别的库")
    except Exception as e:  # noqa: BLE001
        logger.exception("ppt 内容来源处理失败")
        return _err(rid, _ERR_PPT + 7, f"读取内容来源失败：{' '.join(str(e).split())[:160]}")

    try:
        deck = _gen_deck_ir(requirement, pages, source_text=source_text or None)
    except Exception as e:
        logger.exception("ppt Deck IR 生成失败")
        return _err(rid, _ERR_PPT + 2, f"生成大纲失败：{' '.join(str(e).split())[:160]}")

    # 自动配图（#107，opt-in）：给封面/章节页生成配图，较慢。
    img_tmpdirs = _gen_slide_images(deck) if p.get("with_images") else []

    deck_id = _new_id()
    d_dir = _deck_dir(deck_id)
    pptx_name = _sanitize_filename(deck.get("title") or requirement) + ".pptx"
    try:
        _render_pptx(deck, d_dir / pptx_name)
    except Exception as e:
        logger.exception("ppt 渲染失败")
        return _err(rid, _ERR_PPT + 3, f"渲染 PPT 失败：{' '.join(str(e).split())[:160]}")
    finally:
        import shutil

        for td in img_tmpdirs:
            shutil.rmtree(td, ignore_errors=True)

    # 落 deck.json 前清掉临时配图本地路径（避免存陈旧路径）。
    for sd in deck.get("slides") or []:
        sd.pop("_image_path", None)
    deck["_created_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    deck["_pptx"] = pptx_name
    deck["_requirement"] = requirement
    (d_dir / "deck.json").write_text(json.dumps(deck, ensure_ascii=False, indent=2), encoding="utf-8")
    return _ok(rid, {"deck": _deck_meta(deck_id, deck)})


@method("ppt.list")
def _(rid, params: dict) -> dict:
    """列出全部已生成 PPT（按创建时间倒序）。"""
    out = []
    for d in _ppt_root().glob("deck_*"):
        if not (d / "deck.json").exists():
            continue
        deck = _load_deck(d.name)
        if deck:
            out.append(_deck_meta(d.name, deck))
    out.sort(key=lambda m: m.get("created_at") or "", reverse=True)
    return _ok(rid, {"decks": out})


@method("ppt.get")
def _(rid, params: dict) -> dict:
    """取单份 deck 的完整 IR（含 slides，供前端预览大纲）。"""
    deck_id = _safe_id((params or {}).get("deck_id"))
    deck = _load_deck(deck_id) if deck_id else None
    if not deck:
        return _err(rid, _ERR_PPT + 4, "PPT 不存在")
    return _ok(rid, {"deck": _deck_meta(deck_id, deck), "slides": deck.get("slides") or []})


@method("ppt.file")
def _(rid, params: dict) -> dict:
    """取 .pptx 文件（base64），供前端下载。"""
    deck_id = _safe_id((params or {}).get("deck_id"))
    deck = _load_deck(deck_id) if deck_id else None
    if not deck:
        return _err(rid, _ERR_PPT + 4, "PPT 不存在")
    f = _ppt_root() / deck_id / (deck.get("_pptx") or "")
    if not f.exists():
        return _err(rid, _ERR_PPT + 4, "PPT 文件不存在")
    return _ok(rid, {
        "filename": f.name,
        "data_b64": base64.b64encode(f.read_bytes()).decode(),
        "mime": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    })


@method("ppt.path")
def _(rid, params: dict) -> dict:
    """取 .pptx 本地绝对路径（供前端用默认应用打开）。"""
    deck_id = _safe_id((params or {}).get("deck_id"))
    deck = _load_deck(deck_id) if deck_id else None
    if not deck:
        return _err(rid, _ERR_PPT + 4, "PPT 不存在")
    f = _ppt_root() / deck_id / (deck.get("_pptx") or "")
    if not f.exists():
        return _err(rid, _ERR_PPT + 4, "PPT 文件不存在")
    return _ok(rid, {"path": str(f)})


@method("ppt.delete")
def _(rid, params: dict) -> dict:
    deck_id = _safe_id((params or {}).get("deck_id"))
    d = _ppt_root() / deck_id if deck_id else None
    if not d or not d.exists():
        return _err(rid, _ERR_PPT + 4, "PPT 不存在")
    import shutil

    shutil.rmtree(d, ignore_errors=True)
    return _ok(rid, {"deleted": deck_id})
