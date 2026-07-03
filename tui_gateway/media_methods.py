"""多媒体创作模块 JSON-RPC（media.*）—— 对标 SuperGrok 的图/视频创作工作台。

一个「任务」= 一条可迭代画布，落盘在 ``${HERMES_HOME}/media/<task-id>/``：

    task.json          任务元数据 + 有序 steps（每次生成/编辑一条）
    assets/<id>.<ext>  图片 / 视频文件（输入上传 + 输出产物）

生成直连 provider 注册表（不经 agent）：
- 文生图  -> agent.image_gen_registry.get_active_provider().generate(prompt, aspect_ratio)
- 图生视频 -> agent.video_gen_registry.get_active_provider().generate(prompt, image_url=..., reference_image_urls=...)
- 图片编辑 -> OpenAI images.edit（gpt-image-2），现有 provider 不支持编辑，这里单独接。

Provider 决策（用户定）：图片 gpt-image-2 / grok，视频 grok（xAI）。Ok Agent 功能，非上游。
"""
import base64
import datetime
import json
import logging
import mimetypes
import os
import re
import queue
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from tui_gateway.server import _err, _ok, method

logger = logging.getLogger(__name__)

_ERR_MEDIA = 6500  # media.* 错误码命名空间

_MAX_EDIT_IMAGES = 3   # 多图编辑上限
_MAX_VIDEO_IMAGES = 7  # 图生视频参考图上限（对齐 xAI MAX_REFERENCE_IMAGES=7）
_VALID_RESOLUTIONS = {"480p", "720p"}
_ID_RE = re.compile(r"[A-Za-z0-9_\-]+")


# ── 落盘路径 ──────────────────────────────────────────────────────────────
def _media_root() -> Path:
    from hermes_constants import get_hermes_home

    root = get_hermes_home() / "media"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_id(value: Any) -> Optional[str]:
    """校验 id 只含安全字符，防目录穿越。"""
    if isinstance(value, str) and value and _ID_RE.fullmatch(value):
        return value
    return None


def _new_id(prefix: str) -> str:
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{prefix}_{ts}_{uuid.uuid4().hex[:6]}"


def _task_dir(task_id: str) -> Path:
    return _media_root() / task_id


def _assets_dir(task_id: str) -> Path:
    d = _task_dir(task_id) / "assets"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _task_json(task_id: str) -> Path:
    return _task_dir(task_id) / "task.json"


def _load_task(task_id: str) -> Optional[Dict[str, Any]]:
    import json

    p = _task_json(task_id)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text("utf-8"))
    except Exception:
        logger.exception("load task.json failed: %s", task_id)
        return None


