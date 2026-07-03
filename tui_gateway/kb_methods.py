"""Knowledge-base JSON-RPC methods (kb.*) for the TUI/desktop gateway.

Registered by importing this module from ``tui_gateway.server`` (bottom of
file).  All heavy operations (indexing, search, delete) are listed in
``server._LONG_HANDLERS`` so they run on the RPC pool instead of blocking
the dispatch loop.

Ok Agent feature — not upstream.  Engine lives in the ``tui_gateway.kb`` package.
"""
import logging
import time

from tui_gateway.server import _err, _ok, method
from tui_gateway.kb import get_manager, validate_kb_name

logger = logging.getLogger(__name__)

_ERR_KB = 6100  # error code namespace for kb.* methods


def _log_mutation(op: str, kb_name: str, detail: str, started: float, ok: bool) -> None:
    """变更操作必留一行日志——排查"操作没生效"时的直接证据，
    不依赖引擎重建侧的间接日志。"""
    level = logging.INFO if ok else logging.WARNING
    logger.log(
        level,
        "kb.%s kb=%r %s -> %s (%.2fs)",
        op, kb_name, detail, "ok" if ok else "failed", time.time() - started,
    )


def _kb_error(rid, exc: Exception) -> dict:
    if isinstance(exc, ImportError):
        return _err(
            rid,
            _ERR_KB + 1,
            f"知识库依赖未安装：{exc}（需要 chromadb / rank_bm25 / pymupdf / python-docx）",
        )
    logger.exception("kb method failed")
    return _err(rid, _ERR_KB, f"知识库操作失败: {exc}")


@method("kb.list")
def _(rid, params: dict) -> dict:
    try:
        return _ok(rid, {"kbs": get_manager().list_kbs()})
    except Exception as exc:
        return _kb_error(rid, exc)


@method("kb.create")
def _(rid, params: dict) -> dict:
    name = str(params.get("name", "")).strip()
    if err := validate_kb_name(name):
        return _err(rid, _ERR_KB + 2, err)
    description = str(params.get("description", "") or "")
    started = time.time()
    try:
        kb = get_manager().create_kb(name, description=description)
        _log_mutation("create", name, "", started, True)
        return _ok(rid, {"name": kb.name, "config": kb.config()})
    except Exception as exc:
        _log_mutation("create", name, f"exc={exc}", started, False)
        return _kb_error(rid, exc)


@method("kb.update")
def _(rid, params: dict) -> dict:
    name = str(params.get("name", "")).strip()
    if err := validate_kb_name(name):
        return _err(rid, _ERR_KB + 2, err)
    description = str(params.get("description", "") or "")
    try:
        kb = get_manager().get_kb(name)
        if not kb.config_path.exists():
            return _err(rid, _ERR_KB + 3, f"知识库不存在: {name}")
        kb.save_config(description=description)
        return _ok(rid, {"name": kb.name, "config": kb.config()})
    except Exception as exc:
        return _kb_error(rid, exc)


@method("kb.delete")
def _(rid, params: dict) -> dict:
    name = str(params.get("name", "")).strip()
    if err := validate_kb_name(name):
        return _err(rid, _ERR_KB + 2, err)
    started = time.time()
    try:
        result = get_manager().delete_kb(name)
        _log_mutation("delete", name, "", started, True)
        return _ok(rid, result)
    except Exception as exc:
        _log_mutation("delete", name, f"exc={exc}", started, False)
        return _kb_error(rid, exc)


@method("kb.docs")
def _(rid, params: dict) -> dict:
    name = str(params.get("name", "")).strip()
    if err := validate_kb_name(name):
        return _err(rid, _ERR_KB + 2, err)
    try:
        kb = get_manager().get_kb(name)
        notes = kb.get_doc_notes()
        doc_meta = kb.get_doc_meta()
        docs = kb.list_documents()
        for d in docs:
            # 效力说明 / 来源元数据按 md 文件名标注；同名源文件（pdf）共享。
            stem = d["name"].rsplit(".", 1)[0]
            d["note"] = notes.get(f"{stem}.md") or notes.get(d["name"]) or ""
            meta = doc_meta.get(f"{stem}.md") or doc_meta.get(d["name"]) or {}
            d["source_type"] = meta.get("source_type", "")
            d["source_url"] = meta.get("source_url", "")
        return _ok(rid, {"name": name, "documents": docs})
    except Exception as exc:
        return _kb_error(rid, exc)


