"""Learning-course JSON-RPC methods (learning.*) for the TUI/desktop gateway.

A "course" == one domain-tutor 学习档案 at ``<HERMES_HOME>/learning/<slug>.md``.
The course list / delete here drives the desktop「我的课程」page.

Registered by importing this module from ``tui_gateway.server`` (bottom of file).
Ok Agent feature — not upstream.  See skill ``skills/learning/domain-tutor``.
"""
import logging
import os
import re
import time
from pathlib import Path

from hermes_constants import get_hermes_home
from tui_gateway.server import _err, _ok, method

logger = logging.getLogger(__name__)

_ERR_LEARNING = 6200  # error code namespace for learning.* methods

_FM_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def _learning_dir() -> Path:
    return Path(get_hermes_home()) / "learning"


def _log_mutation(op: str, slug: str, detail: str, started: float, ok: bool) -> None:
    """课程变更必留一行日志——排查"删了没生效"时的直接证据。"""
    level = logging.INFO if ok else logging.WARNING
    logger.log(
        level,
        "learning.%s slug=%r %s -> %s (%.2fs)",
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


def _section_first_line(body: str, heading: str) -> str:
    """取 ``## <heading>`` 段下首个非空内容行（去列表符号），用于 legacy 档案兜底。"""
    in_sec = False
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("## "):
            in_sec = heading in s
            continue
        if in_sec and s:
            return re.sub(r"^[-*]\s*", "", s)[:80]
    return ""


def _read_course(path: Path) -> dict | None:
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        logger.warning("learning.list: 无法读取 %s", path.name)
        return None
    fm, body = _parse_frontmatter(text)
    return {
        "slug": fm.get("slug") or path.stem,
        "title": fm.get("title") or _first_h1(body) or path.stem,
        "session_id": fm.get("session_id") or "",
        "current_module": fm.get("current_module") or _section_first_line(body, "当前进度"),
        "mastery": fm.get("mastery") or "",
        "updated": fm.get("updated") or "",
        "mtime": int(path.stat().st_mtime),
    }


@method("learning.list")
def _(rid, params: dict) -> dict:
    """列出所有学习课程（<HERMES_HOME>/learning/*.md），按最近修改倒序。"""
    try:
        d = _learning_dir()
        courses = []
        if d.is_dir():
            for path in d.glob("*.md"):
                course = _read_course(path)
                if course is not None:
                    courses.append(course)
        courses.sort(key=lambda c: c["mtime"], reverse=True)
        return _ok(rid, {"courses": courses})
    except Exception as e:
        logger.exception("learning.list failed")
        return _err(rid, _ERR_LEARNING, f"课程列表读取失败: {e}")


@method("learning.delete")
def _(rid, params: dict) -> dict:
    """删除一门课程的学习档案（仅删 md，不动聊天会话 / 知识库）。"""
    started = time.time()
    raw = (params or {}).get("slug") or ""
    # 防路径穿越：只取 basename，并限定在 learning/ 下的 .md
    slug = os.path.basename(str(raw)).strip()
    if slug.endswith(".md"):
        slug = slug[:-3]
    if not slug:
        return _err(rid, _ERR_LEARNING + 2, "缺少课程 slug")
    d = _learning_dir()
    path = d / f"{slug}.md"
    try:
        if path.resolve().parent != d.resolve() or path.suffix != ".md":
            _log_mutation("delete", slug, "rejected-path", started, False)
            return _err(rid, _ERR_LEARNING + 3, "非法的课程路径")
        existed = path.exists()
        if existed:
            path.unlink()
        _log_mutation("delete", slug, "removed" if existed else "missing", started, True)
        return _ok(rid, {"deleted": existed, "slug": slug})
    except Exception as e:
        _log_mutation("delete", slug, str(e), started, False)
        logger.exception("learning.delete failed")
        return _err(rid, _ERR_LEARNING, f"课程删除失败: {e}")
