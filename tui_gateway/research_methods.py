"""Research JSON-RPC methods (research.*) for the TUI/desktop gateway.

A "research topic" == one directory ``<HERMES_HOME>/research/<slug>/`` holding one
or more timestamped reports (``<YYYYMMDD-HHMMSS>.md``). Drives the desktop「研究」
page: list topics, list/read a topic's 历次 reports, delete a topic.

Registered by importing this module from ``tui_gateway.server`` (bottom of file).
Ok Agent feature — not upstream.  See skill ``skills/research/deep-research``.
"""
import logging
import os
import re
import shutil
import time
from pathlib import Path

from hermes_constants import get_hermes_home
from tui_gateway.server import _err, _ok, method

logger = logging.getLogger(__name__)

_ERR_RESEARCH = 6300  # error code namespace for research.* methods

_FM_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def _research_dir() -> Path:
    return Path(get_hermes_home()) / "research"


def _log_mutation(op: str, slug: str, detail: str, started: float, ok: bool) -> None:
    """研究主题变更必留一行日志。"""
    level = logging.INFO if ok else logging.WARNING
    logger.log(
        level,
        "research.%s slug=%r %s -> %s (%.2fs)",
        op, slug, detail, "ok" if ok else "failed", time.time() - started,
    )


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    """轻量解析 YAML frontmatter（key: value 行），无第三方依赖。"""
    m = _FM_RE.match(text)
    if not m:
        return {}, text
    fm: dict[str, str] = {}
    for line in m.group(1).splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, _, val = line.partition(":")
        fm[key.strip()] = val.strip().strip('"').strip("'")
    return fm, text[m.end():]


def _first_h1(body: str) -> str:
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("# ") and not s.startswith("## "):
            return s[2:].strip()
    return ""


def _safe_slug(raw) -> str:
    """basename 化，防路径穿越。"""
    return os.path.basename(str(raw or "")).strip()


def _topic_dir(slug: str) -> Path | None:
    """解析并校验主题目录确在 research/ 下；非法返回 None。"""
    d = _research_dir()
    p = d / slug
    try:
        if p.resolve().parent != d.resolve():
            return None
    except Exception:
        return None
    return p


def _reports_in(topic: Path) -> list[Path]:
    """该主题目录下的报告（*.md），按 mtime 倒序。"""
    if not topic.is_dir():
        return []
    return sorted(topic.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)


