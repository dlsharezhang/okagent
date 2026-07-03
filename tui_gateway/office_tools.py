"""办公效率小工具（office.*）—— 工具模块里以 call_llm 为主、轻后端的那批。

本期：office.polish（邮件/周报/通用文本 AI 润色）。后续 summarize/translate 等同址扩展。
与 ppt_methods（重渲染）分文件：这里都是「构造 prompt → call_llm → 返回文本」的轻活。Ok Agent 功能，非上游。
"""
import base64
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time

from tui_gateway.server import _err, _ok, method

logger = logging.getLogger(__name__)

_ERR_OFFICE = 6700  # office.* 错误码命名空间


def _llm_text(system: str, user: str, max_tokens: int = 4000, retries: int = 2) -> str:
    """统一的「system + user → 文本」LLM 调用（用主模型），对瞬时连接/空响应自动重试。这批工具共用。

    长文 map-reduce 会连发多次调用，单次瞬时网络抖动不应让整个任务失败（参考媒体模块 #90）。
    """
    from agent.auxiliary_client import _read_main_model, _read_main_provider, call_llm

    last_err = None
    for attempt in range(retries + 1):
        try:
            resp = call_llm(
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                provider=_read_main_provider(),
                model=_read_main_model(),
                max_tokens=max_tokens,
            )
            out = (resp.choices[0].message.content or "").strip() if resp and resp.choices else ""
            if out:
                return out
            last_err = ValueError("模型返回空内容")
        except Exception as e:  # noqa: BLE001  瞬时网络/连接错误重试
            last_err = e
            logger.warning("call_llm 第 %d/%d 次失败：%s", attempt + 1, retries + 1, e)
        if attempt < retries:
            time.sleep(0.8 * (attempt + 1))  # 轻退避
    raise last_err or RuntimeError("LLM 调用失败")


# ── office.polish：邮件/周报/通用润色 ───────────────────────────────────────
# 口语草稿 → 专业、得体、通顺的正文。不编造事实、保留关键信息（数字/人名/日期/诉求）。
_KIND = {
    "email": "邮件（注意称呼与结尾问候得体、分段清晰）",
    "weekly": "周报（用要点/小标题组织，如本周进展 / 下周计划 / 风险，突出结果与数据）",
    "general": "文本",
}
_TONE = {
    "formal": "正式、专业、得体",
    "friendly": "亲切、自然、有温度",
    "concise": "简洁、干练、直给",
}
_LENGTH = {
    "keep": "与原文篇幅相当",
    "shorter": "更精简，删冗余、留要点",
    "expand": "适度展开，补充必要的过渡与衔接（不得编造事实）",
}
_LANG = {
    "zh": "中文",
    "en": "英文",
    "keep": "与原文语言一致",
}


def _polish_system(kind: str, tone: str, length: str, lang: str) -> str:
    return (
        "你是专业的中文办公写作润色助手。把用户给的草稿润色为更专业、通顺、得体的"
        f"{_KIND.get(kind, _KIND['general'])}。\n"
        "要求：\n"
        f"- 语气：{_TONE.get(tone, _TONE['formal'])}\n"
        f"- 篇幅：{_LENGTH.get(length, _LENGTH['keep'])}\n"
        f"- 输出语言：{_LANG.get(lang, _LANG['keep'])}\n"
        "- 严格保留原意与关键信息（数字、人名、日期、诉求一律不改、不漏、不编造），不添加未提供的事实。\n"
        "- 合理分段，必要时补全称呼/落款（仅限明显可推断的，不杜撰具体姓名）。\n"
        "- 直接输出润色后的正文，不要任何解释、前后缀、引号或「以下是」之类的话。"
    )


@method("office.polish")
def _(rid, params: dict) -> dict:
    """草稿 → 润色后的邮件/周报/文本。kind/tone/length/lang 控制风格。"""
    p = params or {}
    text = (p.get("text") or "").strip()
    if not text:
        return _err(rid, _ERR_OFFICE + 1, "请输入要润色的内容")
    if len(text) > 20000:
        return _err(rid, _ERR_OFFICE + 2, "文本过长（上限约 2 万字），请分段润色")

    kind = p.get("kind") if p.get("kind") in _KIND else "general"
    tone = p.get("tone") if p.get("tone") in _TONE else "formal"
    length = p.get("length") if p.get("length") in _LENGTH else "keep"
    lang = p.get("lang") if p.get("lang") in _LANG else "keep"

    try:
        out = _llm_text(_polish_system(kind, tone, length, lang), text, max_tokens=4000)
    except Exception as e:  # noqa: BLE001
        logger.exception("office.polish 失败")
        return _err(rid, _ERR_OFFICE + 3, f"润色失败：{' '.join(str(e).split())[:160]}")

    return _ok(rid, {"text": out})


# ── office.summarize：长文/合同/PDF 总结 ─────────────────────────────────────
# 文件(PDF/Word/txt) 或粘贴文本 → 解析纯文本 →（长文 map-reduce 分段压缩再合并）→ 按模式总结。
_SUM_MODE = {
    "summary": "结构化摘要：先给一句话核心结论，再分 3-6 个要点展开，每点简洁。",
    "keypoints": "提炼关键要点与行动项：用简洁条目列出最重要的信息、数据、结论、待办/决议。",
    "contract": (
        "你在做合同/协议审阅，请输出三块：① 关键条款（双方、标的、金额、期限、付款方式、"
        "违约责任、解除/续约等）；② 风险点与不利条款（指出对哪一方不利、为什么）；"
        "③ 需重点确认或谈判之处。开头必须标注「⚠️ AI 辅助分析，不构成法律意见，需人工复核」，"
        "不臆造原文未出现的条款。"
    ),
}
_SUM_SYS_TAIL = "\n全程中文、专业、条理清晰；只依据给定内容，不编造事实/数字。直接输出结果，不要寒暄或前后缀。"
_SUM_CHUNK = 6000
_SUM_MAX_CHUNKS = 8


def _extract_text(filename: str, data: bytes) -> str:
    """文件字节 → 纯文本（PDF/Word/txt/md/csv）。扫描件 PDF 无文本层会得空串。"""
    name = (filename or "").lower()
    if name.endswith(".pdf"):
        import fitz  # PyMuPDF

        doc = fitz.open(stream=data, filetype="pdf")
        try:
            return "\n".join(page.get_text() for page in doc)
        finally:
            doc.close()
    if name.endswith(".docx"):
        from io import BytesIO

        import docx  # python-docx

        d = docx.Document(BytesIO(data))
        return "\n".join(p.text for p in d.paragraphs)
    if name.endswith(".doc"):
        raise ValueError("暂不支持旧版 .doc，请另存为 .docx 或 PDF")
    if name.endswith((".txt", ".md", ".markdown", ".csv", ".log", ".json")):
        return data.decode("utf-8", errors="ignore")
    return data.decode("utf-8", errors="ignore")  # 兜底按文本解