@method("kb.doc_content")
def _(rid, params: dict) -> dict:
    """返回某文档解析出的 Markdown 文本（W9 解析结果预览）。"""
    name = str(params.get("name", "")).strip()
    if err := validate_kb_name(name):
        return _err(rid, _ERR_KB + 2, err)
    filename = str(params.get("filename", "")).strip()
    if not filename:
        return _err(rid, _ERR_KB + 4, "缺少文档名")
    try:
        content = get_manager().get_kb(name).store.read_md(filename)
        if content is None:
            return _err(rid, _ERR_KB + 2, f"未找到「{filename}」的解析结果")
        return _ok(rid, {"name": name, "filename": filename, "content": content})
    except Exception as exc:
        return _kb_error(rid, exc)


@method("kb.add_document")
def _(rid, params: dict) -> dict:
    name = str(params.get("name", "")).strip()
    if err := validate_kb_name(name):
        return _err(rid, _ERR_KB + 2, err)
    path = str(params.get("path", "")).strip()
    if not path:
        return _err(rid, _ERR_KB + 4, "缺少文档路径")
    overwrite = bool(params.get("overwrite", False))
    started = time.time()
    try:
        result = get_manager().get_kb(name).add_document(path, overwrite=overwrite)
        ok = result.get("status") == "ok"
        _log_mutation(
            "add_document", name,
            f"path={path!r}" + ("" if ok else f" reason={result.get('reason')!r}"),
            started, ok,
        )
        # 业务失败（不支持格式/扫描件/加密…）也走 _ok，把 status+reason+message
        # 交给前端逐文件归类汇总——批量导入不因单个文件失败而整批 throw 中断。
        # 仅真正的 RPC/引擎异常走 _err。
        return _ok(rid, result)
    except Exception as exc:
        _log_mutation("add_document", name, f"path={path!r} exc={exc}", started, False)
        return _kb_error(rid, exc)


@method("kb.add_text")
def _(rid, params: dict) -> dict:
    """文字笔记入库（#32）：把一段文字（可选标题）直接落成库内文档，来源标 note。"""
    name = str(params.get("name", "")).strip()
    if err := validate_kb_name(name):
        return _err(rid, _ERR_KB + 2, err)
    text = str(params.get("text", ""))
    if not text.strip():
        return _err(rid, _ERR_KB + 4, "缺少笔记内容")
    title = str(params.get("title", "")).strip()
    overwrite = bool(params.get("overwrite", False))
    started = time.time()
    try:
        result = get_manager().get_kb(name).add_text(title, text, overwrite=overwrite)
        ok = result.get("status") == "ok"
        _log_mutation("add_text", name,
                      f"title={title!r}" + ("" if ok else f" reason={result.get('reason')!r}"),
                      started, ok)
        return _ok(rid, result)
    except Exception as exc:
        _log_mutation("add_text", name, f"title={title!r} exc={exc}", started, False)
        return _kb_error(rid, exc)