def _report_meta(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        text = ""
    fm, body = _parse_frontmatter(text)
    return {
        "file": path.name,
        "title": fm.get("title") or _first_h1(body) or path.stem,
        "created": fm.get("created") or "",
        "topic": fm.get("topic") or "",
        "session_id": fm.get("session_id") or "",
        "mtime": int(path.stat().st_mtime),
    }


@method("research.list")
def _(rid, params: dict) -> dict:
    """列研究主题（<HERMES_HOME>/research/<slug>/），每主题取最新报告派生元信息，按最近倒序。"""
    try:
        d = _research_dir()
        topics = []
        if d.is_dir():
            for sub in d.iterdir():
                if not sub.is_dir():
                    continue
                reports = _reports_in(sub)
                if not reports:
                    continue
                latest = _report_meta(reports[0])
                topics.append({
                    "slug": sub.name,
                    "title": latest["title"],
                    "topic": latest["topic"] or latest["title"],
                    "session_id": latest["session_id"],
                    "report_count": len(reports),
                    "latest_time": latest["mtime"],
                })
        topics.sort(key=lambda t: t["latest_time"], reverse=True)
        return _ok(rid, {"topics": topics})
    except Exception as e:
        logger.exception("research.list failed")
        return _err(rid, _ERR_RESEARCH, f"研究列表读取失败: {e}")


@method("research.reports")
def _(rid, params: dict) -> dict:
    """列某主题的历次报告（不含正文），时间倒序。"""
    slug = _safe_slug((params or {}).get("slug"))
    if not slug:
        return _err(rid, _ERR_RESEARCH + 2, "缺少主题 slug")
    topic = _topic_dir(slug)
    if topic is None:
        return _err(rid, _ERR_RESEARCH + 3, "非法的主题路径")
    try:
        reports = [_report_meta(p) for p in _reports_in(topic)]
        return _ok(rid, {"slug": slug, "reports": reports})
    except Exception as e:
        logger.exception("research.reports failed")
        return _err(rid, _ERR_RESEARCH, f"报告列表读取失败: {e}")


@method("research.report")
def _(rid, params: dict) -> dict:
    """读单份报告 markdown。"""
    p0 = params or {}
    slug = _safe_slug(p0.get("slug"))
    fname = os.path.basename(str(p0.get("file") or "")).strip()
    if not slug or not fname:
        return _err(rid, _ERR_RESEARCH + 2, "缺少 slug 或 file")
    topic = _topic_dir(slug)
    if topic is None:
        return _err(rid, _ERR_RESEARCH + 3, "非法的主题路径")
    path = topic / fname
    try:
        if path.resolve().parent != topic.resolve() or path.suffix != ".md":
            return _err(rid, _ERR_RESEARCH + 3, "非法的报告路径")
        if not path.exists():
            return _err(rid, _ERR_RESEARCH + 4, "报告不存在")
        # 剥掉 frontmatter，只返报告正文供只读渲染。
        fm, body = _parse_frontmatter(path.read_text(encoding="utf-8"))
        return _ok(rid, {
            "slug": slug,
            "file": fname,
            "title": fm.get("title") or _first_h1(body) or fname,
            "markdown": body,
        })
    except Exception as e:
        logger.exception("research.report failed")
        return _err(rid, _ERR_RESEARCH, f"报告读取失败: {e}")


@method("research.delete")
def _(rid, params: dict) -> dict:
    """删整个研究主题目录（连同历次报告）；不动会话 / 知识库。"""
    started = time.time()
    slug = _safe_slug((params or {}).get("slug"))
    if not slug:
        return _err(rid, _ERR_RESEARCH + 2, "缺少主题 slug")
    topic = _topic_dir(slug)
    if topic is None:
        _log_mutation("delete", slug, "rejected-path", started, False)
        return _err(rid, _ERR_RESEARCH + 3, "非法的主题路径")
    try:
        existed = topic.is_dir()
        if existed:
            shutil.rmtree(topic)
        _log_mutation("delete", slug, "removed" if existed else "missing", started, True)
        return _ok(rid, {"deleted": existed, "slug": slug})
    except Exception as e:
        _log_mutation("delete", slug, str(e), started, False)
        logger.exception("research.delete failed")
        return _err(rid, _ERR_RESEARCH, f"主题删除失败: {e}")


# ── 报告 → 格式友好 PDF（md→HTML→PDF，pymupdf Story，中文字体）────────────────
_PDF_CSS = (
    "body{font-family:'PingFang SC','Heiti SC','Microsoft YaHei',sans-serif;"
    "font-size:11.5px;line-height:1.7;color:#1a1a1a;}"
    "h1{font-size:19px;margin:0 0 10px;}"
    "h2{font-size:15px;margin:16px 0 6px;border-bottom:1px solid #e5e5e5;padding-bottom:3px;}"
    "h3{font-size:13px;margin:12px 0 4px;} p{margin:6px 0;} ul,ol{margin:6px 0 6px 18px;} li{margin:2px 0;}"
    "a{color:#0e9f6e;} code{background:#f2f2f2;padding:1px 4px;border-radius:3px;}"
    "table{border-collapse:collapse;margin:8px 0;width:100%;} th,td{border:1px solid #ccc;padding:4px 6px;text-align:left;}"
    "th{background:#f6f8f7;} blockquote{border-left:3px solid #0e9f6e;margin:8px 0;padding:2px 10px;color:#555;}"
    "hr{border:none;border-top:1px solid #e5e5e5;margin:14px 0;}"
)


def _render_pdf(md_body: str, out_path: Path) -> None:
    import markdown as _markdown
    import fitz
    html = _markdown.markdown(md_body, extensions=["tables", "fenced_code"])
    story = fitz.Story(html=html, user_css=_PDF_CSS)
    writer = fitz.DocumentWriter(str(out_path))
    page = fitz.paper_rect("a4")
    area = page + (40, 48, -40, -48)
    more = 1
    while more:
        dev = writer.begin_page(page)
        more, _ = story.place(area)
        story.draw(dev)
        writer.end_page()
    writer.close()


@method("research.pdf")
def _(rid, params: dict) -> dict:
    """把单份报告渲染成格式友好的 PDF（缓存到同目录 <stem>.pdf），返回 base64。"""
    p0 = params or {}
    slug = _safe_slug(p0.get("slug"))
    fname = os.path.basename(str(p0.get("file") or "")).strip()
    if not slug or not fname or not fname.endswith(".md"):
        return _err(rid, _ERR_RESEARCH + 2, "缺少 slug 或 file（需 .md）")
    topic = _topic_dir(slug)
    if topic is None:
        return _err(rid, _ERR_RESEARCH + 3, "非法的主题路径")
    md_path = topic / fname
    try:
        if md_path.resolve().parent != topic.resolve() or not md_path.exists():
            return _err(rid, _ERR_RESEARCH + 4, "报告不存在")
        pdf_path = topic / (md_path.stem + ".pdf")
        # 缓存：pdf 不旧于 md 则复用，避免每次重渲染。
        if not (pdf_path.exists() and pdf_path.stat().st_mtime >= md_path.stat().st_mtime):
            _, body = _parse_frontmatter(md_path.read_text(encoding="utf-8"))
            _render_pdf(body, pdf_path)
        import base64
        b64 = base64.b64encode(pdf_path.read_bytes()).decode("ascii")
        return _ok(rid, {"slug": slug, "file": fname, "pdf_base64": b64})
    except ImportError as e:
        return _err(rid, _ERR_RESEARCH + 5, f"PDF 依赖缺失（markdown / pymupdf）：{e}")
    except Exception as e:
        logger.exception("research.pdf failed")
        return _err(rid, _ERR_RESEARCH, f"PDF 生成失败: {e}")