def _summarize(text: str, mode: str) -> str:
    text = text.strip()
    sys = _SUM_MODE.get(mode, _SUM_MODE["summary"]) + _SUM_SYS_TAIL

    # 短文：单次总结
    if len(text) <= _SUM_CHUNK * 2:
        return _llm_text(sys, text, max_tokens=2000)

    # 长文 map-reduce：分段压成要点 → 合并成最终总结（避免超上下文）
    chunks = [text[i:i + _SUM_CHUNK] for i in range(0, len(text), _SUM_CHUNK)]
    truncated = len(chunks) > _SUM_MAX_CHUNKS
    chunks = chunks[:_SUM_MAX_CHUNKS]
    partials = []
    for idx, ck in enumerate(chunks):
        comp = _llm_text(
            "把以下文档片段压缩成要点，保留关键信息/数据/条款/结论；只依据原文、不编造。直接输出要点。"
            + f"（第 {idx + 1}/{len(chunks)} 段，后续会合并）",
            ck,
            max_tokens=1200,
        )
        if comp:
            partials.append(f"【第{idx + 1}段要点】\n{comp}")
    combined = "\n\n".join(partials)
    out = _llm_text(
        sys + "\n以下是该文档各段的要点汇总，请据此整合成最终结果（融会贯通，不要逐段罗列）。",
        combined,
        max_tokens=2200,
    )
    if truncated:
        out += f"\n\n（注：文档较长，本次基于前 {_SUM_MAX_CHUNKS} 段约 {_SUM_CHUNK * _SUM_MAX_CHUNKS} 字总结；如需完整覆盖请分批处理。）"
    return out


@method("office.summarize")
def _(rid, params: dict) -> dict:
    """长文/合同/PDF 总结。入参 text 或 (filename + data_b64)，mode=summary|keypoints|contract。"""
    p = params or {}
    mode = p.get("mode") if p.get("mode") in _SUM_MODE else "summary"
    text = (p.get("text") or "").strip()

    data_b64 = p.get("data_b64")
    if not text and isinstance(data_b64, str) and data_b64:
        if data_b64.startswith("data:"):
            data_b64 = data_b64.split(",", 1)[-1]
        try:
            raw = base64.b64decode(data_b64)
        except Exception:  # noqa: BLE001
            return _err(rid, _ERR_OFFICE + 11, "文件内容解码失败")
        try:
            text = _extract_text(p.get("filename") or "", raw).strip()
        except Exception as e:  # noqa: BLE001
            return _err(rid, _ERR_OFFICE + 12, f"文件解析失败：{' '.join(str(e).split())[:160]}")
        if not text:
            return _err(rid, _ERR_OFFICE + 13, "没解析到文字（可能是扫描件/图片型 PDF，可用「截图取字 OCR」工具）")

    if not text:
        return _err(rid, _ERR_OFFICE + 10, "请上传文件或粘贴要总结的内容")
    text = text[:200000]  # 上限保护

    try:
        out = _summarize(text, mode)
    except Exception as e:  # noqa: BLE001
        logger.exception("office.summarize 失败")
        return _err(rid, _ERR_OFFICE + 14, f"总结失败：{' '.join(str(e).split())[:160]}")
    if not out:
        return _err(rid, _ERR_OFFICE + 14, "模型未返回内容，请重试")
    return _ok(rid, {"summary": out, "chars": len(text)})


# ── office.ocr：截图取字（OCR）+ 翻译 ────────────────────────────────────────
# 复用底座 OCR（tui_gateway/kb/ocr.py：macOS 系统 Vision / 其他 RapidOCR，lazy-install、不可用优雅降级）
# → 文字行 → （可选）call_llm 翻译。引擎要文件路径，故先把上传图片落临时文件。
_OCR_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}