@method("kb.add_url")
def _(rid, params: dict) -> dict:
    """网页摄入（#32）：抓正文 → 翻译入库 + 摘要/核心价值 + 保留 URL。耗时（含 LLM 翻译），
    业务失败（抓取/翻译失败）走 _ok 带 status，交前端展示。"""
    name = str(params.get("name", "")).strip()
    if err := validate_kb_name(name):
        return _err(rid, _ERR_KB + 2, err)
    url = str(params.get("url", "")).strip()
    if not (url.startswith("http://") or url.startswith("https://")):
        return _err(rid, _ERR_KB + 4, "请提供合法的网址（http/https）")
    overwrite = bool(params.get("overwrite", False))
    started = time.time()
    try:
        result = get_manager().get_kb(name).add_url(url, overwrite=overwrite)
        ok = result.get("status") == "ok"
        _log_mutation("add_url", name,
                      f"url={url!r}" + ("" if ok else f" reason={result.get('reason')!r}"),
                      started, ok)
        return _ok(rid, result)
    except Exception as exc:
        _log_mutation("add_url", name, f"url={url!r} exc={exc}", started, False)
        return _kb_error(rid, exc)


@method("kb.remove_document")
def _(rid, params: dict) -> dict:
    name = str(params.get("name", "")).strip()
    if err := validate_kb_name(name):
        return _err(rid, _ERR_KB + 2, err)
    filename = str(params.get("filename", "")).strip()
    if not filename:
        return _err(rid, _ERR_KB + 4, "缺少文件名")
    started = time.time()
    try:
        result = get_manager().get_kb(name).delete_document(filename)
        ok = result.get("status") == "ok"
        _log_mutation("remove_document", name, f"file={filename!r}" + ("" if ok else f" msg={result.get('message')!r}"), started, ok)
        if not ok:
            return _err(rid, _ERR_KB + 5, result.get("message", "删除失败"))
        return _ok(rid, result)
    except Exception as exc:
        _log_mutation("remove_document", name, f"file={filename!r} exc={exc}", started, False)
        return _kb_error(rid, exc)


@method("kb.reindex")
def _(rid, params: dict) -> dict:
    """从 docs/ 全量重建索引（解析逻辑升级后无需删档重传）。"""
    name = str(params.get("name", "")).strip()
    if err := validate_kb_name(name):
        return _err(rid, _ERR_KB + 2, err)
    started = time.time()
    try:
        result = get_manager().get_kb(name).reindex()
        _log_mutation("reindex", name, f"chunks={result.get('indexed_chunks')}", started, True)
        return _ok(rid, result)
    except Exception as exc:
        _log_mutation("reindex", name, f"exc={exc}", started, False)
        return _kb_error(rid, exc)


@method("kb.reparse")
def _(rid, params: dict) -> dict:
    """用当前解析器重新解析保留的原始文件（覆盖 md）再重建索引——让已建库
    享受解析器升级（PDF 段落重排 / contextual 分块）而无需重新上传。"""
    name = str(params.get("name", "")).strip()
    if err := validate_kb_name(name):
        return _err(rid, _ERR_KB + 2, err)
    started = time.time()
    try:
        result = get_manager().get_kb(name).reparse()
        _log_mutation(
            "reparse", name,
            f"reparsed={result.get('reparsed')} failed={result.get('failed')} chunks={result.get('indexed_chunks')}",
            started, True,
        )
        return _ok(rid, result)
    except Exception as exc:
        _log_mutation("reparse", name, f"exc={exc}", started, False)
        return _kb_error(rid, exc)


@method("kb.progress")
def _(rid, params: dict) -> dict:
    """长操作（reparse / 摘要 backfill）实时进度（#36）——前端轮询显示具体进展，
    替代纯 spinner。无进行中操作返回 progress=null。读 _KB_PROGRESS，快、不上锁。"""
    name = str(params.get("name", "")).strip()
    if err := validate_kb_name(name):
        return _err(rid, _ERR_KB + 2, err)
    from tui_gateway.kb.engine import get_kb_progress
    return _ok(rid, {"name": name, "progress": get_kb_progress(name)})


@method("prompt.optimize")
def _(rid, params: dict) -> dict:
    """聊天框"优化提问"（#37）：把用户输入的问题用 LLM 优化得更清晰易答，返回优化后文本，
    由用户在前端预览后自行选择是否采用。失败/无 provider 返回原文。"""
    text = str(params.get("text", "")).strip()
    if not text:
        return _err(rid, _ERR_KB + 4, "缺少待优化的内容")
    try:
        from tui_gateway.kb.ingest import optimize_prompt
        return _ok(rid, {"optimized": optimize_prompt(text)})
    except Exception as exc:
        return _kb_error(rid, exc)


