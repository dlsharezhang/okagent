"""用户自建技能（skill.*）—— 工具模块「我的技能」：一句话造专属技能 + 即时调用。

对标豆包「自定义指令/技能」。闭环：① 一句话描述 → LLM 产**技能规格(IR)** → 程序拼成
标准 SKILL.md 落盘 `HERMES_HOME/skills/<slug>/`（与底座技能同构、带 user_created 标记）；
② 列表/编辑/删除；③ **即时运行**——直接 call_llm（技能正文当 system + 用户输入），
**不依赖聊天 agent 的技能索引缓存**（那层 LRU+快照需重启网关才刷新，见 prompt_builder.build_skills_system_prompt）。

安全：只识别/改/删带 `metadata.hermes.user_created: true` 的技能，**绝不碰底座内置技能**
（apple/creative/... 没有该标记）。模型只产「技能内容」文本、不产可执行代码（延续架构A 红线）。
Ok Agent 功能，非上游。
"""
import logging
import os
import re
import shutil
import time

from tui_gateway.server import _err, _ok, method

logger = logging.getLogger(__name__)

_ERR_SKILL = 6900  # skill.* 错误码命名空间


def _skills_dir():
    """用户技能落盘目录 = HERMES_HOME/skills（本地可写、被 agent 索引）。"""
    from agent.skill_utils import get_skills_dir

    return get_skills_dir()


def _slugify(text: str, fallback: str = "") -> str:
    """中文显示名 → 文件系统/frontmatter 安全的 ascii slug。非 ascii 退回 fallback。"""
    s = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").strip().lower()).strip("-")
    if not s:
        s = fallback or f"my-skill-{int(time.time())}"
    return s[:48]


def _unique_slug(base: str) -> str:
    """目录不冲突的 slug（已存在则 -2/-3…）。"""
    d = _skills_dir()
    slug, n = base, 1
    while (d / slug).exists():
        n += 1
        slug = f"{base}-{n}"
    return slug


def _build_skill_md(display_name: str, description: str, instructions: str,
                    tags: list, slug: str, created_at: str) -> str:
    """把技能字段拼成标准 SKILL.md（frontmatter + 正文）。用 yaml 安全序列化中文/引号。"""
    import yaml

    fm = {
        "name": slug,
        "description": description,
        "version": "1.0.0",
        "platforms": ["linux", "macos", "windows"],
        "metadata": {
            "hermes": {
                "tags": tags or [],
                "user_created": True,
                "display_name": display_name,
                "created_at": created_at,
            }
        },
    }
    head = yaml.safe_dump(fm, allow_unicode=True, sort_keys=False).strip()
    return f"---\n{head}\n---\n\n# {display_name}\n\n{instructions.strip()}\n"


def _read_skill(skill_dir):
    """读 <dir>/SKILL.md → 统一字典；非 user_created 返回 None（保护底座技能）。"""
    from agent.skill_utils import parse_frontmatter

    f = skill_dir / "SKILL.md"
    if not f.is_file():
        return None
    try:
        raw = f.read_text(encoding="utf-8")
        fm, body = parse_frontmatter(raw)
    except Exception:  # noqa: BLE001
        return None
    meta = ((fm.get("metadata") or {}).get("hermes") or {}) if isinstance(fm.get("metadata"), dict) else {}
    if not meta.get("user_created"):
        return None
    return {
        "slug": skill_dir.name,
        "name": meta.get("display_name") or fm.get("name") or skill_dir.name,
        "description": fm.get("description") or "",
        "instructions": body.strip(),
        "tags": meta.get("tags") or [],
        "created_at": meta.get("created_at") or "",
    }


def _list_user_skills():
    d = _skills_dir()
    out = []
    if d.is_dir():
        for sub in sorted(d.iterdir()):
            if not sub.is_dir():
                continue
            s = _read_skill(sub)
            if s:
                out.append(s)
    # 新建在前
    out.sort(key=lambda s: s.get("created_at") or "", reverse=True)
    return out


# 一句话需求 → 技能规格 IR。模型只产「技能内容」，不产代码。
_CREATE_SYS = """你是「技能设计助手」。用户用一句话描述他想要一个什么样的专属 AI 技能，\
你把它设计成一个可复用的技能，输出 JSON（仅 JSON，不要多余文字）：
{
  "name": "技能的简短中文名（4-12字，像『周报整理器』『中译英商务润色』）",
  "slug": "english-kebab-slug（纯小写字母数字连字符，做文件名用）",
  "description": "一句话说明这个技能干什么、什么时候用（给 AI 看的触发说明，中文）",
  "instructions": "技能的正文指令——告诉 AI 接到用户输入后该怎么做：要点、步骤、风格、输出格式、注意事项。写成清晰的 Markdown，可含小标题/有序步骤/示例。这部分会作为该技能运行时的系统提示词。",
  "sample_input": "一个示例输入，便于用户点开就能试运行（贴合该技能的典型素材）",
  "tags": ["3-6个中文或英文标签"]
}
要求：instructions 要具体、可执行、覆盖常见情况；不要写成空泛口号。只输出 JSON。"""