@method("office.ocr")
def _(rid, params: dict) -> dict:
    """图片 → OCR 文字（+可选翻译）。入参 data_b64[, filename, translate=zh|en]。"""
    p = params or {}
    data_b64 = p.get("data_b64")
    if not isinstance(data_b64, str) or not data_b64:
        return _err(rid, _ERR_OFFICE + 20, "请上传或粘贴图片")
    if data_b64.startswith("data:"):
        data_b64 = data_b64.split(",", 1)[-1]
    try:
        raw = base64.b64decode(data_b64)
    except Exception:  # noqa: BLE001
        return _err(rid, _ERR_OFFICE + 21, "图片解码失败")

    from tui_gateway.kb import ocr as kb_ocr

    suffix = os.path.splitext(p.get("filename") or "")[1].lower()
    if suffix not in _OCR_EXT:
        suffix = ".png"

    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(suffix=suffix)
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        lines = kb_ocr.ocr_image(tmp_path)
    except Exception as e:  # noqa: BLE001
        logger.exception("office.ocr 失败")
        return _err(rid, _ERR_OFFICE + 22, f"OCR 失败：{' '.join(str(e).split())[:160]}")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    text = "\n".join(lines).strip()
    if not text:
        if not kb_ocr.available():
            return _err(rid, _ERR_OFFICE + 23, "OCR 引擎不可用（首次使用需联网自动安装，请稍后重试）")
        return _err(rid, _ERR_OFFICE + 24, "没识别到文字，请换更清晰的图片再试")

    result = {"text": text}
    target = p.get("translate")
    if target in ("zh", "en"):
        lang = "中文" if target == "zh" else "英文"
        try:
            result["translation"] = _llm_text(
                f"把下面 OCR 提取的文字翻译成{lang}，保持原意，只输出译文、不要解释或附原文。",
                text,
                max_tokens=2000,
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("OCR 翻译失败：%s", e)
            result["translation_error"] = "翻译失败，请重试"
    return _ok(rid, result)


# ── office.transcribe：录音转文字 + 自动会议纪要 ─────────────────────────────
# 复用底座 STT（tools/transcription_tools.transcribe_audio；实例配 provider=local→faster-whisper base，
# lazy-install + 首次下模型，ffmpeg 已装）→ 转写文本 →（可选）call_llm 整理成结构化会议纪要。
# STT provider（whisper 系）直接认的扩展名；其余先用 ffmpeg 转 16k 单声道 wav。
_PROVIDER_OK = {".aac", ".flac", ".m4a", ".mp3", ".mp4", ".mpeg", ".mpga", ".ogg", ".wav", ".webm"}


def _ffmpeg():
    return shutil.which("ffmpeg") or next(
        (c for c in ("/usr/local/bin/ffmpeg", "/opt/homebrew/bin/ffmpeg") if os.path.exists(c)), None
    )
_MINUTES_SYS = (
    "你是会议纪要助手。根据下面的会议录音转写文本，整理成结构化中文会议纪要，按需包含（有内容才列）：\n"
    "① 会议主题  ② 核心要点（分条提炼讨论的关键信息/结论）  ③ 决议事项  "
    "④ 待办/行动项（谁、做什么、期限，若提及）  ⑤ 遗留/待确认问题。\n"
    "只依据转写内容、不编造；转写可能有同音字/识别错误，可据上下文合理修正但不杜撰事实。直接输出纪要，不要寒暄。"
)


@method("office.transcribe")
def _(rid, params: dict) -> dict:
    """音频/视频 → 转写文本（+可选会议纪要）。入参 data_b64[, filename, minutes=bool]。"""
    p = params or {}
    data_b64 = p.get("data_b64")
    if not isinstance(data_b64, str) or not data_b64:
        return _err(rid, _ERR_OFFICE + 30, "请上传音频或视频文件")
    if data_b64.startswith("data:"):
        data_b64 = data_b64.split(",", 1)[-1]
    try:
        raw = base64.b64decode(data_b64)
    except Exception:  # noqa: BLE001
        return _err(rid, _ERR_OFFICE + 31, "文件解码失败")
    if len(raw) > 80 * 1024 * 1024:
        return _err(rid, _ERR_OFFICE + 32, "文件过大（上限约 80MB），请压缩或截取后再试")

    suffix = os.path.splitext(p.get("filename") or "")[1].lower() or ".bin"

    tmp_path = None
    wav_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(suffix=suffix)
        with os.fdopen(fd, "wb") as f:
            f.write(raw)

        transcribe_path = tmp_path
        # provider 仅认部分扩展名；其余先 ffmpeg 转 wav（常见 mp3/m4a/wav 直读、无需 ffmpeg）。
        if suffix not in _PROVIDER_OK:
            ff = _ffmpeg()
            if not ff:
                return _err(rid, _ERR_OFFICE + 35,
                            "暂不支持该音频格式，请改用 mp3 / m4a / mp4 / wav（或在系统安装 ffmpeg）")
            wav_path = tmp_path + ".wav"
            try:
                subprocess.run([ff, "-y", "-i", tmp_path, "-ar", "16000", "-ac", "1", wav_path],
                               check=True, capture_output=True, timeout=600)
                transcribe_path = wav_path
            except Exception:  # noqa: BLE001
                logger.exception("ffmpeg 转码失败")
                return _err(rid, _ERR_OFFICE + 36, "音频转码失败，请换 mp3 / m4a / wav 格式再试")

        from tools.transcription_tools import transcribe_audio

        res = transcribe_audio(transcribe_path)
    except Exception as e:  # noqa: BLE001
        logger.exception("office.transcribe 失败")
        return _err(rid, _ERR_OFFICE + 33, f"转写失败：{' '.join(str(e).split())[:160]}")
    finally:
        for pth in (tmp_path, wav_path):
            if pth and os.path.exists(pth):
                try:
                    os.remove(pth)
                except OSError:
                    pass

    if not res or not res.get("success"):
        msg = (res or {}).get("error") or "转写失败"
        return _err(rid, _ERR_OFFICE + 33, f"转写失败：{' '.join(str(msg).split())[:200]}")
    transcript = (res.get("transcript") or "").strip()
    if not transcript:
        return _err(rid, _ERR_OFFICE + 34, "没识别到语音内容，请确认录音清晰、有人声")

    out = {"transcript": transcript, "provider": res.get("provider") or ""}
    if p.get("minutes"):
        try:
            out["minutes"] = _llm_text(_MINUTES_SYS, transcript, max_tokens=2500)
        except Exception as e:  # noqa: BLE001
            logger.warning("会议纪要生成失败：%s", e)
            out["minutes_error"] = "纪要生成失败，请重试（转写已完成）"
    return _ok(rid, out)


# ── office.image_gen / office.image_matte：配图（文生图）+ 抠图（去背景）──────
# 配图复用创作模块的 image_gen provider（零新增生成栈）；抠图用 rembg（onnxruntime 本地，u2net）。
_IMG_ASPECTS = {"1:1", "3:4", "4:3", "16:9", "9:16"}


@method("office.image_gen")
def _(rid, params: dict) -> dict:
    """文生图（配图）：prompt + aspect_ratio → 图片 base64。复用 image_gen provider。"""
    p = params or {}
    prompt = (p.get("prompt") or "").strip()
    if not prompt:
        return _err(rid, _ERR_OFFICE + 40, "请输入配图描述")
    aspect = p.get("aspect_ratio") if p.get("aspect_ratio") in _IMG_ASPECTS else "1:1"

    try:
        from agent.image_gen_registry import get_active_provider
        from hermes_cli.plugins import _ensure_plugins_discovered

        _ensure_plugins_discovered()  # 冷启动注册表可能尚空
        provider = get_active_provider()
        if provider is None:
            return _err(rid, _ERR_OFFICE + 41, "未配置图片 provider（请在配置里设 image_gen.provider）")
        result = provider.generate(prompt, aspect_ratio=aspect)
    except Exception as e:  # noqa: BLE001
        logger.exception("office.image_gen 失败")
        return _err(rid, _ERR_OFFICE + 42, f"配图失败：{' '.join(str(e).split())[:160]}")
    if not result or not result.get("success"):
        return _err(rid, _ERR_OFFICE + 42, (result or {}).get("error") or "配图失败")

    from pathlib import Path

    tmpdir = Path(tempfile.mkdtemp())
    try:
        from tui_gateway.media_methods import _materialize

        filename, ext = _materialize(result["image"], tmpdir, "gen")
        data = (tmpdir / filename).read_bytes()
    except Exception:  # noqa: BLE001
        logger.exception("配图结果物化失败")
        return _err(rid, _ERR_OFFICE + 42, "配图结果处理失败")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    mime = "image/jpeg" if str(ext).lower().lstrip(".") in ("jpg", "jpeg") else "image/png"
    return _ok(rid, {"image_b64": base64.b64encode(data).decode(), "mime": mime})


# 抠图用 u2netp（轻量 ~5MB）+ onnxruntime 直跑（不依赖 rembg/pymatting/numba，避开 llvmlite 构建坑）。
_U2NET_URL = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx"
_u2net_sess = None


def _u2net_session():
    """懒加载 u2netp onnx 会话；模型缺则下载到 HERMES_HOME/models/。"""
    global _u2net_sess
    if _u2net_sess is not None:
        return _u2net_sess
    import urllib.request

    import onnxruntime as ort

    from hermes_constants import get_hermes_home

    model_dir = get_hermes_home() / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    model_path = model_dir / "u2netp.onnx"
    if not model_path.exists():
        logger.info("下载抠图模型 u2netp.onnx …")
        urllib.request.urlretrieve(_U2NET_URL, str(model_path))
    _u2net_sess = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
    return _u2net_sess


def _remove_bg(raw: bytes) -> bytes:
    """u2netp 抠图：原图 bytes → 透明 PNG bytes（标准 u2net 预/后处理）。"""
    import io

    import numpy as np
    from PIL import Image

    img = Image.open(io.BytesIO(raw)).convert("RGB")
    sess = _u2net_session()
    iname = sess.get_inputs()[0].name

    arr = np.array(img.resize((320, 320), Image.LANCZOS)).astype(np.float64)
    arr = arr / (np.max(arr) or 1.0)
    mean, std = (0.485, 0.456, 0.406), (0.229, 0.224, 0.225)
    tmp = np.zeros((320, 320, 3))
    for c in range(3):
        tmp[:, :, c] = (arr[:, :, c] - mean[c]) / std[c]
    x = np.expand_dims(tmp.transpose(2, 0, 1), 0).astype(np.float32)

    pred = sess.run(None, {iname: x})[0][0, 0]
    mi, ma = float(pred.min()), float(pred.max())
    pred = (pred - mi) / (ma - mi + 1e-8)
    mask = Image.fromarray((pred * 255).astype("uint8"), mode="L").resize(img.size, Image.LANCZOS)

    out = img.convert("RGBA")
    out.putalpha(mask)
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


@method("office.image_matte")
def _(rid, params: dict) -> dict:
    """抠图（去背景）→ 透明 PNG base64。u2netp + onnxruntime 本地（首次下 ~5MB 模型）。"""
    p = params or {}
    data_b64 = p.get("data_b64")
    if not isinstance(data_b64, str) or not data_b64:
        return _err(rid, _ERR_OFFICE + 45, "请上传图片")
    if data_b64.startswith("data:"):
        data_b64 = data_b64.split(",", 1)[-1]
    try:
        raw = base64.b64decode(data_b64)
    except Exception:  # noqa: BLE001
        return _err(rid, _ERR_OFFICE + 46, "图片解码失败")
    try:
        out = _remove_bg(raw)
    except Exception as e:  # noqa: BLE001
        logger.exception("office.image_matte 失败")
        return _err(rid, _ERR_OFFICE + 47, f"抠图失败：{' '.join(str(e).split())[:160]}")
    return _ok(rid, {"image_b64": base64.b64encode(out).decode(), "mime": "image/png"})


# ── office.pdf_tool：PDF 小工具（合并/提取/压缩/转 Word）─────────────────────
# 合并/提取/压缩全用已装 fitz(PyMuPDF)（避开 pikepdf 的 qpdf 编译）；PDF→Word 用 pdf2docx。纯本地确定性。
_PDF_OPS = {"merge", "extract", "compress", "to_word"}


def _pdf_result(rid, path, filename, mime, extra=None):
    data = path.read_bytes()
    out = {"filename": filename, "data_b64": base64.b64encode(data).decode(), "mime": mime, "size": len(data)}
    if extra:
        out.update(extra)
    return _ok(rid, out)


@method("office.pdf_tool")
def _(rid, params: dict) -> dict:
    """PDF 工具：op=merge|extract|compress|to_word，files=[{filename,data_b64}]。返回结果文件 base64。"""
    p = params or {}
    op = p.get("op")
    if op not in _PDF_OPS:
        return _err(rid, _ERR_OFFICE + 50, "未知操作")
    files = p.get("files") or []
    if not isinstance(files, list) or not files:
        return _err(rid, _ERR_OFFICE + 51, "请上传 PDF 文件")
    if op == "merge" and len(files) < 2:
        return _err(rid, _ERR_OFFICE + 52, "合并至少需要 2 个 PDF")

    from pathlib import Path

    workdir = Path(tempfile.mkdtemp())
    try:
        paths = []
        total = 0
        for i, f in enumerate(files):
            b64 = f.get("data_b64") or ""
            if b64.startswith("data:"):
                b64 = b64.split(",", 1)[-1]
            try:
                raw = base64.b64decode(b64)
            except Exception:  # noqa: BLE001
                return _err(rid, _ERR_OFFICE + 53, "文件解码失败")
            total += len(raw)
            if total > 120 * 1024 * 1024:
                return _err(rid, _ERR_OFFICE + 54, "文件过大（合计上限约 120MB）")
            pth = workdir / f"in_{i}.pdf"
            pth.write_bytes(raw)
            paths.append(pth)

        import fitz  # PyMuPDF

        if op == "merge":
            out = fitz.open()
            for pth in paths:
                src = fitz.open(str(pth))
                out.insert_pdf(src)
                src.close()
            out_path = workdir / "merged.pdf"
            out.save(str(out_path), garbage=3, deflate=True)
            out.close()
            return _pdf_result(rid, out_path, "合并.pdf", "application/pdf")

        if op == "extract":
            src = fitz.open(str(paths[0]))
            n = src.page_count
            try:
                a = int(p.get("from_page") or 1)
                b = int(p.get("to_page") or n)
            except (TypeError, ValueError):
                src.close()
                return _err(rid, _ERR_OFFICE + 55, "页码无效")
            a, b = max(1, a), min(n, b)
            if a > b:
                src.close()
                return _err(rid, _ERR_OFFICE + 55, f"页码范围无效（文档共 {n} 页）")
            out = fitz.open()
            out.insert_pdf(src, from_page=a - 1, to_page=b - 1)
            out_path = workdir / "extract.pdf"
            out.save(str(out_path))
            out.close()
            src.close()
            return _pdf_result(rid, out_path, f"第{a}-{b}页.pdf", "application/pdf")

        if op == "compress":
            src = fitz.open(str(paths[0]))
            orig = paths[0].stat().st_size
            out_path = workdir / "compressed.pdf"
            src.save(str(out_path), garbage=4, deflate=True, clean=True)
            src.close()
            return _pdf_result(rid, out_path, "压缩.pdf", "application/pdf",
                               extra={"orig_size": orig, "new_size": out_path.stat().st_size})

        # to_word
        try:
            from pdf2docx import Converter
        except ImportError:
            return _err(rid, _ERR_OFFICE + 56, "PDF 转 Word 组件未安装，请稍后重试")
        out_path = workdir / "out.docx"
        try:
            cv = Converter(str(paths[0]))
            cv.convert(str(out_path))
            cv.close()
        except Exception as e:  # noqa: BLE001
            logger.exception("pdf2docx 转换失败")
            return _err(rid, _ERR_OFFICE + 57, f"转 Word 失败：{' '.join(str(e).split())[:160]}")
        return _pdf_result(rid, out_path, "转换.docx",
                           "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    except Exception as e:  # noqa: BLE001
        logger.exception("office.pdf_tool 失败")
        return _err(rid, _ERR_OFFICE + 58, f"处理失败：{' '.join(str(e).split())[:160]}")
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ── office.excel：AI 操作 Excel（架构A：LLM 产操作 IR → pandas 确定性执行）─────
# 清洗/筛选/公式/汇总/透视/排序。LLM 只产结构化步骤、不跑代码；程序按白名单 op 执行（安全、可控、可展示）。
_EXCEL_SYS = """你是 Excel/数据处理助手。给你一张表的列名和前几行样本、以及用户的处理需求，
你只产出一份"操作清单"(JSON)，由程序确定性执行（你不写代码）。只输出一个 JSON 对象，不要解释、不要 markdown 围栏。

schema：
{
  "steps": [
    {"op": "dropna"},
    {"op": "drop_duplicates"},
    {"op": "filter", "conditions": [{"column": "列名", "compare": ">", "value": 1000}]},
    {"op": "derive", "column": "新列名", "left": "列名或数字", "operator": "*", "right": "列名或数字"},
    {"op": "sort", "by": ["列名"], "ascending": false},
    {"op": "groupby", "by": ["分组列"], "agg": {"值列": "sum"}},
    {"op": "pivot", "index": ["行维度"], "columns": ["列维度"], "values": "值列", "aggfunc": "sum"}
  ]
}

约束：
- compare ∈ ==,!=,>,<,>=,<=,contains；operator ∈ + - * /；agg/aggfunc ∈ sum,mean,count,max,min,median。
- 只用真实存在的列名（严格照抄，含中文/空格）；只挑用户需要的步骤、按顺序；不需要的不要加。
- value 是数字写数字、是文本写字符串。只返回 JSON。"""


def _excel_parse_ir(text: str) -> list:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n", "", text)
        text = re.sub(r"\n```\s*$", "", text)
    i, j = text.find("{"), text.rfind("}")
    if i >= 0 and j > i:
        text = text[i:j + 1]
    obj = json.loads(text)
    steps = obj.get("steps") if isinstance(obj, dict) else None
    if not isinstance(steps, list):
        raise ValueError("操作清单结构无效")
    return steps


def _excel_apply(df, steps):
    """按白名单 op 在 DataFrame 上确定性执行操作清单；逐步收集警告、不因单步失败中断。"""
    import operator

    import pandas as pd

    AGG = {"sum", "mean", "count", "max", "min", "median", "std", "nunique"}
    CMP = {"==": operator.eq, "!=": operator.ne, ">": operator.gt, "<": operator.lt, ">=": operator.ge, "<=": operator.le}
    ARI = {"+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv}
    warns = []

    def _num(s):
        return pd.to_numeric(s, errors="coerce")

    for st in steps or []:
        op = (st or {}).get("op")
        try:
            if op == "dropna":
                df = df.dropna(how="all").dropna(axis=1, how="all")
            elif op == "drop_duplicates":
                df = df.drop_duplicates()
            elif op == "filter":
                for c in st.get("conditions") or []:
                    col, cmp, val = c.get("column"), c.get("compare"), c.get("value")
                    if col not in df.columns:
                        warns.append(f"筛选列不存在：{col}")
                        continue
                    s = df[col]
                    if cmp == "contains":
                        df = df[s.astype(str).str.contains(str(val), na=False)]
                    elif cmp in CMP:
                        try:
                            mask = CMP[cmp](_num(s), float(val))
                        except (TypeError, ValueError):
                            mask = CMP[cmp](s.astype(str), str(val))
                        df = df[mask.fillna(False)]
                    else:
                        warns.append(f"不支持的比较：{cmp}")
            elif op == "derive":
                col, lft, o, rgt = st.get("column"), st.get("left"), st.get("operator"), st.get("right")
                if o not in ARI or not col:
                    warns.append("公式参数无效")
                    continue
                lv = df[lft] if lft in df.columns else pd.Series([lft] * len(df))
                rv = df[rgt] if rgt in df.columns else pd.Series([rgt] * len(df))
                df = df.copy()
                df[col] = ARI[o](_num(lv), _num(rv))
            elif op == "sort":
                by = [c for c in (st.get("by") or []) if c in df.columns]
                if by:
                    df = df.sort_values(by=by, ascending=st.get("ascending", True))
            elif op == "groupby":
                by = [c for c in (st.get("by") or []) if c in df.columns]
                agg = {k: v for k, v in (st.get("agg") or {}).items() if k in df.columns and v in AGG}
                if by and agg:
                    df = df.groupby(by, as_index=False).agg(agg)
                else:
                    warns.append("汇总的分组列或聚合无效")
            elif op == "pivot":
                idx = [c for c in (st.get("index") or []) if c in df.columns] or None
                colf = [c for c in (st.get("columns") or []) if c in df.columns] or None
                vals = st.get("values") if st.get("values") in df.columns else None
                af = st.get("aggfunc") if st.get("aggfunc") in AGG else "sum"
                df = pd.pivot_table(df, index=idx, columns=colf, values=vals, aggfunc=af).reset_index()
                df.columns = [str(c) for c in df.columns]
            else:
                warns.append(f"未知操作：{op}")
        except Exception as e:  # noqa: BLE001
            warns.append(f"步骤 {op} 执行失败：{' '.join(str(e).split())[:80]}")
    return df, warns


@method("office.excel")
def _(rid, params: dict) -> dict:
    """AI 操作 Excel：上传 xlsx/csv + 自然语言需求 → LLM 产操作 IR → pandas 执行 → 结果预览 + 下载。"""
    p = params or {}
    request = (p.get("request") or "").strip()
    if not request:
        return _err(rid, _ERR_OFFICE + 60, "请描述要对表格做什么")
    data_b64 = p.get("data_b64")
    if not isinstance(data_b64, str) or not data_b64:
        return _err(rid, _ERR_OFFICE + 61, "请上传 Excel 或 CSV 文件")
    if data_b64.startswith("data:"):
        data_b64 = data_b64.split(",", 1)[-1]
    try:
        raw = base64.b64decode(data_b64)
    except Exception:  # noqa: BLE001
        return _err(rid, _ERR_OFFICE + 62, "文件解码失败")
    if len(raw) > 40 * 1024 * 1024:
        return _err(rid, _ERR_OFFICE + 62, "文件过大（上限约 40MB）")

    import io

    import pandas as pd

    name = (p.get("filename") or "").lower()
    try:
        df = pd.read_csv(io.BytesIO(raw)) if name.endswith(".csv") else pd.read_excel(io.BytesIO(raw))
    except Exception as e:  # noqa: BLE001
        return _err(rid, _ERR_OFFICE + 63, f"读取表格失败：{' '.join(str(e).split())[:160]}")
    if df is None or df.empty:
        return _err(rid, _ERR_OFFICE + 64, "表格为空或无法解析")

    cols = [str(c) for c in df.columns]
    sample = df.head(5).to_csv(index=False)
    try:
        steps = _excel_parse_ir(
            _llm_text(_EXCEL_SYS, f"列名：{cols}\n样本（前5行,CSV）：\n{sample}\n\n需求：{request}", max_tokens=1500)
        )
    except Exception as e:  # noqa: BLE001
        logger.exception("office.excel IR 生成失败")
        return _err(rid, _ERR_OFFICE + 65, f"理解需求失败：{' '.join(str(e).split())[:160]}")

    try:
        result, warns = _excel_apply(df, steps)
        prev = json.loads(result.head(50).to_json(orient="split", force_ascii=False))
        buf = io.BytesIO()
        result.to_excel(buf, index=False)
    except Exception as e:  # noqa: BLE001
        logger.exception("office.excel 执行失败")
        return _err(rid, _ERR_OFFICE + 66, f"执行失败：{' '.join(str(e).split())[:160]}")

    return _ok(rid, {
        "steps": steps,
        "columns": [str(c) for c in prev.get("columns", [])],
        "rows": prev.get("data", []),
        "total_rows": int(len(result)),
        "xlsx_b64": base64.b64encode(buf.getvalue()).decode(),
        "warnings": warns,
    })


# ── notes.*：待办 / 速记（落盘 + AI 把零散速记整理成待办）──────────────────────
# 落盘 ${HERMES_HOME}/notes/notes.json（单文件列表）；CRUD 快、ai_capture 走 LLM。锁防并发写。
_notes_lock = threading.Lock()


def _notes_path():
    from hermes_constants import get_hermes_home

    d = get_hermes_home() / "notes"
    d.mkdir(parents=True, exist_ok=True)
    return d / "notes.json"


def _load_notes():
    f = _notes_path()
    if not f.exists():
        return []
    try:
        items = json.loads(f.read_text(encoding="utf-8"))
        return items if isinstance(items, list) else []
    except Exception:  # noqa: BLE001
        return []


def _save_notes(items):
    _notes_path().write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def _new_note(text):
    return {
        "id": "note_" + str(int(time.time() * 1000)) + "_" + os.urandom(3).hex(),
        "text": text,
        "done": False,
        "created_at": time.strftime("%Y-%m-%d %H:%M"),
    }


@method("notes.list")
def _(rid, params: dict) -> dict:
    return _ok(rid, {"items": _load_notes()})


@method("notes.add")
def _(rid, params: dict) -> dict:
    text = ((params or {}).get("text") or "").strip()
    if not text:
        return _err(rid, _ERR_OFFICE + 70, "内容不能为空")
    with _notes_lock:
        items = _load_notes()
        note = _new_note(text[:2000])
        items.insert(0, note)
        _save_notes(items)
    return _ok(rid, {"item": note})


@method("notes.update")
def _(rid, params: dict) -> dict:
    p = params or {}
    nid = p.get("id")
    with _notes_lock:
        items = _load_notes()
        for it in items:
            if it.get("id") == nid:
                if "done" in p:
                    it["done"] = bool(p["done"])
                if isinstance(p.get("text"), str) and p["text"].strip():
                    it["text"] = p["text"].strip()[:2000]
                _save_notes(items)
                return _ok(rid, {"item": it})
    return _err(rid, _ERR_OFFICE + 71, "条目不存在")


@method("notes.delete")
def _(rid, params: dict) -> dict:
    nid = (params or {}).get("id")
    with _notes_lock:
        _save_notes([it for it in _load_notes() if it.get("id") != nid])
    return _ok(rid, {"deleted": nid})


_NOTES_CAPTURE_SYS = (
    "你是待办整理助手。把用户零散的速记/想法，整理成一组清晰、可执行的待办事项。\n"
    "每条一个动作、动词开头、尽量简洁（≤20字）；合并重复、拆分多事项。\n"
    '只输出一个 JSON 数组（字符串列表），不要解释、不要 markdown 围栏。例：["给张总发周报", "预订会议室"]'
)


@method("notes.ai_capture")
def _(rid, params: dict) -> dict:
    """把一段零散速记 → AI 提炼成多条待办，全部入库，返回新增项。"""
    text = ((params or {}).get("text") or "").strip()
    if not text:
        return _err(rid, _ERR_OFFICE + 72, "请输入要整理的内容")
    try:
        t = _llm_text(_NOTES_CAPTURE_SYS, text, max_tokens=1000).strip()
        if t.startswith("```"):
            t = re.sub(r"^```[a-zA-Z]*\n", "", t)
            t = re.sub(r"\n```\s*$", "", t)
        i, j = t.find("["), t.rfind("]")
        if i >= 0 and j > i:
            t = t[i:j + 1]
        arr = json.loads(t)
        todos = [str(x).strip() for x in arr if str(x).strip()][:50]
    except Exception as e:  # noqa: BLE001
        logger.exception("notes.ai_capture 解析失败")
        return _err(rid, _ERR_OFFICE + 73, f"整理失败：{' '.join(str(e).split())[:160]}")
    if not todos:
        return _err(rid, _ERR_OFFICE + 73, "没整理出待办，请换种说法")
    with _notes_lock:
        items = _load_notes()
        added = [_new_note(x[:2000]) for x in todos]
        items[:0] = added
        _save_notes(items)
    return _ok(rid, {"added": added})


# ── office.dashboard：数据可视化面板（架构A：LLM 产看板 IR → pandas 算数 → ECharts HTML）─────
# 对标豆包"数据可视化面板技能"。LLM 只产"看板结构"(KPI卡/图表/表格选哪些列、怎么聚合)、不写 JS；
# 程序用 pandas 算数 + 生成内嵌 ECharts 的自包含 HTML（离线可看）。#110。
_DASH_SYS = """你是数据看板设计助手。给你一张表的列名和前几行样本、以及用户需求，
你只产出一份"看板结构"(JSON)，由程序用 pandas 算数并渲染成 ECharts 图表（你不写代码）。只输出一个 JSON 对象。

schema：
{
  "title": "看板标题",
  "panels": [
    {"kind": "stat", "label": "总销售额", "column": "销售额", "agg": "sum"},
    {"kind": "bar", "title": "各区域销售额", "x": "区域", "y": "销售额", "agg": "sum"},
    {"kind": "line", "title": "月度趋势", "x": "月份", "y": "销售额", "agg": "sum"},
    {"kind": "pie", "title": "区域占比", "label": "区域", "value": "销售额", "agg": "sum"},
    {"kind": "table", "title": "明细", "columns": ["列1", "列2"]}
  ]
}
约束：
- agg ∈ sum/mean/count/max/min/median。只用真实存在的列名（严格照抄，含中文）。
- 通常 3-4 个 stat(KPI) + 2-4 个图表 + 可选 1 个 table；选最能说明数据的维度。stat 的 column 必须是数值列。
- bar/line 的 x 是分类/时间列、y 是数值列；pie 的 label 是分类列、value 是数值列。只返回 JSON。"""

_ECHARTS_URL = "https://cdn.jsdelivr.net/npm/echarts@5/dist/echarts.min.js"
_echarts_cache = None


def _echarts_js():
    """懒加载 echarts.min.js（缺则下载到 HERMES_HOME/assets/，内嵌进 HTML 自包含）。"""
    global _echarts_cache
    if _echarts_cache is not None:
        return _echarts_cache
    from hermes_constants import get_hermes_home

    p = get_hermes_home() / "assets" / "echarts.min.js"
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        import urllib.request

        urllib.request.urlretrieve(_ECHARTS_URL, str(p))
    _echarts_cache = p.read_text(encoding="utf-8", errors="ignore")
    return _echarts_cache


_DASH_AGG = {"sum", "mean", "count", "max", "min", "median"}
_DASH_COLORS = ["#60a5fa", "#34d399", "#fbbf24", "#f87171", "#a78bfa", "#22d3ee", "#fb923c"]


def _opt_base(trigger="axis"):
    return {"backgroundColor": "transparent", "color": _DASH_COLORS,
            "textStyle": {"color": "#cbd5e1"}, "tooltip": {"trigger": trigger}}


def _dash_groupby(df, by, val, agg):
    import pandas as pd

    a = agg if agg in _DASH_AGG else "sum"
    sub = df[[by, val]].copy()
    if a != "count":
        sub[val] = pd.to_numeric(sub[val], errors="coerce")
    g = sub.groupby(by)[val].agg(a)
    g = g.head(20)
    cats = [str(k) for k in g.index.tolist()]
    vals = [round(float(v), 2) if pd.notna(v) else 0.0 for v in g.values.tolist()]
    return cats, vals


def _dashboard_compute(df, panels):
    import pandas as pd

    out, warns = [], []
    for pn in panels or []:
        try:
            k = (pn or {}).get("kind")
            if k == "stat":
                col = pn.get("column")
                if col not in df.columns:
                    warns.append(f"指标列不存在：{col}")
                    continue
                agg = pn.get("agg") if pn.get("agg") in _DASH_AGG else "sum"
                if agg == "count":
                    v = int(df[col].count())
                else:
                    v = pd.to_numeric(df[col], errors="coerce").agg(agg)
                    v = 0 if pd.isna(v) else v
                txt = f"{v:,.0f}" if abs(v - round(v)) < 1e-9 else f"{v:,.2f}"
                out.append({"kind": "stat", "label": pn.get("label") or col, "value": txt})
            elif k in ("bar", "line"):
                x, y = pn.get("x"), pn.get("y")
                if x not in df.columns or y not in df.columns:
                    warns.append(f"图表列不存在：{x}/{y}")
                    continue
                cats, vals = _dash_groupby(df, x, y, pn.get("agg"))
                opt = _opt_base("axis")
                opt["xAxis"] = {"type": "category", "data": cats, "axisLabel": {"color": "#94a3b8"}}
                opt["yAxis"] = {"type": "value", "axisLabel": {"color": "#94a3b8"},
                                "splitLine": {"lineStyle": {"color": "#1e293b"}}}
                opt["grid"] = {"left": "10%", "right": "5%", "bottom": "14%", "top": "8%"}
                if k == "bar":
                    opt["series"] = [{"type": "bar", "data": vals, "itemStyle": {"borderRadius": [4, 4, 0, 0]}}]
                else:
                    opt["series"] = [{"type": "line", "data": vals, "smooth": True, "areaStyle": {"opacity": 0.12}}]
                out.append({"kind": "chart", "title": pn.get("title") or "", "option": opt})
            elif k == "pie":
                lab, val = pn.get("label"), pn.get("value")
                if lab not in df.columns or val not in df.columns:
                    warns.append(f"饼图列不存在：{lab}/{val}")
                    continue
                cats, vals = _dash_groupby(df, lab, val, pn.get("agg"))
                opt = _opt_base("item")
                opt["series"] = [{"type": "pie", "radius": ["38%", "66%"],
                                  "data": [{"name": n, "value": v} for n, v in zip(cats, vals)],
                                  "label": {"color": "#cbd5e1"}}]
                out.append({"kind": "chart", "title": pn.get("title") or "", "option": opt})
            elif k == "table":
                cols = [c for c in (pn.get("columns") or list(df.columns)) if c in df.columns] or list(df.columns)
                cols = cols[:8]
                rows = df[cols].head(20).astype(object).where(pd.notna(df[cols].head(20)), "").values.tolist()
                out.append({"kind": "table", "title": pn.get("title") or "明细",
                            "columns": [str(c) for c in cols], "rows": [[str(c) for c in r] for r in rows]})
        except Exception as e:  # noqa: BLE001
            warns.append(f"面板渲染失败：{' '.join(str(e).split())[:60]}")
    return out, warns


def _dashboard_html(title, panels, echarts_js):
    import html as H
    import json as J

    cards, charts, inits, table = [], [], [], ""
    ci = 0
    for pn in panels:
        if pn["kind"] == "stat":
            cards.append(f'<div class="kpi"><div class="kv">{H.escape(str(pn["value"]))}</div>'
                         f'<div class="kl">{H.escape(str(pn["label"]))}</div></div>')
        elif pn["kind"] == "chart":
            ci += 1
            cid = f"c{ci}"
            charts.append(f'<div class="card"><div class="ct">{H.escape(pn["title"])}</div>'
                          f'<div id="{cid}" class="chart"></div></div>')
            inits.append(f'mk("{cid}",{J.dumps(pn["option"], ensure_ascii=False)});')
        elif pn["kind"] == "table":
            th = "".join(f"<th>{H.escape(c)}</th>" for c in pn["columns"])
            tr = "".join("<tr>" + "".join(f"<td>{H.escape(c)}</td>" for c in row) + "</tr>" for row in pn["rows"])
            table = (f'<div class="card wide"><div class="ct">{H.escape(pn["title"])}</div>'
                     f'<table><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table></div>')
    style = ("*{box-sizing:border-box}body{margin:0;background:#0b1220;color:#e2e8f0;"
             "font-family:'PingFang SC','Microsoft YaHei',sans-serif;padding:24px}"
             "h1{font-size:22px;margin:0 0 18px}.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:14px;margin-bottom:18px}"
             ".kpi{background:#13203a;border:1px solid #1e293b;border-radius:12px;padding:16px}"
             ".kv{font-size:28px;font-weight:700;color:#60a5fa}.kl{font-size:13px;color:#94a3b8;margin-top:4px}"
             ".charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:14px}"
             ".card{background:#13203a;border:1px solid #1e293b;border-radius:12px;padding:14px}.card.wide{margin-top:14px}"
             ".ct{font-size:14px;color:#cbd5e1;margin-bottom:8px}.chart{height:300px}"
             "table{width:100%;border-collapse:collapse;font-size:13px}th,td{border:1px solid #1e293b;padding:6px 8px;text-align:left}"
             "th{color:#94a3b8}")
    return (
        f'<!doctype html><html lang="zh"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{H.escape(title)}</title>'
        f"<style>{style}</style><script>{echarts_js}</script></head><body>"
        f"<h1>{H.escape(title)}</h1>"
        f'<div class="kpis">{"".join(cards)}</div>'
        f'<div class="charts">{"".join(charts)}</div>{table}'
        f"<script>function mk(id,o){{var c=echarts.init(document.getElementById(id));c.setOption(o);"
        f"window.addEventListener('resize',function(){{c.resize()}})}}{''.join(inits)}</script></body></html>"
    )


@method("office.dashboard")
def _(rid, params: dict) -> dict:
    """上传表 + 需求 → LLM 产看板 IR → pandas 算数 → 内嵌 ECharts 的自包含 HTML 看板。"""
    p = params or {}
    request = (p.get("request") or "做一个数据看板").strip()
    data_b64 = p.get("data_b64")
    if not isinstance(data_b64, str) or not data_b64:
        return _err(rid, _ERR_OFFICE + 80, "请上传 Excel 或 CSV 文件")
    if data_b64.startswith("data:"):
        data_b64 = data_b64.split(",", 1)[-1]
    try:
        raw = base64.b64decode(data_b64)
    except Exception:  # noqa: BLE001
        return _err(rid, _ERR_OFFICE + 81, "文件解码失败")

    import io

    import pandas as pd

    name = (p.get("filename") or "").lower()
    try:
        df = pd.read_csv(io.BytesIO(raw)) if name.endswith(".csv") else pd.read_excel(io.BytesIO(raw))
    except Exception as e:  # noqa: BLE001
        return _err(rid, _ERR_OFFICE + 82, f"读取表格失败：{' '.join(str(e).split())[:160]}")
    if df is None or df.empty:
        return _err(rid, _ERR_OFFICE + 83, "表格为空或无法解析")

    cols = [str(c) for c in df.columns]
    sample = df.head(5).to_csv(index=False)
    try:
        ir = _llm_text(_DASH_SYS, f"列名：{cols}\n样本（前5行,CSV）：\n{sample}\n\n需求：{request}", max_tokens=1500).strip()
        if ir.startswith("```"):
            ir = re.sub(r"^```[a-zA-Z]*\n", "", ir)
            ir = re.sub(r"\n```\s*$", "", ir)
        i, j = ir.find("{"), ir.rfind("}")
        if i >= 0 and j > i:
            ir = ir[i:j + 1]
        spec = json.loads(ir)
    except Exception as e:  # noqa: BLE001
        logger.exception("office.dashboard IR 生成失败")
        return _err(rid, _ERR_OFFICE + 84, f"理解需求失败：{' '.join(str(e).split())[:160]}")

    try:
        computed, warns = _dashboard_compute(df, spec.get("panels"))
        if not computed:
            return _err(rid, _ERR_OFFICE + 85, "没生成出有效图表，请换种说法或检查数据列")
        title = spec.get("title") or "数据看板"
        html = _dashboard_html(title, computed, _echarts_js())
    except Exception as e:  # noqa: BLE001
        logger.exception("office.dashboard 渲染失败")
        return _err(rid, _ERR_OFFICE + 86, f"生成看板失败：{' '.join(str(e).split())[:160]}")

    # 落盘自包含 HTML（可用浏览器打开）。
    try:
        from hermes_constants import get_hermes_home

        ddir = get_hermes_home() / "dashboards"
        ddir.mkdir(parents=True, exist_ok=True)
        fname = f"dash_{int(time.time() * 1000)}.html"
        (ddir / fname).write_text(html, encoding="utf-8")
        path = str(ddir / fname)
    except Exception:  # noqa: BLE001
        path = ""

    return _ok(rid, {"title": title, "html": html, "path": path,
                     "panel_count": len(computed), "warnings": warns})