@method("kb.set_doc_note")
def _(rid, params: dict) -> dict:
    """设置/清除文档效力说明（知识治理：标注被取代/已废止的文档条款）。"""
    name = str(params.get("name", "")).strip()
    if err := validate_kb_name(name):
        return _err(rid, _ERR_KB + 2, err)
    filename = str(params.get("filename", "")).strip()
    if not filename:
        return _err(rid, _ERR_KB + 4, "缺少文件名")
    note = str(params.get("note", "") or "")
    # 效力说明统一按 md 文件名存储——注入用的是 md，pdf/md 共享同一说明。
    stem = filename.rsplit(".", 1)[0]
    md_key = f"{stem}.md"
    started = time.time()
    try:
        get_manager().get_kb(name).set_doc_note(md_key, note)
        _log_mutation("set_doc_note", name, f"file={filename!r}", started, True)
        return _ok(rid, {"name": name, "filename": filename, "note": note.strip()})
    except Exception as exc:
        _log_mutation("set_doc_note", name, f"file={filename!r} exc={exc}", started, False)
        return _kb_error(rid, exc)


@method("kb.search")
def _(rid, params: dict) -> dict:
    name = str(params.get("name", "")).strip()
    if err := validate_kb_name(name):
        return _err(rid, _ERR_KB + 2, err)
    query = str(params.get("query", "")).strip()
    if not query:
        return _err(rid, _ERR_KB + 4, "缺少查询内容")
    try:
        top_k = max(1, min(int(params.get("top_k", 5)), 20))
    except (TypeError, ValueError):
        top_k = 5
    try:
        results = get_manager().get_kb(name).search(query, top_k=top_k)
        return _ok(rid, {"name": name, "query": query, "results": results})
    except Exception as exc:
        return _kb_error(rid, exc)


@method("kb.explain_search")
def _(rid, params: dict) -> dict:
    """检索链路可视化（#21）：返回 results（含 full_text/lexical_terms/selected）
    + trace（各阶段条数/耗时）+ context（拼装上下文预览）+ route（真实问答路由）。"""
    name = str(params.get("name", "")).strip()
    if err := validate_kb_name(name):
        return _err(rid, _ERR_KB + 2, err)
    query = str(params.get("query", "")).strip()
    if not query:
        return _err(rid, _ERR_KB + 4, "缺少查询内容")
    try:
        top_k = max(1, min(int(params.get("top_k", 8)), 20))
    except (TypeError, ValueError):
        top_k = 8
    try:
        payload = get_manager().get_kb(name).explain_search(query, top_k=top_k)
        return _ok(rid, {"name": name, **payload})
    except Exception as exc:
        return _kb_error(rid, exc)


@method("kb.citations")
def _(rid, params: dict) -> dict:
    """引用卡片（#27）：返回本次问答**真实注入**的命中块（编号与答案里的 [n] 一致）。
    诚实语义=模型可见的依据块，非系统验证的事实。小库 fulltext 路由返回空清单。"""
    name = str(params.get("name", "")).strip()
    if err := validate_kb_name(name):
        return _err(rid, _ERR_KB + 2, err)
    query = str(params.get("query", "")).strip()
    if not query:
        return _err(rid, _ERR_KB + 4, "缺少查询内容")
    try:
        top_k = max(1, min(int(params.get("top_k", 5)), 20))
    except (TypeError, ValueError):
        top_k = 5
    try:
        from tui_gateway.kb.engine import collect_citations
        result = collect_citations(name, query, top_k)
        logger.info("kb.citations kb=%r query=%r -> route=%s n=%d",
                    name, query[:50], result.get("route"), len(result.get("citations") or []))
        return _ok(rid, {"name": name, **result})
    except Exception as exc:
        return _kb_error(rid, exc)