@method("skill.create")
def _(rid, params: dict) -> dict:
    """一句话 → 设计技能 → 落盘标准 SKILL.md → 返回技能（即可运行/编辑）。"""
    p = params or {}
    request = (p.get("request") or "").strip()
    if not request:
        return _err(rid, _ERR_SKILL + 1, "请用一句话描述你想要的技能")

    import json as _json

    from tui_gateway.office_tools import _llm_text

    try:
        out = _llm_text(_CREATE_SYS, request, max_tokens=1800).strip()
        if out.startswith("```"):
            out = re.sub(r"^```[a-zA-Z]*\n", "", out)
            out = re.sub(r"\n```\s*$", "", out)
        i, j = out.find("{"), out.rfind("}")
        if i >= 0 and j > i:
            out = out[i:j + 1]
        spec = _json.loads(out)
    except Exception as e:  # noqa: BLE001
        logger.exception("skill.create IR 生成失败")
        return _err(rid, _ERR_SKILL + 2, f"设计技能失败：{' '.join(str(e).split())[:160]}")

    name = (spec.get("name") or "我的技能").strip()
    description = (spec.get("description") or request).strip()
    instructions = (spec.get("instructions") or "").strip()
    if not instructions:
        return _err(rid, _ERR_SKILL + 3, "未能生成技能内容，请换种说法再试")
    tags = spec.get("tags") if isinstance(spec.get("tags"), list) else []
    created_at = time.strftime("%Y-%m-%dT%H:%M:%S")
    slug = _unique_slug(_slugify(spec.get("slug") or "", fallback=_slugify(name)))

    try:
        d = _skills_dir() / slug
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text(
            _build_skill_md(name, description, instructions, tags, slug, created_at), encoding="utf-8"
        )
    except Exception as e:  # noqa: BLE001
        logger.exception("skill.create 落盘失败")
        return _err(rid, _ERR_SKILL + 4, f"保存技能失败：{' '.join(str(e).split())[:160]}")

    return _ok(rid, {"skill": {
        "slug": slug, "name": name, "description": description,
        "instructions": instructions, "tags": tags, "created_at": created_at,
        "sample_input": (spec.get("sample_input") or "").strip(),
    }})


@method("skill.list")
def _(rid, params: dict) -> dict:
    """列出用户自建技能（不含底座内置技能）。"""
    try:
        return _ok(rid, {"skills": _list_user_skills()})
    except Exception as e:  # noqa: BLE001
        logger.exception("skill.list 失败")
        return _err(rid, _ERR_SKILL + 5, f"读取技能列表失败：{' '.join(str(e).split())[:160]}")


@method("skill.get")
def _(rid, params: dict) -> dict:
    p = params or {}
    slug = (p.get("slug") or "").strip()
    d = _skills_dir() / slug
    s = _read_skill(d) if slug and d.is_dir() else None
    if not s:
        return _err(rid, _ERR_SKILL + 6, "技能不存在")
    return _ok(rid, {"skill": s})


@method("skill.update")
def _(rid, params: dict) -> dict:
    """编辑已有技能（名称/说明/正文），重写 SKILL.md，保留 user_created 标记与创建时间。"""
    p = params or {}
    slug = (p.get("slug") or "").strip()
    d = _skills_dir() / slug
    cur = _read_skill(d) if slug and d.is_dir() else None
    if not cur:
        return _err(rid, _ERR_SKILL + 7, "技能不存在或不可编辑")

    name = (p.get("name") or cur["name"]).strip()
    description = (p.get("description") or cur["description"]).strip()
    instructions = (p.get("instructions") if p.get("instructions") is not None else cur["instructions"]).strip()
    if not instructions:
        return _err(rid, _ERR_SKILL + 8, "技能内容不能为空")

    try:
        (d / "SKILL.md").write_text(
            _build_skill_md(name, description, instructions, cur.get("tags") or [], slug, cur.get("created_at") or ""),
            encoding="utf-8",
        )
    except Exception as e:  # noqa: BLE001
        logger.exception("skill.update 失败")
        return _err(rid, _ERR_SKILL + 9, f"保存失败：{' '.join(str(e).split())[:160]}")

    return _ok(rid, {"skill": _read_skill(d)})


@method("skill.run")
def _(rid, params: dict) -> dict:
    """即时运行技能：技能正文当 system 提示词 + 用户输入 → call_llm → 输出文本。

    不经聊天 agent / 技能索引缓存——所见即所得，造完就能用。
    """
    p = params or {}
    slug = (p.get("slug") or "").strip()
    user_input = (p.get("input") or "").strip()
    d = _skills_dir() / slug
    s = _read_skill(d) if slug and d.is_dir() else None
    if not s:
        return _err(rid, _ERR_SKILL + 10, "技能不存在")
    if not user_input:
        return _err(rid, _ERR_SKILL + 11, "请输入要交给该技能处理的内容")

    from tui_gateway.office_tools import _llm_text

    system = (
        f"你正在执行一个名为「{s['name']}」的技能。严格按下面的技能说明处理用户输入，"
        f"直接给出结果、不要解释你在做什么。\n\n=== 技能说明 ===\n{s['instructions']}"
    )
    try:
        out = _llm_text(system, user_input, max_tokens=4000)
    except Exception as e:  # noqa: BLE001
        logger.exception("skill.run 失败")
        return _err(rid, _ERR_SKILL + 12, f"运行失败：{' '.join(str(e).split())[:160]}")
    return _ok(rid, {"output": out, "name": s["name"]})


@method("skill.delete")
def _(rid, params: dict) -> dict:
    """删除用户自建技能（二次确认 user_created，绝不误删底座技能）。"""
    p = params or {}
    slug = (p.get("slug") or "").strip()
    d = _skills_dir() / slug
    if not slug or not d.is_dir() or _read_skill(d) is None:
        return _err(rid, _ERR_SKILL + 13, "技能不存在或不可删除")
    try:
        shutil.rmtree(d)
    except Exception as e:  # noqa: BLE001
        logger.exception("skill.delete 失败")
        return _err(rid, _ERR_SKILL + 14, f"删除失败：{' '.join(str(e).split())[:160]}")
    return _ok(rid, {"deleted": slug})