def _save_task(task: Dict[str, Any]) -> None:
    import json

    task["updated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    _task_json(task["id"]).write_text(json.dumps(task, ensure_ascii=False, indent=2), "utf-8")


def _resolve_asset_path(task_id: str, asset_id: str) -> Optional[Path]:
    """assets/<asset_id>.<任意扩展名> 命中第一个。"""
    aid = _safe_id(asset_id)
    if not aid:
        return None
    matches = sorted(_assets_dir(task_id).glob(f"{aid}.*"))
    return matches[0] if matches else None


_FN_BAD = re.compile(r'[/\\:*?"<>|\x00-\x1f]')


def _sanitize_filename(s: str) -> str:
    """文件名安全化：去路径/非法字符、限长，供「导出归档」生成可读文件名。"""
    out = _FN_BAD.sub("_", (s or "").strip()).strip(". ")
    return (out or "未命名")[:80]


def _shot_name(units: List[Dict[str, Any]], idx: int, k: int) -> str:
    """镜头/套的可读名：units[idx].name（脚本【】内 / 造型套名）有则用，否则「第k镜」。"""
    if 0 <= idx < len(units) and isinstance(units[idx], dict):
        nm = (units[idx].get("name") or "").strip()
        if nm:
            return _sanitize_filename(nm)
    return f"第{k}镜"


def _clean_caption(s: str) -> str:
    """发布文案去 markdown 标记（- [ ] / > / ** / `），给用户纯文本、可直接发布（#100 反馈）。"""
    out = []
    for ln in (s or "").split("\n"):
        ln = re.sub(r"^\s*-\s*\[\s*\]\s*", "", ln)  # 标题候选「- [ ] 」前缀
        ln = re.sub(r"^\s*>\s?", "", ln)              # 正文引用「> 」前缀
        out.append(ln)
    return "\n".join(out).replace("**", "").replace("`", "").strip()


def _asset_data_uri(task_id: str, asset_id: str) -> Optional[str]:
    p = _resolve_asset_path(task_id, asset_id)
    if not p or not p.exists():
        return None
    mime = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


_FFBIN_CACHE: dict = {}


def _ffbin(name: str) -> str:
    """解析 ffmpeg/ffprobe 绝对路径。dashboard 进程的 PATH 由 Electron app 注入，可能不含
    /usr/local/bin 或 Homebrew，裸名调 subprocess 会 FileNotFoundError → 视频缩略图/合成
    静默失败（见踩坑：dashboard PATH 缺 ffmpeg）。优先 shutil.which，再查常见安装目录，
    最后兜底原名。"""
    if name in _FFBIN_CACHE:
        return _FFBIN_CACHE[name]
    found = shutil.which(name)
    if not found:
        for d in ("/usr/local/bin", "/opt/homebrew/bin", "/usr/bin"):
            cand = os.path.join(d, name)
            if os.path.exists(cand):
                found = cand
                break
    found = found or name
    _FFBIN_CACHE[name] = found
    return found


def _asset_thumb(task_id: str, asset_id: str, src: Path) -> Optional[Tuple[str, str]]:
    """生成/取缓存缩略图，返回 (base64, mime) 或 None。图片用 PIL→webp（小）；视频用 ffmpeg 取首帧→jpg
    （多数 ffmpeg 构建不含 webp 编码器，故视频走 jpg）。缓存落 task_dir/thumbs/——不在 assets/ 内、
    不会被 _list_assets 当素材列出。素材区/作品库瓦片用它替代「拉全量 base64」，加载快得多。"""
    tdir = _task_dir(task_id) / "thumbs"
    tdir.mkdir(parents=True, exist_ok=True)
    is_video = src.suffix.lower() in _VIDEO_EXTS
    ext, mime = ("jpg", "image/jpeg") if is_video else ("webp", "image/webp")
    cache = tdir / f"{asset_id}.{ext}"
    try:
        if not cache.exists() or cache.stat().st_mtime < src.stat().st_mtime:
            if is_video:
                subprocess.run(
                    [_ffbin("ffmpeg"), "-y", "-i", str(src), "-vframes", "1", "-vf", "scale='min(256,iw)':-2", str(cache)],
                    capture_output=True, timeout=30, check=False,
                )
            else:
                from PIL import Image

                with Image.open(src) as im:
                    im = im.convert("RGB")
                    im.thumbnail((256, 256))
                    im.save(cache, "WEBP", quality=80)
        if cache.exists() and cache.stat().st_size > 0:
            return base64.b64encode(cache.read_bytes()).decode("ascii"), mime
    except Exception:
        logger.exception("缩略图生成失败 %s/%s", task_id, asset_id)
    return None


_VIDEO_EXTS = {".mp4", ".mov", ".webm", ".m4v"}


def _list_assets(task_id: str) -> List[Dict[str, str]]:
    """列出任务全部素材（上传 + 生成），按文件名（时间戳）升序。`work_` 前缀=合成作品（role=work）。"""
    out: List[Dict[str, str]] = []
    for p in sorted(_assets_dir(task_id).glob("*")):
        if p.is_file():
            a: Dict[str, str] = {"id": p.stem, "type": "video" if p.suffix.lower() in _VIDEO_EXTS else "image"}
            if p.stem.startswith("work_"):
                a["role"] = "work"
            out.append(a)
    return out


_VIDEO_ASPECTS = {"1:1": 1.0, "16:9": 16 / 9, "9:16": 9 / 16, "4:3": 4 / 3, "3:4": 3 / 4, "3:2": 3 / 2, "2:3": 2 / 3}


def _image_aspect_ratio(task_id: str, asset_id: str) -> Optional[str]:
    """读输入图尺寸，返回最接近的常用宽高比——图生视频按源图比例出片，避免被默认 16:9 拉伸。"""
    p = _resolve_asset_path(task_id, asset_id)
    if not p or not p.exists():
        return None
    try:
        from PIL import Image

        with Image.open(p) as im:
            w, h = im.width, im.height
        if not w or not h:
            return None
        r = w / h
        return min(_VIDEO_ASPECTS, key=lambda k: abs(_VIDEO_ASPECTS[k] - r))
    except Exception:
        return None


def _materialize(src: str, dest_dir: Path, asset_id: str) -> Tuple[str, str]:
    """把 provider 产物（本地绝对路径或 URL）落进任务 assets，返回 (filename, type)。"""
    # 推断类型由扩展名定；图/视频统一在调用处指定 fallback。
    if os.path.isabs(src) and os.path.exists(src):
        ext = Path(src).suffix.lstrip(".") or "bin"
        dest = dest_dir / f"{asset_id}.{ext}"
        shutil.copyfile(src, dest)
        return dest.name, ext
    if isinstance(src, str) and src.startswith(("http://", "https://")):
        import requests

        resp = requests.get(src, timeout=120, stream=True)
        resp.raise_for_status()
        ctype = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        ext = (mimetypes.guess_extension(ctype) or "").lstrip(".") or (src.split("?", 1)[0].rsplit(".", 1)[-1] if "." in src else "bin")
        dest = dest_dir / f"{asset_id}.{ext}"
        with dest.open("wb") as fh:
            for chunk in resp.iter_content(64 * 1024):
                if chunk:
                    fh.write(chunk)
        return dest.name, ext
    raise ValueError(f"无法落盘 provider 产物（既非本地文件也非 URL）：{src[:80]}")


def _append_step(task: Dict[str, Any], step: Dict[str, Any]) -> None:
    task.setdefault("steps", []).append(step)
    task["cover"] = step.get("output_asset") or task.get("cover")
    _save_task(task)


def _task_summary(task: Dict[str, Any]) -> Dict[str, Any]:
    source = task.get("source") or "free"
    steps = task.get("steps", [])
    units = (task.get("script") or {}).get("shots") or (task.get("script") or {}).get("looks") or []
    # 完成进度：脚本创作看每镜末步 video_gen done；造型创作每套只出图，看 image_edit done。
    done_kind = "image_edit" if source == "styling" else "video_gen"
    done = sum(1 for s in steps if s.get("kind") == done_kind and s.get("status") == "done")
    has_compose = any(s.get("kind") == "compose" for s in steps)
    complete = has_compose if source == "script" else (source == "styling" and len(units) > 0 and done >= len(units))
    return {
        "id": task.get("id"),
        "title": task.get("title") or "未命名作品",
        "cover": task.get("cover"),
        "step_count": len(steps),
        "published": bool(task.get("published")),  # 已发布：删除受保护
        "source": source,  # script|styling|free：脚本/造型创作（自动跑）vs 自由创作
        "script_total": len(units),
        "script_done": done,
        "script_complete": complete,
        "created_at": task.get("created_at"),
        "updated_at": task.get("updated_at"),
    }


def _friendly(e: Exception) -> str:
    """provider 报错翻中文（复用 ask 的思路）。"""
    msg = str(e)
    low = msg.lower()
    if "usage_limit_reached" in low or ("usage" in low and "limit" in low):
        m = re.search(r"resets_in_seconds['\"]?\s*[:=]\s*(\d+)", msg)
        when = f"约 {max(1, round(int(m.group(1)) / 60))} 分钟后恢复" if m else "请稍后再试"
        return f"当前模型的使用额度已用尽，{when}。"
    if "rate limit" in low or "too many requests" in low or "429" in msg:
        return "请求太频繁或触发限流，请稍后再试。"
    if "unauthor" in low or "invalid api key" in low or "authentication" in low or "401" in msg:
        return "鉴权失败：provider 凭据无效或未配置，请到设置/配置 key 后再试。"
    # 网络/代理类（如 httpx ReadError，其 str() 常为空）→ 给可行动的中文提示，而非空白
    if not msg.strip() or type(e).__name__ in {
        "ReadError", "ConnectError", "ConnectTimeout", "ReadTimeout", "WriteError", "PoolTimeout", "RemoteProtocolError",
    } or "connection error" in low or "timed out" in low:
        return "网络连接中断（可能代理或网络不稳定），请稍后重试。"
    raw = " ".join(msg.split())
    return raw[:160] + "…" if len(raw) > 160 else raw


# ── codex OAuth 图片编辑（Responses image_generation + 输入图，与内置 image_generate 同源、无需 key）──
_CODEX_BASE_URL = "https://chatgpt.com/backend-api/codex"
_CODEX_CHAT_MODEL = "gpt-5.5"


def _iter_sse_json(response: Any):
    """从 SSE 响应里逐条 yield JSON（容忍比 SDK 新的事件形状）。"""
    import json

    event_name: Optional[str] = None
    data_lines: List[str] = []

    def flush():
        nonlocal event_name, data_lines
        if not data_lines:
            event_name = None
            return None
        raw = "\n".join(data_lines).strip()
        event = event_name
        event_name = None
        data_lines.clear()
        if not raw or raw == "[DONE]":
            return None
        payload = json.loads(raw)
        if isinstance(payload, dict) and event and "type" not in payload:
            payload["type"] = event
        return payload

    for line in response.iter_lines():
        if isinstance(line, bytes):
            line = line.decode("utf-8", errors="replace")
        line = str(line)
        if line == "":
            payload = flush()
            if payload is not None:
                yield payload
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event_name = line[len("event:"):].strip()
        elif line.startswith("data:"):
            data_lines.append(line[len("data:"):].lstrip())

    payload = flush()
    if payload is not None:
        yield payload


def _extract_image_b64(value: Any) -> Optional[str]:
    """从 Responses 事件里取最新的 image b64。"""
    found: Optional[str] = None
    if isinstance(value, dict):
        if value.get("type") == "image_generation_call":
            result = value.get("result")
            if isinstance(result, str) and result:
                found = result
        partial = value.get("partial_image_b64")
        if isinstance(partial, str) and partial:
            found = partial
        for child in value.values():
            nested = _extract_image_b64(child)
            if nested:
                found = nested
    elif isinstance(value, list):
        for child in value:
            nested = _extract_image_b64(child)
            if nested:
                found = nested
    return found


def _codex_edit_image(prompt: str, image_data_uris: List[str], size: str = "1024x1024", quality: str = "medium") -> Optional[str]:
    """用 codex OAuth 的 Responses image_generation（带输入图）做编辑，返回结果 b64。"""
    import httpx

    from agent.auxiliary_client import _codex_cloudflare_headers, _read_codex_access_token

    token = _read_codex_access_token()
    if not token:
        raise RuntimeError("无 Codex/ChatGPT OAuth 凭据，请先登录 Codex（hermes auth codex）")

    content: List[Dict[str, Any]] = [{"type": "input_text", "text": prompt}]
    for uri in image_data_uris:
        content.append({"type": "input_image", "image_url": uri})

    payload = {
        "model": _CODEX_CHAT_MODEL,
        "store": False,
        "instructions": "You edit images: apply the user's instruction to the provided input image(s) using the image_generation tool.",
        "input": [{"type": "message", "role": "user", "content": content}],
        "tools": [{
            "type": "image_generation",
            "model": "gpt-image-2",
            "size": size,
            "quality": quality,
            "output_format": "png",
            "partial_images": 1,
        }],
        "tool_choice": {"type": "allowed_tools", "mode": "required", "tools": [{"type": "image_generation"}]},
        "stream": True,
    }
    headers = _codex_cloudflare_headers(token)
    headers.update({
        "Accept": "text/event-stream",
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    })
    timeout = httpx.Timeout(300.0, connect=30.0, read=300.0, write=30.0, pool=30.0)

    # 上游 SSE 流偶发中途断开（RemoteProtocolError / incomplete chunked read）属瞬时网络抖动：
    # 单发不重试时，一次抖动就让整条脚本流水线在某一镜半路挂掉。对“可重试的连接/流错误”重试几次
    # + 小退避；HTTP 4xx/凭据/配额（已转成 RuntimeError）不在重试之列，直接抛。错误类型与 _friendly() 对齐。
    _RETRYABLE = (
        httpx.RemoteProtocolError, httpx.ReadError, httpx.ReadTimeout,
        httpx.ConnectError, httpx.ConnectTimeout, httpx.WriteError, httpx.PoolTimeout,
    )
    attempts = 3
    image_b64: Optional[str] = None
    for attempt in range(1, attempts + 1):
        try:
            image_b64 = None
            with httpx.Client(timeout=timeout, headers=headers) as http:
                with http.stream("POST", f"{_CODEX_BASE_URL}/responses", json=payload) as resp:
                    try:
                        resp.raise_for_status()
                    except httpx.HTTPStatusError as exc:
                        exc.response.read()
                        raise RuntimeError(f"Codex Responses HTTP {exc.response.status_code}: {exc.response.text[:300]}") from exc
                    for ev in _iter_sse_json(resp):
                        found = _extract_image_b64(ev)
                        if found:
                            image_b64 = found
            return image_b64
        except _RETRYABLE as exc:
            if attempt >= attempts:
                logger.error("codex 出图流连续 %d 次中断，放弃：%s", attempts, type(exc).__name__)
                raise
            backoff = 1.5 * attempt
            logger.warning("codex 出图流中断（第 %d/%d 次，%s），%.1fs 后重试", attempt, attempts, type(exc).__name__, backoff)
            time.sleep(backoff)
    return image_b64


# ── 任务 CRUD ─────────────────────────────────────────────────────────────
@method("media.task.create")
def _(rid, params: dict) -> dict:
    title = ((params or {}).get("title") or "").strip()
    task_id = _new_id("task")
    _assets_dir(task_id)  # 建目录
    task = {
        "id": task_id,
        "title": title,
        "cover": None,
        "source": ((params or {}).get("source") or "free"),
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "updated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "steps": [],
    }
    _script = (params or {}).get("script")
    if isinstance(_script, dict):
        task["script"] = _script  # 原始脚本（shots/looks），供「继续创作」从断点续跑（#97）
        if _script.get("caption"):
            task["caption"] = _script["caption"]  # 初始发布文案=脚本「发布文案」段，可在「发布文案」编辑覆盖
    _md = (params or {}).get("script_md")
    if isinstance(_md, str) and _md.strip():
        task["script_md"] = _md  # 原始开拍清单 md 全文（拷贝一份留档，#101）
    _save_task(task)
    return _ok(rid, {"task": task})


def _latest_asset_ts(assets: List[Dict[str, str]], created_at: Optional[str]) -> float:
    """作品排序键：最后产出素材的时间（epoch）——按「最后一个镜头/作品」排，不受标记/发布/备注等
    元数据操作刷新 updated_at 的影响（id 形如 asset_YYYYMMDD_HHMMSS_xxx）。空作品用 created_at 兜底。"""
    best = 0.0
    for a in assets:
        m = re.search(r"_(\d{8}_\d{6})_", a.get("id", ""))
        if m:
            try:
                best = max(best, datetime.datetime.strptime(m.group(1), "%Y%m%d_%H%M%S").timestamp())
            except ValueError:
                pass
    if best == 0.0 and created_at:
        try:
            best = datetime.datetime.fromisoformat(created_at).timestamp()
        except ValueError:
            pass
    return best


@method("media.task.list")
def _(rid, params: dict) -> dict:
    out: List[Dict[str, Any]] = []
    root = _media_root()
    for d in root.iterdir() if root.exists() else []:
        if d.is_dir() and _safe_id(d.name):
            t = _load_task(d.name)
            if t:
                summ = _task_summary(t)
                hidden = set(t.get("hidden") or [])
                vis = [a for a in _list_assets(d.name) if a["id"] not in hidden]
                summ["last_asset"] = vis[-1] if vis else None  # 瀑布流封面：最后一个可见素材（图/视频）
                summ["_ts"] = _latest_asset_ts(vis, t.get("created_at"))  # 排序键：最后产出时间（不受元数据操作的 updated_at 影响）
                out.append(summ)
    out.sort(key=lambda t: t.get("_ts") or 0.0, reverse=True)
    for t in out:
        t.pop("_ts", None)  # 排序辅助字段，不外泄给前端
    return _ok(rid, {"tasks": out})


@method("media.task.get")
def _(rid, params: dict) -> dict:
    task_id = _safe_id((params or {}).get("task_id"))
    if not task_id:
        return _err(rid, _ERR_MEDIA + 1, "缺少 task_id")
    task = _load_task(task_id)
    if not task:
        return _err(rid, _ERR_MEDIA + 2, "任务不存在")
    hidden = set(task.get("hidden") or [])  # 假删除：隐藏但不删文件
    notes = task.get("notes") or {}  # 用户备注：asset_id→文本
    adopted = set(task.get("adopted") or [])  # 「采用」标记：可用素材
    vis = [a for a in _list_assets(task_id) if a["id"] not in hidden]
    for a in vis:
        n = notes.get(a["id"])
        if n:
            a["note"] = n
        if a["id"] in adopted:
            a["adopted"] = True
        p = _resolve_asset_path(task_id, a["id"])  # 真实磁盘路径，供前端原生拖拽到外部 app（CapCut）
        if p:
            a["path"] = str(p)
    task["assets"] = vis
    return _ok(rid, {"task": task})


@method("media.task.delete")
def _(rid, params: dict) -> dict:
    task_id = _safe_id((params or {}).get("task_id"))
    if not task_id:
        return _err(rid, _ERR_MEDIA + 1, "缺少 task_id")
    t = _load_task(task_id)
    if t and t.get("published"):  # 已发布作品保护：先取消发布才能删
        return _err(rid, _ERR_MEDIA + 6, "作品已发布，无法删除（请先取消发布）")
    d = _task_dir(task_id)
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    return _ok(rid, {"deleted": task_id})


@method("media.task.publish")
def _(rid, params: dict) -> dict:
    """标记/取消「已发布」。已发布的作品删除时被拦截，取消后方可删除。"""
    p = params or {}
    task_id = _safe_id(p.get("task_id"))
    task = _load_task(task_id) if task_id else None
    if not task:
        return _err(rid, _ERR_MEDIA + 2, "任务不存在")
    task["published"] = bool(p.get("published"))
    _save_task(task)
    return _ok(rid, {"published": task["published"]})


@method("media.task.export")
def _(rid, params: dict) -> dict:
    """把作品素材复制到目标文件夹，用可读文件名「作品标题-镜头名-类型.ext」便于归档识别。
    内部 asset 文件名（系统引用键）一个不动，只复制出可读副本——零风险。"""
    import shutil

    p = params or {}
    task_id = _safe_id(p.get("task_id"))
    task = _load_task(task_id) if task_id else None
    if not task:
        return _err(rid, _ERR_MEDIA + 2, "任务不存在")
    dest = p.get("dest_dir")
    if not isinstance(dest, str) or not dest.strip():
        return _err(rid, _ERR_MEDIA + 1, "缺少导出目录")
    dest_path = Path(dest)
    if not dest_path.is_dir():
        return _err(rid, _ERR_MEDIA + 2, "导出目录不存在")
    title = _sanitize_filename(task.get("title") or "未命名作品")
    source = task.get("source") or "free"
    units = (task.get("script") or {}).get("shots") or (task.get("script") or {}).get("looks") or []
    img_label = "定妆照" if source == "styling" else "首帧"
    # 按 step 顺序给每个产出素材起可读名（image_edit/video_gen 各自计第几镜）。
    plan: List[Tuple[str, str]] = []
    used = set()
    img_k = vid_k = 0
    for s in task.get("steps", []):
        kind = s.get("kind")
        out = s.get("output_asset")
        if not out:
            continue
        if kind == "image_edit":
            img_k += 1
            plan.append((out, f"{title}-{_shot_name(units, img_k - 1, img_k)}-{img_label}"))
        elif kind == "video_gen":
            vid_k += 1
            plan.append((out, f"{title}-{_shot_name(units, vid_k - 1, vid_k)}-视频"))
        elif kind == "image_gen":
            img_k += 1
            plan.append((out, f"{title}-图{img_k}"))
        elif kind == "compose":
            plan.append((out, f"{title}-作品"))
        else:
            continue
        used.add(out)
    # 其余素材（上传参考图等，不在 step 产出里）
    other_k = 0
    for a in _list_assets(task_id):
        if a["id"] in used:
            continue
        other_k += 1
        plan.append((a["id"], f"{title}-素材{other_k}"))
    # 复制（同名加序号去重）
    exported = 0
    seen: Dict[str, int] = {}
    for asset_id, base in plan:
        src = _resolve_asset_path(task_id, asset_id)
        if not src or not src.exists():
            continue
        n = seen.get(base, 0)
        seen[base] = n + 1
        name = base if n == 0 else f"{base}({n})"
        try:
            shutil.copyfile(src, dest_path / f"{name}{src.suffix}")
            exported += 1
        except Exception:
            logger.exception("导出素材失败 %s/%s", task_id, asset_id)
    return _ok(rid, {"exported": exported, "dest": str(dest_path)})


@method("media.task.attach_script")
def _(rid, params: dict) -> dict:
    """给现有作品补关联原始脚本（#101 历史作品迁移用）：存解析结构 script + 原文 script_md +
    发布文案 caption（不覆盖用户已编辑的）；作品标为脚本来源。"""
    p = params or {}
    task_id = _safe_id(p.get("task_id"))
    task = _load_task(task_id) if task_id else None
    if not task:
        return _err(rid, _ERR_MEDIA + 2, "任务不存在")
    sc = p.get("script")
    if isinstance(sc, dict):
        task["script"] = sc
        if sc.get("caption") and not (task.get("caption") or "").strip():
            task["caption"] = sc["caption"]
    md = p.get("script_md")
    if isinstance(md, str) and md.strip():
        task["script_md"] = md
    task["source"] = task.get("source") or "script"
    _save_task(task)
    return _ok(rid, {"ok": True, "shots": len((sc or {}).get("shots") or [])})


@method("media.task.set_caption")
def _(rid, params: dict) -> dict:
    """保存作品的「发布文案」（默认取脚本『## 发布文案』整段，用户可多次编辑覆盖）。"""
    p = params or {}
    task_id = _safe_id(p.get("task_id"))
    task = _load_task(task_id) if task_id else None
    if not task:
        return _err(rid, _ERR_MEDIA + 2, "任务不存在")
    task["caption"] = str(p.get("caption") or "")
    _save_task(task)
    return _ok(rid, {"caption": task["caption"]})


@method("media.task.set_source")
def _(rid, params: dict) -> dict:
    """手动标记作品来源（script/styling/free）——给 #96 之前的历史作品补来源标识（只补角标，
    历史作品无原始 script、仍不能「继续创作」）。"""
    p = params or {}
    task_id = _safe_id(p.get("task_id"))
    task = _load_task(task_id) if task_id else None
    if not task:
        return _err(rid, _ERR_MEDIA + 2, "任务不存在")
    src = p.get("source")
    if src not in ("script", "styling", "template", "free"):
        return _err(rid, _ERR_MEDIA + 1, "无效来源（script/styling/template/free）")
    task["source"] = src
    _save_task(task)
    return _ok(rid, {"source": src})


@method("media.task.rename")
def _(rid, params: dict) -> dict:
    p = params or {}
    task_id = _safe_id(p.get("task_id"))
    if not task_id:
        return _err(rid, _ERR_MEDIA + 1, "缺少 task_id")
    task = _load_task(task_id)
    if not task:
        return _err(rid, _ERR_MEDIA + 2, "任务不存在")
    task["title"] = (p.get("title") or "").strip()
    _save_task(task)
    return _ok(rid, {"task": _task_summary(task)})


@method("media.asset.hide")
def _(rid, params: dict) -> dict:
    """假删除：把某素材加入 hidden（task.get 不再返回），文件保留。"""
    p = params or {}
    task_id = _safe_id(p.get("task_id"))
    task = _load_task(task_id) if task_id else None
    if not task:
        return _err(rid, _ERR_MEDIA + 2, "任务不存在")
    asset_id = _safe_id(p.get("asset_id"))
    if not asset_id:
        return _err(rid, _ERR_MEDIA + 1, "缺少 asset_id")
    hidden = task.get("hidden") or []
    if asset_id not in hidden:
        hidden.append(asset_id)
    task["hidden"] = hidden
    _save_task(task)
    return _ok(rid, {"hidden": asset_id})


@method("media.asset.note")
def _(rid, params: dict) -> dict:
    """给某素材加/改备注（记录问题）。note 留空=删除该备注。备注存 task.json 的 notes 映射(asset_id→文本)，与 hidden 并列。"""
    p = params or {}
    task_id = _safe_id(p.get("task_id"))
    task = _load_task(task_id) if task_id else None
    if not task:
        return _err(rid, _ERR_MEDIA + 2, "任务不存在")
    asset_id = _safe_id(p.get("asset_id"))
    if not asset_id:
        return _err(rid, _ERR_MEDIA + 1, "缺少 asset_id")
    note = (p.get("note") or "").strip()
    notes = task.get("notes") or {}
    if note:
        notes[asset_id] = note
    else:
        notes.pop(asset_id, None)  # 空串=删除备注
    task["notes"] = notes
    _save_task(task)
    return _ok(rid, {"asset_id": asset_id, "note": note})


@method("media.asset.adopt")
def _(rid, params: dict) -> dict:
    """标记/取消「采用」（标记该素材可用）。adopted 存 task.json 的 adopted 列表，与 hidden/notes 并列。"""
    p = params or {}
    task_id = _safe_id(p.get("task_id"))
    task = _load_task(task_id) if task_id else None
    if not task:
        return _err(rid, _ERR_MEDIA + 2, "任务不存在")
    asset_id = _safe_id(p.get("asset_id"))
    if not asset_id:
        return _err(rid, _ERR_MEDIA + 1, "缺少 asset_id")
    adopted = bool(p.get("adopted"))
    lst = task.get("adopted") or []
    if adopted:
        if asset_id not in lst:
            lst.append(asset_id)
    else:
        lst = [x for x in lst if x != asset_id]  # 取消采用
    task["adopted"] = lst
    _save_task(task)
    return _ok(rid, {"asset_id": asset_id, "adopted": adopted})


# ── 上传 / 取件 ───────────────────────────────────────────────────────────
@method("media.upload")
def _(rid, params: dict) -> dict:
    """本地图片上传为输入素材：{task_id, filename, data_b64} → asset。"""
    p = params or {}
    task_id = _safe_id(p.get("task_id"))
    if not task_id or not _load_task(task_id):
        return _err(rid, _ERR_MEDIA + 2, "任务不存在")
    data_b64 = p.get("data_b64")
    if not isinstance(data_b64, str) or not data_b64:
        return _err(rid, _ERR_MEDIA + 1, "缺少 data_b64")
    # 允许 dataURI 前缀
    if data_b64.startswith("data:"):
        data_b64 = data_b64.split(",", 1)[-1]
    ext = (Path(str(p.get("filename") or "")).suffix.lstrip(".") or "png").lower()
    asset_id = _new_id("asset")
    try:
        (_assets_dir(task_id) / f"{asset_id}.{ext}").write_bytes(base64.b64decode(data_b64))
    except Exception as e:
        return _err(rid, _ERR_MEDIA + 3, f"上传失败：{_friendly(e)}")
    return _ok(rid, {"asset": {"id": asset_id, "type": "image", "ext": ext}})


@method("media.asset")
def _(rid, params: dict) -> dict:
    """取 asset 内容（base64 + mime），供前端展示。thumb=True 时返回缩略图（小 webp，图/视频统一首帧），
    用于素材区/作品库瓦片——避免每个瓦片都拉全量原文件（慢）。"""
    p = params or {}
    task_id = _safe_id(p.get("task_id"))
    asset_id = p.get("asset_id")
    if not task_id:
        return _err(rid, _ERR_MEDIA + 1, "缺少 task_id")
    path = _resolve_asset_path(task_id, asset_id or "")
    if not path or not path.exists():
        return _err(rid, _ERR_MEDIA + 2, "素材不存在")
    if p.get("thumb"):
        tb = _asset_thumb(task_id, str(asset_id), path)
        if tb:
            return _ok(rid, {"data_b64": tb[0], "mime": tb[1]})
        # 缩略图失败兜底：图片回原文件，视频无缩略图则报错让前端占位
        if path.suffix.lower() in _VIDEO_EXTS:
            return _err(rid, _ERR_MEDIA + 2, "缩略图生成失败")
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return _ok(rid, {"data_b64": b64, "mime": mime})


@method("media.asset.path")
def _(rid, params: dict) -> dict:
    """返回 asset 的本地绝对路径（供桌面端「打开文件位置」/用默认应用打开）。"""
    p = params or {}
    task_id = _safe_id(p.get("task_id"))
    asset_id = p.get("asset_id")
    if not task_id:
        return _err(rid, _ERR_MEDIA + 1, "缺少 task_id")
    path = _resolve_asset_path(task_id, asset_id or "")
    if not path or not path.exists():
        return _err(rid, _ERR_MEDIA + 2, "素材不存在")
    return _ok(rid, {"path": str(path.resolve())})


# ── 生成：文生图 ──────────────────────────────────────────────────────────
@method("media.image.generate")
def _(rid, params: dict) -> dict:
    p = params or {}
    task_id = _safe_id(p.get("task_id"))
    task = _load_task(task_id) if task_id else None
    if not task:
        return _err(rid, _ERR_MEDIA + 2, "任务不存在")
    prompt = (p.get("prompt") or "").strip()
    if not prompt:
        return _err(rid, _ERR_MEDIA + 1, "缺少提示词")
    aspect = (p.get("aspect_ratio") or "1:1").strip()

    try:
        from agent.image_gen_registry import get_active_provider
        from hermes_cli.plugins import _ensure_plugins_discovered

        _ensure_plugins_discovered()  # 确保 provider 已注册（网关冷启动时注册表可能尚空）
        provider = get_active_provider()
        if provider is None:
            return _err(rid, _ERR_MEDIA + 4, "未配置图片 provider（请在配置里设 image_gen.provider，如 openai-codex/xai）")
        result = provider.generate(prompt, aspect_ratio=aspect)
    except Exception as e:
        logger.exception("media.image.generate failed")
        return _err(rid, _ERR_MEDIA, _friendly(e))

    if not result or not result.get("success"):
        return _err(rid, _ERR_MEDIA + 5, (result or {}).get("error") or "图片生成失败")

    asset_id = _new_id("asset")
    try:
        filename, _ext = _materialize(result["image"], _assets_dir(task_id), asset_id)
    except Exception as e:
        return _err(rid, _ERR_MEDIA + 6, f"产物落盘失败：{_friendly(e)}")

    step = {
        "id": _new_id("step"),
        "kind": "image_gen",
        "prompt": prompt,
        "input_assets": [],
        "params": {"aspect_ratio": aspect},
        "output_asset": asset_id,
        "output_type": "image",
        "provider": result.get("provider"),
        "model": result.get("model"),
        "status": "done",
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    _append_step(task, step)
    return _ok(rid, {"step": step})


# ── 生成：图片编辑（≤3 图 + 提示词，gpt-image-2 images.edit）────────────────
@method("media.image.edit")
def _(rid, params: dict) -> dict:
    p = params or {}
    task_id = _safe_id(p.get("task_id"))
    task = _load_task(task_id) if task_id else None
    if not task:
        return _err(rid, _ERR_MEDIA + 2, "任务不存在")
    prompt = (p.get("prompt") or "").strip()
    if not prompt:
        return _err(rid, _ERR_MEDIA + 1, "缺少提示词")
    inputs = [a for a in (p.get("input_assets") or []) if _safe_id(a)][:_MAX_EDIT_IMAGES]
    if not inputs:
        return _err(rid, _ERR_MEDIA + 1, "图片编辑需至少 1 张输入图")

    # 输入图转 data URI；走 codex OAuth 的 Responses 编辑（与内置 image_generate 同源、无需 key）。
    uris: List[str] = []
    for a in inputs:
        u = _asset_data_uri(task_id, a)
        if not u:
            return _err(rid, _ERR_MEDIA + 2, "部分输入素材不存在")
        uris.append(u)

    try:
        b64 = _codex_edit_image(prompt, uris)
    except Exception as e:
        logger.exception("media.image.edit failed")
        return _err(rid, _ERR_MEDIA, _friendly(e))

    if not b64:
        return _err(rid, _ERR_MEDIA + 5, "编辑失败：模型未返回图片")

    asset_id = _new_id("asset")
    (_assets_dir(task_id) / f"{asset_id}.png").write_bytes(base64.b64decode(b64))

    step = {
        "id": _new_id("step"),
        "kind": "image_edit",
        "prompt": prompt,
        "input_assets": inputs,
        "params": {},
        "output_asset": asset_id,
        "output_type": "image",
        "provider": "openai-codex",
        "model": "gpt-image-2",
        "status": "done",
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    _append_step(task, step)
    return _ok(rid, {"step": step})


# ── 生成：图生视频（≤7 图 + 提示词 + 分辨率 + 时长，xAI grok）──────────────
@method("media.video.generate")
def _(rid, params: dict) -> dict:
    p = params or {}
    task_id = _safe_id(p.get("task_id"))
    task = _load_task(task_id) if task_id else None
    if not task:
        return _err(rid, _ERR_MEDIA + 2, "任务不存在")
    prompt = (p.get("prompt") or "").strip()
    inputs = [a for a in (p.get("input_assets") or []) if _safe_id(a)][:_MAX_VIDEO_IMAGES]
    if not prompt and not inputs:
        return _err(rid, _ERR_MEDIA + 1, "视频生成需提示词或至少 1 张图")
    resolution = (p.get("resolution") or "720p").strip()
    if resolution not in _VALID_RESOLUTIONS:
        resolution = "720p"
    duration = p.get("duration")
    try:
        duration = int(duration) if duration is not None else None
    except (TypeError, ValueError):
        duration = None

    # 输入素材转 data URI（provider 接受 URL / data URI）。
    # xAI grok 约束：image_url（单图 i2v）与 reference_image_urls（≤7 参考图）互斥，不能并存
    # （plugins/video_gen/xai/__init__.py:391 conflicting_inputs）。故：
    #   单图 → image_url（动画化这张图，grok-imagine-video-1.5）
    #   多图 → 全部作参考图（grok-imagine-video + reference_images，不设 image_url）
    image_url = None
    reference = None
    if inputs:
        uris = [_asset_data_uri(task_id, a) for a in inputs]
        uris = [u for u in uris if u]
        if not uris:
            return _err(rid, _ERR_MEDIA + 2, "输入素材不存在")
        if len(uris) == 1:
            image_url = uris[0]          # 单图：图生视频（动画化首帧）
        else:
            reference = uris             # 多图：全部作参考图（避开与 image_url 并存的冲突）

    aspect = _image_aspect_ratio(task_id, inputs[0]) if inputs else None  # 按源图宽高比，避免默认 16:9 拉伸

    try:
        from agent.video_gen_registry import get_active_provider
        from hermes_cli.plugins import _ensure_plugins_discovered

        _ensure_plugins_discovered()  # 确保 provider 已注册
        provider = get_active_provider()
        if provider is None:
            return _err(rid, _ERR_MEDIA + 4, "未配置视频 provider（请配 video_gen.provider=xai 并设 XAI_API_KEY）")
        result = provider.generate(
            prompt,
            image_url=image_url,
            reference_image_urls=reference,
            duration=duration,
            resolution=resolution,
            **({"aspect_ratio": aspect} if aspect else {}),
        )
    except Exception as e:
        logger.exception("media.video.generate failed")
        return _err(rid, _ERR_MEDIA, _friendly(e))

    if not result or not result.get("success"):
        return _err(rid, _ERR_MEDIA + 5, (result or {}).get("error") or "视频生成失败")

    asset_id = _new_id("asset")
    try:
        _materialize(result["video"], _assets_dir(task_id), asset_id)
    except Exception as e:
        return _err(rid, _ERR_MEDIA + 6, f"产物落盘失败：{_friendly(e)}")

    step = {
        "id": _new_id("step"),
        "kind": "video_gen",
        "prompt": prompt,
        "input_assets": inputs,
        "params": {"resolution": resolution, "duration": result.get("duration") or duration},
        "output_asset": asset_id,
        "output_type": "video",
        "provider": result.get("provider"),
        "model": result.get("model"),
        "status": "done",
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    _append_step(task, step)
    return _ok(rid, {"step": step})


# ── 合成作品：把任务里所有视频素材按时间顺序拼接成一个完整视频（ffmpeg）──────────
def _probe_dims(path: Path) -> Optional[Tuple[int, int]]:
    try:
        r = subprocess.run(
            [_ffbin("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
             "-of", "csv=s=x:p=0", str(path)],
            capture_output=True, text=True, timeout=30,
        )
        wh = r.stdout.strip().split("x")
        if len(wh) == 2:
            return int(wh[0]), int(wh[1])
    except Exception:
        logger.debug("ffprobe dims failed: %s", path, exc_info=True)
    return None


def _has_audio(path: Path) -> bool:
    try:
        r = subprocess.run(
            [_ffbin("ffprobe"), "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=30,
        )
        return bool(r.stdout.strip())
    except Exception:
        return False


def _concat_videos(paths: List[Path], out: Path) -> None:
    """ffmpeg concat filter 重编码拼接：归一化到第一段尺寸/30fps；全段都有音轨才带音频。"""
    w, h = _probe_dims(paths[0]) or (720, 1280)
    with_audio = all(_has_audio(p) for p in paths)
    n = len(paths)
    cmd: List[str] = [_ffbin("ffmpeg"), "-y"]
    for p in paths:
        cmd += ["-i", str(p)]
    # 各段归一化到第一段尺寸：**铺满裁切（cover + center-crop），不补黑边**——
    # 之前用 decrease+pad，比例略有差异(如 426×640 拼 480×720)就会在边缘留黑边。
    parts = [
        f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h},setsar=1,fps=30[v{i}]"
        for i in range(n)
    ]
    fc = ";".join(parts) + ";"
    if with_audio:
        fc += "".join(f"[v{i}][{i}:a]" for i in range(n)) + f"concat=n={n}:v=1:a=1[outv][outa]"
        maps = ["-map", "[outv]", "-map", "[outa]", "-c:a", "aac"]
    else:
        fc += "".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[outv]"
        maps = ["-map", "[outv]"]
    cmd += ["-filter_complex", fc, *maps, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg concat 失败: {(r.stderr or '')[-400:]}")


@method("media.compose")
def _(rid, params: dict) -> dict:
    """把作品里所有可见视频素材按时间顺序拼成一个完整「作品」视频（落盘 work_ 前缀，role=work）。"""
    p = params or {}
    task_id = _safe_id(p.get("task_id"))
    task = _load_task(task_id) if task_id else None
    if not task:
        return _err(rid, _ERR_MEDIA + 2, "任务不存在")
    hidden = set(task.get("hidden") or [])
    # 本作品全部可见视频素材（含已合成的「作品」——用户显式指定顺序时允许再选用）。
    all_video_ids = {
        a["id"] for a in _list_assets(task_id) if a["type"] == "video" and a["id"] not in hidden
    }
    requested = (params or {}).get("asset_ids")
    if isinstance(requested, list) and requested:
        # 用户指定：严格保留点击顺序，由用户决定哪几段、什么顺序；校验每个都是本作品的可见视频。
        vids = [v for v in requested if isinstance(v, str)]
        if any(v not in all_video_ids for v in vids):
            return _err(rid, _ERR_MEDIA + 2, "合成选择里含非法或非视频素材")
    else:
        # 未指定（旧行为）：所有可见视频、排除已有「作品」、按时间戳顺序。
        vids = [
            a["id"] for a in _list_assets(task_id)
            if a["type"] == "video" and a["id"] not in hidden and not a["id"].startswith("work_")
        ]
    if len(vids) < 2:
        return _err(rid, _ERR_MEDIA + 1, "至少需要 2 段视频才能合成作品")
    paths = [_resolve_asset_path(task_id, v) for v in vids]
    paths = [pp for pp in paths if pp and pp.exists()]
    if len(paths) < 2:
        return _err(rid, _ERR_MEDIA + 2, "视频素材文件缺失")

    work_id = _new_id("work")
    out = _assets_dir(task_id) / f"{work_id}.mp4"
    try:
        _concat_videos(paths, out)
    except Exception as e:
        logger.exception("media.compose failed")
        return _err(rid, _ERR_MEDIA + 5, f"合成失败：{_friendly(e)}")

    step = {
        "id": _new_id("step"),
        "kind": "compose",
        "prompt": f"合成 {len(vids)} 段视频为作品",
        "input_assets": vids,
        "params": {},
        "output_asset": work_id,
        "output_type": "video",
        "provider": "ffmpeg",
        "model": "concat",
        "status": "done",
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    _append_step(task, step)
    return _ok(rid, {"step": step})


# ── 角色库（全局，跨作品复用）+ 脚本创作（开拍清单 md 解析）─────────────────
def _characters_dir() -> Path:
    d = _media_root() / "characters"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ── 创作模板（「从模板创建」需求5）──────────────────────────────────────
# 模板 = 预置提示词 + 模式（image=图生图走 image.edit / video=图生视频走 video.generate）。
# 内置 20 个（10 图 + 10 视频，策展，参考 SuperGrok「从模板创建」+ 拓宽覆盖面）；
# 用户自定义模板落 ${HERMES_HOME}/media/templates.json，与内置混排。前端点卡→上传图→直接生成。
_BUILTIN_TEMPLATES: List[Dict[str, Any]] = [
    # —— 图生图（image.edit）——
    {"id": "img_headshot", "name": "专业头像", "mode": "image", "desc": "证件级商务头像，棚拍灯光",
     "prompt": "Transform this photo into a professional corporate headshot: clean studio lighting, neutral soft gray background, sharp focus, smart business attire, confident friendly expression, high-end LinkedIn profile quality. Preserve the person's facial identity and likeness."},
    {"id": "img_chibi", "name": "Q版手办", "mode": "image", "desc": "可爱大头 Q 版 3D 手办",
     "prompt": "Turn the subject into an adorable chibi-style 3D collectible figurine: oversized cute head, big sparkly eyes, small body, soft toy-like rendering, vibrant colors, clean studio background, glossy figure aesthetic. Keep the recognizable features."},
    {"id": "img_ghibli", "name": "吉卜力风格", "mode": "image", "desc": "宫崎骏手绘动画质感",
     "prompt": "Reimagine this image in Studio Ghibli hand-painted anime style: soft watercolor backgrounds, warm gentle lighting, whimsical detailed scenery, expressive eyes, nostalgic dreamy atmosphere. Preserve the subject and composition."},
    {"id": "img_pixar", "name": "皮克斯3D", "mode": "image", "desc": "皮克斯/迪士尼 3D 角色",
     "prompt": "Render the subject as a Pixar / Disney style 3D animated character: smooth stylized 3D modeling, expressive large eyes, soft subsurface skin, cinematic lighting, charming friendly look. Keep the recognizable identity."},
    {"id": "img_watercolor", "name": "水彩肖像", "mode": "image", "desc": "艺术水彩手绘肖像",
     "prompt": "Convert into an elegant watercolor portrait: visible brush strokes, soft color bleeds, textured paper, loose artistic edges, gentle palette, gallery-quality hand-painted feel. Preserve the likeness."},
    {"id": "img_comic", "name": "美漫风", "mode": "image", "desc": "美式漫画粗线条网点",
     "prompt": "Transform into a bold American comic book illustration: heavy ink outlines, halftone shading, dynamic cel coloring, dramatic comic lighting, graphic-novel aesthetic. Keep the subject recognizable."},
    {"id": "img_product", "name": "电商商品图", "mode": "image", "desc": "干净商品主图，棚拍质感",
     "prompt": "Turn this into a premium e-commerce product shot: pure clean seamless studio background, professional softbox lighting, crisp reflections, sharp detail, minimal elegant composition, ready as an online store hero image. Keep the product accurate."},
    {"id": "img_restore", "name": "老照片修复", "mode": "image", "desc": "修复划痕 + 智能上色",
     "prompt": "Restore and colorize this old photo: remove scratches, dust and creases, repair damage, recover sharpness and detail, add natural realistic colors with balanced tones. Stay faithful to the original people and scene."},
    {"id": "img_bg", "name": "一键换背景", "mode": "image", "desc": "抠主体换唯美新背景",
     "prompt": "Cleanly cut out the main subject and place it on a beautiful new background: soft bokeh studio backdrop with flattering lighting, natural edge blending and realistic contact shadows. Keep the subject perfectly intact."},
    {"id": "img_idphoto", "name": "证件照", "mode": "image", "desc": "标准证件照，纯色背景",
     "prompt": "Convert into a standard formal ID / passport photo: solid pure background (white or light blue), even frontal lighting, neutral expression, business attire, regulation framing, sharp and clean. Preserve the face accurately."},
    # —— 图生视频（video.generate）——
    {"id": "vid_animate", "name": "照片动起来", "mode": "video", "desc": "静图微动·living photo",
     "prompt": "Bring this still photo to life with subtle natural motion: gentle ambient movement, soft breathing, slight hair and fabric sway, drifting light. Seamless realistic living-photo cinemagraph effect."},
    {"id": "vid_talk", "name": "开口说话", "mode": "video", "desc": "人物自然对镜说话",
     "prompt": "Animate the person naturally talking to the camera: realistic lip and mouth movement, natural blinking, subtle head motion and lively facial expression, warm and engaging, as if speaking to you."},
    {"id": "vid_zoom", "name": "电影推镜", "mode": "video", "desc": "缓慢电影感推近镜头",
     "prompt": "Apply a slow cinematic push-in camera move toward the subject: smooth dolly motion, gradual depth and parallax, dramatic film-like feel, professional cinematography."},
    {"id": "vid_product360", "name": "商品360旋转", "mode": "video", "desc": "商品转台 360° 展示",
     "prompt": "Rotate the product smoothly a full 360 degrees on a turntable: steady showcase spin, consistent studio lighting and reflections, premium commercial product video look."},
    {"id": "vid_wind", "name": "微风发丝", "mode": "video", "desc": "微风吹动发丝衣物",
     "prompt": "Add a gentle breeze: hair and clothing softly flowing, subtle drifting strands, light atmospheric movement, dreamy and elegant. Keep the subject in place."},
    {"id": "vid_dance", "name": "活力舞蹈", "mode": "video", "desc": "角色活力舞动",
     "prompt": "Make the character break into a fun energetic dance: rhythmic lively body movements, playful confident motion, dynamic and entertaining, smooth natural animation."},
    {"id": "vid_smile", "name": "微笑表情", "mode": "video", "desc": "自然绽放温暖微笑",
     "prompt": "Animate a natural warm smile growing on the face: subtle eye sparkle, gentle blink, soft cheek movement, genuine lively expression, realistic facial motion."},
    {"id": "vid_clouds", "name": "流云延时", "mode": "video", "desc": "天空流云延时摄影",
     "prompt": "Turn the sky into a beautiful time-lapse: clouds drifting and flowing across the sky, shifting light and shadows, dynamic atmosphere, while keeping the foreground steady."},
    {"id": "vid_turn", "name": "时尚转身", "mode": "video", "desc": "优雅时尚转身对镜",
     "prompt": "Animate an elegant fashion turn: the subject smoothly turning toward the camera, confident model energy, flowing stylish motion, editorial fashion-film feel."},
    {"id": "vid_snow", "name": "氛围飘雪", "mode": "video", "desc": "唯美飘雪氛围动效",
     "prompt": "Add a gentle snowfall to the scene: soft snowflakes drifting down, cozy winter atmosphere, subtle depth and sparkle, magical ambient motion. Keep the subject still."},
]
_VALID_TEMPLATE_MODES = {"image", "video"}


def _templates_file() -> Path:
    return _media_root() / "templates.json"


def _load_user_templates() -> List[Dict[str, Any]]:
    f = _templates_file()
    if not f.exists():
        return []
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        logger.warning("templates.json 解析失败，按空处理")
        return []


def _save_user_templates(items: List[Dict[str, Any]]) -> None:
    _templates_file().write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


@method("media.template.list")
def _(rid, params: dict) -> dict:
    """列出全部创作模板：内置 20（builtin=True）+ 用户自定义（builtin=False，可删）。
    has_thumb=该模板是否已有样例缩略图（thumbs/<id>.webp）。"""
    tdir = _template_thumbs_dir()

    def _meta(t: Dict[str, Any], builtin: bool) -> Dict[str, Any]:
        return {
            **t, "builtin": builtin,
            "has_thumb": (tdir / f"{t['id']}.webp").exists(),
            "has_video": (tdir / f"{t['id']}.mp4").exists(),  # 视频模板的样例短视频（卡片自动播放）
        }

    user = [_meta(t, False) for t in _load_user_templates()]
    builtin = [_meta(t, True) for t in _BUILTIN_TEMPLATES]
    return _ok(rid, {"templates": builtin + user})


@method("media.template.add")
def _(rid, params: dict) -> dict:
    """添加自定义模板：name + prompt + mode（image=生成图 / video=生成视频）。持久化到 templates.json。"""
    p = params or {}
    name = (p.get("name") or "").strip()
    prompt = (p.get("prompt") or "").strip()
    mode = p.get("mode")
    desc = (p.get("desc") or "").strip()
    if not name or not prompt:
        return _err(rid, _ERR_MEDIA + 1, "缺少模板名称或提示词")
    if mode not in _VALID_TEMPLATE_MODES:
        return _err(rid, _ERR_MEDIA + 1, "无效模式（image=生成图 / video=生成视频）")
    tpl = {"id": _new_id("tpl"), "name": name, "mode": mode, "prompt": prompt, "desc": desc}
    items = _load_user_templates()
    items.append(tpl)
    _save_user_templates(items)
    return _ok(rid, {"template": {**tpl, "builtin": False}})


@method("media.template.delete")
def _(rid, params: dict) -> dict:
    """删除一个自定义模板（内置模板不可删）。"""
    tid = (params or {}).get("id")
    if not isinstance(tid, str) or not tid:
        return _err(rid, _ERR_MEDIA + 1, "缺少模板 id")
    if any(t["id"] == tid for t in _BUILTIN_TEMPLATES):
        return _err(rid, _ERR_MEDIA + 1, "内置模板不可删除")
    items = _load_user_templates()
    kept = [t for t in items if t.get("id") != tid]
    if len(kept) == len(items):
        return _err(rid, _ERR_MEDIA + 2, "模板不存在")
    _save_user_templates(kept)
    return _ok(rid, {"deleted": tid})


# 模板样例图（卡片缩略图，「默认图」）：脱离 task 直接「文生图」（描述效果成品，非 edit 指令）
# → PIL 缩成小 webp 存 ${HERMES_HOME}/media/templates/thumbs/<id>.webp。视频模板也用代表性静图
# （卡片本就显静态封面、不自动播放）。本机实例生成；分发给所有用户需打包样例图（后置）。
_TEMPLATE_SAMPLES: Dict[str, str] = {
    "img_headshot": "A professional corporate headshot of a confident person in business attire, clean studio lighting, neutral soft gray background, sharp focus, LinkedIn quality, vertical portrait.",
    "img_chibi": "An adorable chibi-style 3D collectible figurine of a cute character with an oversized head and big sparkly eyes, glossy toy rendering, vibrant colors, clean studio background.",
    "img_ghibli": "A Studio Ghibli style hand-painted anime portrait of a cheerful young person, soft watercolor background, warm gentle lighting, whimsical nostalgic atmosphere.",
    "img_pixar": "A Pixar Disney style 3D animated character portrait, smooth stylized rendering, expressive large eyes, soft subsurface skin, cinematic lighting, charming friendly look.",
    "img_watercolor": "An elegant watercolor portrait of a person, visible brush strokes, soft color bleeds, textured paper, gentle pastel palette, artistic gallery quality.",
    "img_comic": "A bold American comic book style illustration of a hero character, heavy ink outlines, halftone shading, dynamic cel coloring, dramatic comic lighting.",
    "img_product": "A premium e-commerce product photo of an elegant cosmetic serum bottle on a pure clean studio background, professional softbox lighting, crisp reflections, minimal.",
    "img_restore": "A beautifully restored and colorized vintage family photograph, sharp recovered detail, natural realistic colors, balanced warm tones, nostalgic.",
    "img_bg": "A portrait of a person cleanly composited onto a soft dreamy bokeh studio backdrop with flattering lighting and natural contact shadows.",
    "img_idphoto": "A standard formal ID passport photo of a person, solid light blue background, even frontal lighting, neutral expression, business attire, sharp and clean.",
    "vid_animate": "A cinemagraph-style portrait conveying a subtle sense of gentle living motion, soft ambient light, lifelike atmosphere, vertical.",
    "vid_talk": "A friendly person looking at the camera mid-speech with a natural lively expression, warm engaging portrait, soft light.",
    "vid_zoom": "A cinematic film-still portrait with shallow depth of field and dramatic movie lighting, sense of a slow camera push-in, vertical.",
    "vid_product360": "A product showcase still of a sleek modern item on a turntable with studio lighting and reflections, premium commercial look.",
    "vid_wind": "A portrait of a person with hair gently flowing in a soft breeze, dreamy elegant atmosphere, natural golden light.",
    "vid_dance": "A dynamic full-body shot of a stylish character in an energetic dance pose, lively and playful, sense of motion.",
    "vid_smile": "A close-up portrait of a person with a warm genuine smile, sparkling eyes, lively cheerful expression, soft light.",
    "vid_clouds": "A scenic landscape with a dramatic sky of flowing clouds at golden hour, vivid atmosphere, sense of a time-lapse.",
    "vid_turn": "An elegant fashion editorial still of a model turning toward the camera, stylish confident energy, studio lighting.",
    "vid_snow": "A cozy winter scene with gentle snowflakes falling, soft magical atmosphere, warm bokeh lights, dreamy.",
}


def _template_thumbs_dir() -> Path:
    d = _media_root() / "templates" / "thumbs"
    d.mkdir(parents=True, exist_ok=True)
    return d


@method("media.template.gen_thumb")
def _(rid, params: dict) -> dict:
    """为某模板生成一张样例图（文生图）→ 缩成小 webp 存 thumbs/<id>.webp。内置用 _TEMPLATE_SAMPLES、
    自定义回退用其 prompt。供卡片展示，best-effort（失败前端回退渐变占位）。"""
    tid = (params or {}).get("id")
    if not isinstance(tid, str) or not tid:
        return _err(rid, _ERR_MEDIA + 1, "缺少模板 id")
    sample = _TEMPLATE_SAMPLES.get(tid)
    if not sample:
        ut = next((t for t in _load_user_templates() if t.get("id") == tid), None)
        sample = (ut or {}).get("prompt")
    if not sample:
        return _err(rid, _ERR_MEDIA + 2, "模板不存在或无样例提示词")
    try:
        from agent.image_gen_registry import get_active_provider
        from hermes_cli.plugins import _ensure_plugins_discovered

        _ensure_plugins_discovered()
        provider = get_active_provider()
        if provider is None:
            return _err(rid, _ERR_MEDIA + 4, "未配置图片 provider")
        result = provider.generate(sample, aspect_ratio="3:4")
    except Exception as e:
        logger.exception("media.template.gen_thumb failed")
        return _err(rid, _ERR_MEDIA, _friendly(e))
    if not result or not result.get("success"):
        return _err(rid, _ERR_MEDIA + 5, (result or {}).get("error") or "样例图生成失败")
    tdir = _template_thumbs_dir()
    try:
        fname, _ext = _materialize(result["image"], tdir, f"_raw_{tid}")
        from PIL import Image

        raw = tdir / fname
        with Image.open(raw) as im:
            im = im.convert("RGB")
            # 居中裁到 3:4 竖图（卡片比例）：provider 偶尔不守比例出横/方图，统一裁竖避免卡片里被裁突兀，
            # 也保证后续以此当图生视频首帧时出竖屏视频（不被 16:9 拉伸）。
            w, h = im.size
            if w * 4 > h * 3:  # 比 3:4 偏横（w/h > 3/4）→ 裁宽
                nw = max(1, h * 3 // 4)
                im = im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
            elif w * 4 < h * 3:  # 比 3:4 偏竖 → 裁高
                nh = max(1, w * 4 // 3)
                im = im.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
            im.thumbnail((512, 512))
            im.save(tdir / f"{tid}.webp", "WEBP", quality=82)
        raw.unlink(missing_ok=True)
    except Exception as e:
        return _err(rid, _ERR_MEDIA + 6, f"样例图落盘失败：{_friendly(e)}")
    return _ok(rid, {"id": tid, "ok": True})


@method("media.template.thumb")
def _(rid, params: dict) -> dict:
    """取某模板样例图（base64+mime）。无则 error（前端回退渐变占位）。"""
    tid = (params or {}).get("id")
    if not isinstance(tid, str) or not tid:
        return _err(rid, _ERR_MEDIA + 1, "缺少模板 id")
    f = _template_thumbs_dir() / f"{tid}.webp"
    if not f.exists():
        return _err(rid, _ERR_MEDIA + 2, "无样例图")
    return _ok(rid, {"data_b64": base64.b64encode(f.read_bytes()).decode(), "mime": "image/webp"})


@method("media.template.gen_video_sample")
def _(rid, params: dict) -> dict:
    """为某视频模板生成一条短视频样例（卡片静音循环自动播放）：用已生成的静图样例当首帧 → 图生视频
    → 存 thumbs/<id>.mp4。仅 video 模板，须先有静图（gen_thumb）。慢（provider 出片几分钟），best-effort。"""
    tid = (params or {}).get("id")
    if not isinstance(tid, str) or not tid:
        return _err(rid, _ERR_MEDIA + 1, "缺少模板 id")
    tpl = next((t for t in _BUILTIN_TEMPLATES if t["id"] == tid), None)
    if tpl is None:
        tpl = next((t for t in _load_user_templates() if t.get("id") == tid), None)
    if not tpl or tpl.get("mode") != "video":
        return _err(rid, _ERR_MEDIA + 2, "仅视频模板可生成视频样例")
    tdir = _template_thumbs_dir()
    still = tdir / f"{tid}.webp"
    if not still.exists():
        return _err(rid, _ERR_MEDIA + 2, "请先生成该模板的静图样例（gen_thumb）")
    # 静图 → jpeg data URI 当首帧（provider 对 webp 兼容性不稳，转 jpeg 稳妥）。
    try:
        import io

        from PIL import Image

        buf = io.BytesIO()
        with Image.open(still) as im:
            sw, sh = im.size
            im.convert("RGB").save(buf, "JPEG", quality=88)
        data_uri = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
        # 按首帧比例出片，否则 provider 默认 16:9 会把竖图首帧横向拉伸（同 media.video.generate 的做法）。
        aspect = min(_VIDEO_ASPECTS, key=lambda k: abs(_VIDEO_ASPECTS[k] - (sw / sh))) if sw and sh else None
    except Exception as e:
        return _err(rid, _ERR_MEDIA + 6, f"首帧准备失败：{_friendly(e)}")
    try:
        from agent.video_gen_registry import get_active_provider
        from hermes_cli.plugins import _ensure_plugins_discovered

        _ensure_plugins_discovered()
        provider = get_active_provider()
        if provider is None:
            return _err(rid, _ERR_MEDIA + 4, "未配置视频 provider（video_gen.provider=xai + XAI_API_KEY）")
        result = provider.generate(
            tpl["prompt"], image_url=data_uri, resolution="480p",
            **({"aspect_ratio": aspect} if aspect else {}),
        )
    except Exception as e:
        logger.exception("media.template.gen_video_sample failed")
        return _err(rid, _ERR_MEDIA, _friendly(e))
    if not result or not result.get("success"):
        return _err(rid, _ERR_MEDIA + 5, (result or {}).get("error") or "视频样例生成失败")
    try:
        fname, _ext = _materialize(result["video"], tdir, f"_rawvid_{tid}")
        (tdir / fname).replace(tdir / f"{tid}.mp4")
    except Exception as e:
        return _err(rid, _ERR_MEDIA + 6, f"视频样例落盘失败：{_friendly(e)}")
    return _ok(rid, {"id": tid, "ok": True})


@method("media.template.video")
def _(rid, params: dict) -> dict:
    """取某模板样例短视频（base64+mime）。无则 error（前端回退静图/渐变）。"""
    tid = (params or {}).get("id")
    if not isinstance(tid, str) or not tid:
        return _err(rid, _ERR_MEDIA + 1, "缺少模板 id")
    f = _template_thumbs_dir() / f"{tid}.mp4"
    if not f.exists():
        return _err(rid, _ERR_MEDIA + 2, "无视频样例")
    return _ok(rid, {"data_b64": base64.b64encode(f.read_bytes()).decode(), "mime": "video/mp4"})


@method("media.character.list")
def _(rid, params: dict) -> dict:
    out = [
        {"name": p.name, "ext": p.suffix.lstrip(".").lower()}
        for p in sorted(_characters_dir().glob("*"))
        if p.is_file() and not p.name.startswith(".")
    ]
    return _ok(rid, {"characters": out})


@method("media.character.upload")
def _(rid, params: dict) -> dict:
    """上传角色定妆照到角色库，保持原文件名（脚本创作按文件名精确匹配）。"""
    p = params or {}
    name = Path((p.get("filename") or "").strip()).name  # 只取 basename，防目录穿越
    data_b64 = p.get("data_b64")
    if not name or name.startswith(".") or not isinstance(data_b64, str) or not data_b64:
        return _err(rid, _ERR_MEDIA + 1, "缺少合法 filename / data_b64")
    if data_b64.startswith("data:"):
        data_b64 = data_b64.split(",", 1)[-1]
    try:
        (_characters_dir() / name).write_bytes(base64.b64decode(data_b64))
    except Exception as e:
        return _err(rid, _ERR_MEDIA + 3, f"上传失败：{_friendly(e)}")
    return _ok(rid, {"character": {"name": name, "ext": Path(name).suffix.lstrip(".").lower()}})


@method("media.character.use")
def _(rid, params: dict) -> dict:
    """把角色库里的 name 复制进 task 的 assets，返回新 asset（供后续 image.edit 当参考图）。"""
    p = params or {}
    task_id = _safe_id(p.get("task_id"))
    if not task_id or not _load_task(task_id):
        return _err(rid, _ERR_MEDIA + 2, "任务不存在")
    name = Path((p.get("name") or "").strip()).name
    src = _characters_dir() / name
    if not name or not src.exists():
        return _err(rid, _ERR_MEDIA + 2, f"角色素材不存在：{name}")
    ext = src.suffix.lstrip(".").lower() or "jpg"
    asset_id = _new_id("asset")
    try:
        shutil.copyfile(src, _assets_dir(task_id) / f"{asset_id}.{ext}")
    except Exception as e:
        return _err(rid, _ERR_MEDIA + 3, f"复制角色失败：{_friendly(e)}")
    return _ok(rid, {"asset": {"id": asset_id, "type": "image", "ext": ext}})


@method("media.script.parse")
def _(rid, params: dict) -> dict:
    """解析开拍清单 md → {title, shots:[{ref_image, first_frame_prompt, video_prompt}]}。"""
    md = (params or {}).get("md_text") or ""
    if not isinstance(md, str) or not md.strip():
        return _err(rid, _ERR_MEDIA + 1, "缺少 md_text")
    tm = re.search(r"《([^》]+)》", md)  # 标题优先取《》内，否则第一个 # 行
    if tm:
        title = tm.group(1).strip()
    else:
        hm = re.search(r"^#\s+(.+)$", md, re.M)
        title = hm.group(1).strip() if hm else "脚本作品"
    shots = []
    for blk in re.split(r"\n##\s+", "\n" + md):  # 按 "## " 切块，只取含【S 的镜头块
        if not blk.lstrip().startswith("【S"):
            continue
        # 标签与冒号之间允许夹注（如「图生视频（强制轮流）：」），用 [^\n:：]* 容错——
        # 否则只有写成纯「图生视频：」的镜头能解析出来（曾导致 3 镜清单只解析出 1 镜）。
        ref_m = re.search(r"参考图[^\n:：]*[:：]\s*`([^`]+)`", blk)
        ff_m = re.search(r"首帧图[^\n:：]*[:：]\*\*\s*\n```[^\n]*\n(.*?)\n```", blk, re.S)
        vid_m = re.search(r"图生视频[^\n:：]*[:：]\*\*\s*\n```[^\n]*\n(.*?)\n```", blk, re.S)
        if not (ref_m and ff_m and vid_m):
            continue
        name_m = re.search(r"【([^】]+)】", blk)
        shots.append({
            "name": name_m.group(1).strip() if name_m else "",  # 镜头名（【】内），供导出归档可读命名
            "ref_image": Path(ref_m.group(1).strip()).name,  # 取 basename（去掉 定妆照/ 前缀）
            "first_frame_prompt": ff_m.group(1).strip(),
            "video_prompt": vid_m.group(1).strip(),
        })
    if not shots:
        return _err(rid, _ERR_MEDIA + 5, "未解析出镜头（检查格式：参考图 / **首帧图：** / **图生视频：** 代码块）")
    # 发布文案：取「## …发布文案…」标题之后、到下一个 ## 或 --- 之前的整段（标题候选+正文+话题）。
    cap_m = re.search(r"##[^\n]*发布文案[^\n]*\n(.*?)(?=\n##\s|\n---|\Z)", md, re.S)
    caption = _clean_caption(cap_m.group(1)) if cap_m else ""
    # 封面（#2）：「## …封面设计…」段里的 参考图 + 第一个代码块（封面生成提示词）→ 图生图。
    cover = None
    cov_blk_m = re.search(r"##[^\n]*封面设计[^\n]*\n(.*?)(?=\n##\s|\Z)", md, re.S)
    if cov_blk_m:
        cov_blk = cov_blk_m.group(1)
        cref_m = re.search(r"参考图[^\n:：]*[:：]\s*`([^`]+)`", cov_blk)
        cpr_m = re.search(r"```[^\n]*\n(.*?)\n```", cov_blk, re.S)
        if cpr_m:
            cover = {
                "ref_image": Path(cref_m.group(1).strip()).name if cref_m else "",
                "prompt": cpr_m.group(1).strip(),
            }
    # 评论区信息卡片（#2）：「## …评论区信息卡片…」段里第一个代码块（纯文生图，无参考图）。
    comment_card = None
    cc_blk_m = re.search(r"##[^\n]*评论区信息卡片[^\n]*\n(.*?)(?=\n##\s|\Z)", md, re.S)
    if cc_blk_m:
        cc_pr_m = re.search(r"```[^\n]*\n(.*?)\n```", cc_blk_m.group(1), re.S)
        if cc_pr_m:
            comment_card = {"prompt": cc_pr_m.group(1).strip()}
    out = {"title": title, "shots": shots, "caption": caption}
    if cover:
        out["cover"] = cover
    if comment_card:
        out["comment_card"] = comment_card
    return _ok(rid, out)


@method("media.styling.parse")
def _(rid, params: dict) -> dict:
    """解析「服装/造型版定妆照」md → {title, looks:[{name, ref_name, prompt}]}。
    每个 ``` 代码块 ``` 是一套造型，内容形如 `①凌知夏-休闲：<英文换装提示词>`。
    参考图**自动匹配**：标题里出现哪个角色库文件的名字 token（如 凌知夏/小程/小鹿/全家福）
    就用那张定妆照当参考（取最长命中）。与脚本创作不同：造型创作**只出图**(image.edit)、不出视频、不合成。"""
    md = (params or {}).get("md_text") or ""
    if not isinstance(md, str) or not md.strip():
        return _err(rid, _ERR_MEDIA + 1, "缺少 md_text")
    tm = re.search(r"《([^》]+)》", md)
    if tm:
        title = tm.group(1).strip()
    else:
        hm = re.search(r"^#\s+(.+)$", md, re.M)
        title = hm.group(1).strip() if hm else "造型作品"

    # 角色库文件 → 匹配 token（去扩展名后取最后一个 '-' 之后的段；如 AI大佬-凌知夏→凌知夏、AI部门-全家福→全家福）
    chars = []  # (token, filename)
    for p in sorted(_characters_dir().glob("*")):
        if p.is_file() and not p.name.startswith("."):
            token = p.stem.rsplit("-", 1)[-1].strip()
            if token:
                chars.append((token, p.name))

    looks = []
    for m in re.finditer(r"```[^\n]*\n(.*?)\n```", md, re.S):
        block = m.group(1).strip()
        sep = min((block.find(c) for c in "：:" if c in block), default=-1)
        if sep <= 0:
            continue
        name = block[:sep].strip()
        prompt = block[sep + 1:].strip()
        if not prompt:
            continue
        ref_name = ""
        best = 0
        for token, fname in chars:  # 标题含哪个角色 token 就用那张参考，多个命中取最长
            if token in name and len(token) > best:
                ref_name, best = fname, len(token)
        looks.append({"name": name, "ref_name": ref_name, "prompt": prompt})

    if not looks:
        return _err(rid, _ERR_MEDIA + 5, "未解析出造型（每套需一个 ``` 代码块 ``，内含「标题：英文提示词」）")
    return _ok(rid, {"title": title, "looks": looks})


# ── 微信进度推送：进程内单工队列 + 限频等冷却重试 ───────────────────────────
# iLink（个人微信）按账号**限频**：发太密 → errcode=-2 → 客户端熔断（默认 30s 内被限
# 1 次就锁 30s），且失败是静默的（best-effort 只回 sent:false）。多条/带图的进度推送
# 直接并发独立 ``hermes send`` 会一发就被限、后续全在冷却里丢。所以所有进度推送进一个
# **进程内单工队列**：串行发、两条间留最小间隔、被限流就等冷却自动重试，保证不丢（代价＝延迟）。
_NOTIFY_MIN_INTERVAL = 30.0   # 相邻两条最小间隔（秒）——主防线：发得稀就不容易触发 iLink 限频
_NOTIFY_RETRY_BUDGET = 300.0  # 单条最长重试预算（秒），超了放弃不再占队列
_notify_q: "queue.Queue[tuple[str, str]]" = queue.Queue()
_notify_worker_lock = threading.Lock()
_notify_worker_started = False
_notify_last_send = 0.0


def _hermes_send(text: str, target: str) -> "tuple[bool, str]":
    """经 ``hermes send`` 子进程发一条（CLI 自加载 .env 凭据 + 复原 weixin context token，
    绕开 dashboard 进程不带凭据的问题）。返回 (是否送达, 失败原因)。"""
    repo_root = Path(__file__).resolve().parents[1]  # 保证 -m hermes_cli 可解析
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "hermes_cli.main", "send", "-t", target, "--json", text],
            cwd=str(repo_root), capture_output=True, text=True, timeout=120,
        )
        res = json.loads(proc.stdout) if proc.stdout.strip() else {}
    except Exception as e:
        return False, _friendly(e)
    if isinstance(res, dict) and res.get("success"):
        return True, ""
    reason = (res.get("error") if isinstance(res, dict) else None) or (proc.stderr or "").strip() or "未送达"
    return False, reason


def _send_paced(text: str, target: str) -> None:
    """单工队列里逐条发：先垫够最小间隔；被限频就**指数退避**重试——iLink 惩罚远超客户端
    显示的 30s 且会累加，必须退避够长、别连环猛捶（猛捶反而把惩罚拖更久）；预算内仍不成
    就放弃，不无限占队列。"""
    global _notify_last_send
    gap = _NOTIFY_MIN_INTERVAL - (time.monotonic() - _notify_last_send)
    if gap > 0:
        time.sleep(gap)
    deadline = time.monotonic() + _NOTIFY_RETRY_BUDGET
    backoff = 45.0  # 限频后首次退避；之后 ×2 递增（封顶 180s）
    while True:
        ok, reason = _hermes_send(text, target)
        _notify_last_send = time.monotonic()
        if ok:
            return
        low = reason.lower()
        rate_limited = "rate limit" in low or "cooldown" in low or "errcode=-2" in reason
        if rate_limited and time.monotonic() + backoff < deadline:
            logger.info("media.notify 被限频，退避 %.0fs 后重试", backoff)
            time.sleep(backoff)
            backoff = min(backoff * 2, 180.0)
            continue
        logger.info("media.notify 未送达（放弃，避免继续捶限频）：%s", reason)
        return


def _notify_worker() -> None:
    while True:
        text, target = _notify_q.get()
        try:
            _send_paced(text, target)
        except Exception as e:  # worker 永不退出，单条异常吞掉
            logger.info("media.notify worker 异常(忽略): %s", e)
        finally:
            _notify_q.task_done()


def _ensure_notify_worker() -> None:
    global _notify_worker_started
    with _notify_worker_lock:
        if not _notify_worker_started:
            threading.Thread(target=_notify_worker, name="weixin-notify", daemon=True).start()
            _notify_worker_started = True


@method("media.notify")
def _(rid, params: dict) -> dict:
    """把一条创作进度推到消息平台（默认微信）。**入队即返回**——真正发送由进程内单工
    队列串行做（最小间隔 + 限频等冷却自动重试），不阻塞调用方、不丢消息。
    iLink 限频是静默失败，串行 + 重试是保证逐步推送不丢的关键。"""
    p = params or {}
    text = (p.get("text") or "").strip()
    if not text:
        return _err(rid, _ERR_MEDIA + 1, "缺少 text")
    target = (p.get("target") or "weixin").strip() or "weixin"  # 'weixin' / 'weixin:chat_id'
    _ensure_notify_worker()
    _notify_q.put((text, target))
    return _ok(rid, {"queued": True, "target": target, "pending": _notify_q.qsize()})
