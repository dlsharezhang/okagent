"""KB 编排核心 — KnowledgeBase / KBManager / build_kb_context。

职责边界：
  - store.DocumentStore  文档进出（唯一事实源）
  - lexical / vector     两路索引部件（可替换，配置进 index_config）
  - pipeline             召回→融合→精排
  - 本模块               生命周期编排：何时建索引、何时重建、降级路由

磁盘布局（schema.py 定义契约）：
  $HERMES_HOME/knowledge-bases/<kb_name>/
    kb.yaml / docs_meta.json / chroma 索引 / docs/
"""
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from hermes_constants import get_hermes_home

from tui_gateway.kb import schema
from tui_gateway.kb.lexical import LexicalIndex
from tui_gateway.kb.pipeline import LexicalReranker, explain_pipeline, search_pipeline
from tui_gateway.kb.store import DocumentStore
from tui_gateway.kb.vector import EMBEDDING_NAME, VectorIndex

logger = logging.getLogger(__name__)

#: 库内全部 MD 合计不超过该字节数时，问答直接全文注入、跳过检索。
#: 小库全文注入没有切块信息损失（表格/数值类问题尤其受益）。
#: 口径是字节：UTF-8 中文约 3 字节/字，120000 字节 ≈ 4 万汉字 ≈ 2-3 万 token。
#: 设计依据：弱模型不会主动 read_file 补全片段，准确性优先于单次调用成本。
FULLTEXT_BUDGET_BYTES = 120_000

#: 检索路由下注入"命中 chunk（≈条/整表）"的预算（字节）。数据（§11.2）证明全文
#: 展开非 load-bearing：命中块已带答案（passage_hit@5≈92%），故注入命中块本身而非
#: 整篇文档——大幅降 token / lost-in-the-middle、容纳更多文档；完整文档留 read_file
#: 路径兜底。表格在分块时保持原子（一表一块），命中即整表注入，不切碎。
RETRIEVAL_CONTEXT_BUDGET_BYTES = 40_000

# 块大小上限（字符）。800 偏小，制度类一"条"常被拆开、块边界与语义不对齐；
# 配合 store 的 PDF 段落重排（每"条/章"成完整段落），1200 让一块尽量装下
# 完整的一条或数条短条。改这个值会变 index_config → 自动失效重建。
CHUNK_MAX_CHARS = 1200

#: 自动查询改写（#32）：检索前用 LLM 把问题改写成多个标准化查询、合并召回。**默认关**——
#: 用户要的是聊天框"优化提问"按钮（#37）那种按需、可见、可控的优化，而非每次提问都自动加
#: 一次 LLM 延迟。OKAGENT_KB_QUERY_REWRITE=1 可开启自动改写（透明提升非标准问法召回）。
QUERY_REWRITE_ENABLED = os.environ.get("OKAGENT_KB_QUERY_REWRITE", "0").strip() == "1"
_REWRITE_CACHE: Dict[str, List[str]] = {}
_REWRITE_CACHE_MAX = 128


def _query_rewrites(query: str) -> List[str]:
    """查询改写（带缓存）——同一问题的 build_kb_context/collect_citations/explain_search
    复用同一组改写，不重复调 LLM。关闭/失败/无 provider 返回 []（退回仅用原查询）。"""
    if not QUERY_REWRITE_ENABLED:
        return []
    q = (query or "").strip()
    if not q:
        return []
    if q in _REWRITE_CACHE:
        return _REWRITE_CACHE[q]
    try:
        from tui_gateway.kb import ingest
        rewrites = ingest.rewrite_query(q)
    except Exception as exc:
        logger.warning("query rewrite 失败: %s", exc)
        rewrites = []
    if len(_REWRITE_CACHE) >= _REWRITE_CACHE_MAX:
        _REWRITE_CACHE.clear()
    _REWRITE_CACHE[q] = rewrites
    return rewrites


def _now_iso() -> str:
    import datetime

    return datetime.datetime.now().isoformat(timespec="seconds")


#: 长操作进度（#36）：{kb_name: {op, stage, current, total, detail, ts} | None}。reparse 的
#: 同步阶段（解析/分块/嵌入）与后台摘要 backfill 都写这里，前端轮询 kb.progress 显示全程。
#: dict 单键读写在 CPython 下原子，跨线程（后台摘要线程 + 主线程）无需额外锁。
_KB_PROGRESS: Dict[str, Optional[Dict[str, Any]]] = {}


def get_kb_progress(name: str) -> Optional[Dict[str, Any]]:
    """读某库当前长操作进度；无进行中操作返回 None。供 kb.progress 轮询。"""
    return _KB_PROGRESS.get(name)


def kb_index_root() -> Path:
    """Root directory holding all knowledge bases (profile-aware)."""
    return get_hermes_home() / "knowledge-bases"


def _split_long_paragraph(para: str, max_chars: int) -> List[str]:
    """超过上限的单段按句子边界（。！？；及换行）切，避免硬切到半句。
    极端情况（单句本身超长）才退化为按字数硬切。"""
    sentences = re.split(r"(?<=[。！？；\n])", para)
    pieces: List[str] = []
    current = ""
    for sent in sentences:
        if not sent:
            continue
        if len(current) + len(sent) <= max_chars:
            current += sent
        else:
            if current:
                pieces.append(current.strip())
                current = ""
            if len(sent) > max_chars:  # 单句超长：最后手段硬切
                for i in range(0, len(sent), max_chars):
                    pieces.append(sent[i:i + max_chars].strip())
            else:
                current = sent
    if current.strip():
        pieces.append(current.strip())
    return [p for p in pieces if p]


def chunk_text(text: str, max_chars: int = CHUNK_MAX_CHARS) -> List[str]:
    """按段落（store 重排后每"条/章"为一段）打包成 chunk：
    - 整段能装进上限就累加，断点落在段落（语义）边界，不切碎一条；
    - 单段超过上限则按句子边界细切，不再硬切到半句。
    """
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: List[str] = []
    current = ""
    for para in paragraphs:
        if len(para) > max_chars:
            if current.strip():
                chunks.append(current.strip())
                current = ""
            chunks.extend(_split_long_paragraph(para, max_chars))
            continue
        if current and len(current) + len(para) + 2 > max_chars:
            chunks.append(current.strip())
            current = para
        else:
            current += "\n\n" + para if current else para
    if current.strip():
        chunks.append(current.strip())
    return chunks if chunks else [text[:max_chars]]


# 结构标题识别：章 / 条（store 重排后各自独占一段）。
_CHAPTER_RE = re.compile(r"^第[一二三四五六七八九十百千零〇\d]+[章编]")
_ARTICLE_RE = re.compile(r"^(第[一二三四五六七八九十百千零〇\d]+条)")


def _heading_line(para: str) -> str:
    return para.split("\n", 1)[0].strip()[:48]


def _is_table_para(para: str) -> bool:
    """段落是否是 Markdown 表格（store 把 PDF/xlsx 表格转成的网格）。"""
    if "|---" in para or "| ---" in para:
        return True
    lines = [ln for ln in para.splitlines() if ln.strip()]
    return sum(1 for ln in lines if ln.strip().startswith("|")) >= 2


def chunk_document(content: str, title: str = "", max_chars: int = CHUNK_MAX_CHARS) -> List[Dict[str, str]]:
    """章节感知分块 + contextual 标题路径。每块返回：
      text         原始块文本（干净，用于向量与展示）
      indexed_text 加了"《文档》章节路径"前缀的文本（仅供词法 BM25 索引，
                   让"休假管理"这类只出现在标题里的词也能命中——我们词法
                   通道是主力，弱向量受益有限，故只在词法侧加前缀）
      chapter      所属"章"标题（写入 metadata，供来源章节路径展示）
      article      块起始的"条"号（如有）

    分块仍按段落（=条）打包、超长按句切（见 chunk_text 同款逻辑），
    额外维护"当前章"并标注每块归属。
    """
    paragraphs = [p.strip() for p in content.split("\n\n") if p.strip()]

    # 给每段打上其所属"章"
    chapter = ""
    tagged: List[Tuple[str, str]] = []
    for para in paragraphs:
        if _CHAPTER_RE.match(para):
            chapter = _heading_line(para)
        tagged.append((para, chapter))

    raw: List[Tuple[str, str]] = []  # (chunk_text, chapter)
    current, current_ch = "", ""
    for para, ch in tagged:
        if _is_table_para(para):
            # 表格强制整块为一个 chunk（保表头↔数据行对应、单位、来源），不按字数切、不与正文合并。
            # 紧邻的短文本段（标题/单位说明，如"…详见下表（单位：元）"）并入表格块保上下文。
            tbl = para
            if current.strip() and len(current.strip()) <= 120 and not _is_table_para(current):
                tbl = current.strip() + "\n\n" + para
                current, current_ch = "", ""
            elif current.strip():
                raw.append((current.strip(), current_ch))
                current, current_ch = "", ""
            raw.append((tbl, ch))
            continue
        if len(para) > max_chars:
            if current.strip():
                raw.append((current.strip(), current_ch))
                current = ""
            for piece in _split_long_paragraph(para, max_chars):
                raw.append((piece, ch))
            continue
        if current and len(current) + len(para) + 2 > max_chars:
            raw.append((current.strip(), current_ch))
            current, current_ch = para, ch
        else:
            if not current:
                current_ch = ch
            current += "\n\n" + para if current else para
    if current.strip():
        raw.append((current.strip(), current_ch))
    if not raw:
        raw = [(content[:max_chars], "")]

    out: List[Dict[str, str]] = []
    for text, ch in raw:
        m = _ARTICLE_RE.match(text)
        article = m.group(1) if m else ""
        # 前缀只补"正文里没有"的标题成分，避免章标题块里章名重复一遍
        prefix = " ".join(p for p in (title, ch) if p and p not in text)
        out.append({
            "text": text,
            "indexed_text": (prefix + "\n" + text) if prefix else text,
            "chapter": ch,
            "article": article,
        })
    return out


class KnowledgeBase:
    """A named knowledge base backed by hybrid (lexical + vector) search."""

    def __init__(self, name: str):
        self.name = name
        self.index_dir = kb_index_root() / name
        self.config_path = self.index_dir / "kb.yaml"
        self.meta_path = self.index_dir / "docs_meta.json"

        self.store = DocumentStore(self.index_dir / "docs")
        self.lexical = LexicalIndex()
        self.vector = VectorIndex(self.index_dir)
        self._loaded = False
        self._loaded_meta_mtime: Optional[float] = None
        self._lock = threading.RLock()
        #: 文档摘要后台 backfill 线程（防同步 LLM 调用拖垮 reparse RPC / 阻塞网关）。
        self._summary_thread: Optional[threading.Thread] = None

    @property
    def index_config(self) -> Dict[str, str]:
        """当前部件配置——写入 meta，变化即触发重建。"""
        return {
            "tokenizer": self.lexical.tokenizer_name,
            "embedding": EMBEDDING_NAME,
            "chunk_max_chars": str(CHUNK_MAX_CHARS),
            # 分块/分词方案版本：分块或分词逻辑变化（contextual 路径、表格整块、
            # 中英文混合切分…）时 +1，写入 meta → 变化即自动失效重建。
            "chunk_scheme": "ctx-v3",
        }

    # ── Config ──────────────────────────────────────────────────────────────

    def config(self) -> dict:
        return schema.load_config(self.config_path, self.name)

    def save_config(self, description: str = "") -> None:
        self.index_dir.mkdir(parents=True, exist_ok=True)
        schema.save_config(self.config_path, self.name, description)

    # ── Documents（写路径统一：改完 docs/ 即重建索引）─────────────────────────

    def list_documents(self) -> List[Dict[str, Any]]:
        return self.store.list_documents()

    def add_document(self, source_path: str, overwrite: bool = False) -> Dict[str, Any]:
        with self._lock:
            result = self.store.add_document(source_path, overwrite=overwrite)
            if result.get("status") == "ok":
                self.set_doc_meta(Path(result["md_file"]).name, {
                    "source_type": "file",
                    "ingested_at": _now_iso(),
                })
                self._build_index()
        # 文档摘要（分层检索文档摘要层）：仅大库需要（小库走全块注入、不用摘要层），
        # 故只在库已超 fulltext 阈值时生成，避免给小库/个人库每次上传都付 LLM 成本。
        # 后台异步生成，不阻塞 add RPC（LLM 调用慢）。
        if result.get("status") == "ok" and self.store.total_md_bytes() > FULLTEXT_BUDGET_BYTES:
            self._spawn_summary_one(Path(result["md_file"]).name)
        return result

    def add_text(self, title: str, text: str, overwrite: bool = False) -> Dict[str, Any]:
        """文字笔记入库：原样落成 md、标来源 note，重建索引。"""
        with self._lock:
            result = self.store.add_text(title, text, overwrite=overwrite)
            if result.get("status") == "ok":
                self.set_doc_meta(Path(result["md_file"]).name, {
                    "source_type": "note",
                    "ingested_at": _now_iso(),
                })
                self._build_index()
        if result.get("status") == "ok" and self.store.total_md_bytes() > FULLTEXT_BUDGET_BYTES:
            self._spawn_summary_one(Path(result["md_file"]).name)
        return result

    def add_url(self, url: str, overwrite: bool = False) -> Dict[str, Any]:
        """网页摄入：抓正文 → 辅助 LLM 翻译成中文入库 + 摘要/核心价值 + 保留 URL，重建索引。
        抓取/翻译失败返回结构化 error（reason=fetch_failed/translate_failed）。"""
        from tui_gateway.kb import ingest
        with self._lock:
            try:
                page = ingest.fetch_web(url)
            except Exception as exc:
                return {"status": "error", "reason": "fetch_failed", "message": f"抓取网页失败：{exc}"}
            try:
                brief = ingest.translate_and_brief(page["text"])
            except Exception as exc:
                return {"status": "error", "reason": "translate_failed", "message": f"翻译失败：{exc}"}
            result = self.store.add_text(page["title"], brief["translated"], overwrite=overwrite)
            if result.get("status") == "ok":
                self.set_doc_meta(Path(result["md_file"]).name, {
                    "source_type": "url",
                    "source_url": url,
                    "summary": brief["summary"],
                    "core_value": brief["core_value"],
                    "ingested_at": _now_iso(),
                })
                self._build_index()
                result["title"] = page["title"]
            return result

    def delete_document(self, filename: str) -> Dict[str, Any]:
        with self._lock:
            result = self.store.delete_document(filename)
            if result.get("status") == "ok":
                self._build_index()
            return result

    def reindex(self, progress=None) -> Dict[str, Any]:
        """从 docs/（唯一事实源）全量重建索引——解析逻辑升级后免手动删传。"""
        with self._lock:
            self._build_index(progress=progress)
            return {
                "status": "ok",
                "doc_count": len(self.store.list_documents()),
                "indexed_chunks": self.meta_chunk_count(),
            }

    def reparse(self, progress=None) -> Dict[str, Any]:
        """用当前解析器重新解析保留的原始文件（覆盖派生 md）再全量重建索引。
        让已建库享受解析器升级（PDF 段落重排、contextual 分块）而无需重新上传。
        顺带为缺摘要的文档补生成文档摘要层（存量大库 reparse 时一并补上，宽问题可用）。
        进度写入 _KB_PROGRESS，前端轮询 kb.progress 显示全程（解析/分块/嵌入/后台摘要）。"""
        report = progress or self._report
        try:
            with self._lock:
                stats = self.store.reparse_all(progress=report)
                self._build_index(progress=report)
                result = {
                    "status": "ok",
                    "reparsed": stats["reparsed"],
                    "skipped": stats["skipped"],
                    "failed": stats["failed"],
                    "details": stats["details"],
                    "doc_count": len(self.store.list_documents()),
                    "indexed_chunks": self.meta_chunk_count(),
                }
        except Exception:
            self._clear_progress()
            raise
        # 摘要 backfill：仅大库需要（小库走全块注入）。**后台异步**——20+ 次 LLM 调用若同步
        # 跑，会拖到 reparse RPC 超时（前端误报"失败"）+ 占住网关致其他库一时打不开（实测）。
        # reparse 重建完即返回，摘要后台慢慢补（其进度同样写 _KB_PROGRESS，前端续看）。
        if self.store.total_md_bytes() > FULLTEXT_BUDGET_BYTES:
            self._spawn_summary_backfill()
            result["summaries"] = "backfilling"
        else:
            self._clear_progress()  # 小库无后台摘要，立即结束进度
        return result

    def delete(self) -> Dict[str, Any]:
        """Delete the entire knowledge base (index + docs)."""
        import shutil

        with self._lock:
            self.vector.close()  # 释放 chroma 句柄再删它脚下的目录
            self._loaded = False
            if self.index_dir.exists():
                shutil.rmtree(str(self.index_dir))
        return {"status": "ok", "message": f"Deleted knowledge base {self.name}"}

    def meta_chunk_count(self) -> int:
        return schema.meta_chunk_count(self.meta_path)

    # ── 文档效力说明（知识治理）──────────────────────────────────────────────
    # 同库多份文档对同一事项规定不一致是企业制度库常态（新办法取代旧办法的
    # 部分条款）。效力说明随文档注入，让模型有确定依据做取舍，而不是赌
    # 哪份文档"看起来"对。存于 kb.yaml 的 doc_notes: {md 文件名: 说明}。

    def get_doc_notes(self) -> Dict[str, str]:
        notes = self.config().get("doc_notes") or {}
        return notes if isinstance(notes, dict) else {}

    def set_doc_note(self, filename: str, note: str) -> None:
        cfg = self.config()
        notes = cfg.get("doc_notes") or {}
        if note.strip():
            notes[filename] = note.strip()
        else:
            notes.pop(filename, None)
        cfg["doc_notes"] = notes
        import yaml

        from tui_gateway.kb.schema import SCHEMA_VERSION, atomic_write_text
        cfg["schema_version"] = SCHEMA_VERSION
        atomic_write_text(self.config_path, yaml.dump(cfg, allow_unicode=True))

    # 文档来源元数据：kb.yaml 的 doc_meta {md文件名: {source_type(file/note/url),
    # source_url, summary, core_value, ingested_at}}，供笔记/网页摄入溯源与引用卡片展示。
    def get_doc_meta(self) -> Dict[str, dict]:
        meta = self.config().get("doc_meta") or {}
        return meta if isinstance(meta, dict) else {}

    def set_doc_meta(self, filename: str, meta: dict) -> None:
        import yaml

        from tui_gateway.kb.schema import SCHEMA_VERSION, atomic_write_text
        # 上锁：后台摘要 backfill 线程与主线程都会写 kb.yaml，read-merge-write 需串行防丢更新。
        with self._lock:
            cfg = self.config()
            dm = cfg.get("doc_meta") or {}
            dm[filename] = {**(dm.get(filename) or {}), **meta}
            cfg["doc_meta"] = dm
            cfg["schema_version"] = SCHEMA_VERSION
            atomic_write_text(self.config_path, yaml.dump(cfg, allow_unicode=True))

    # ── 文档摘要层（分层检索）────────────────────────────────────────────────
    def _summarize_and_store(self, md_name: str) -> bool:
        """为单个文档生成文档级摘要写入 doc_meta。LLM 失败/无 provider 时静默降级
        （不写 summary，宽问题注入用标题兜底），不阻塞入库。返回是否成功。"""
        try:
            from tui_gateway.kb import ingest
            md_path = self.store.docs_dir / md_name
            if not md_path.exists():
                return False
            text = md_path.read_text(encoding="utf-8", errors="replace")
            brief = ingest.summarize_document(text)
            if brief.get("summary"):
                self.set_doc_meta(md_name, {
                    "summary": brief["summary"],
                    "key_points": brief.get("key_points") or [],
                })
                return True
        except Exception as exc:
            logger.warning("doc summary 生成失败 %s: %s", md_name, exc)
        return False

    def ensure_doc_summaries(self) -> Dict[str, Any]:
        """为缺摘要的文档补生成（存量库/摄入降级过的）——宽问题走文档摘要层前的 backfill。
        逐个 LLM 调用，调用方注意耗时（大库可能数十次）；进度写 _KB_PROGRESS 供前端轮询。"""
        meta = self.get_doc_meta()
        md_docs = [d["name"] for d in self.store.list_documents() if d["name"].endswith(".md")]
        todo = [n for n in md_docs if not (meta.get(n) or {}).get("summary")]
        total = len(todo)
        generated = failed = 0
        for i, name in enumerate(todo, 1):
            self._report("summarizing", i, total, name)
            if self._summarize_and_store(name):
                generated += 1
            else:
                failed += 1
        return {"status": "ok", "generated": generated,
                "skipped": len(md_docs) - total, "failed": failed}

    def _spawn_summary_backfill(self) -> None:
        """后台 daemon 线程跑全库摘要 backfill（reparse 用）——LLM 慢，不能同步占住 reparse
        RPC（前端超时显示"失败"）和网关（其他库一时打不开）。同 KB 已有 backfill 在跑则跳过。"""
        t = self._summary_thread
        if t is not None and t.is_alive():
            logger.info("kb=%s 摘要 backfill 已在进行，跳过重复触发", self.name)
            return

        def _run():
            try:
                r = self.ensure_doc_summaries()
                logger.info("kb=%s 摘要 backfill 完成: %s", self.name, r)
            except Exception as exc:
                logger.warning("kb=%s 摘要 backfill 失败: %s", self.name, exc)
            finally:
                self._clear_progress()  # 后台摘要结束，前端进度收尾

        th = threading.Thread(target=_run, name=f"kb-summary-{self.name}", daemon=True)
        self._summary_thread = th
        th.start()

    def _spawn_summary_one(self, md_name: str) -> None:
        """后台 daemon 线程为单个文档生成摘要（add 用）——不阻塞 add RPC。"""
        threading.Thread(
            target=self._summarize_and_store, args=(md_name,),
            name=f"kb-summary1-{self.name}", daemon=True,
        ).start()

    # ── 进度上报（#36）────────────────────────────────────────────────────────
    def _report(self, stage: str, current: int, total: int, detail: str = "",
                op: str = "reparse") -> None:
        _KB_PROGRESS[self.name] = {
            "op": op, "stage": stage, "current": current, "total": total,
            "detail": detail, "ts": _now_iso(),
        }

    def _clear_progress(self) -> None:
        _KB_PROGRESS[self.name] = None

    # ── Indexing ────────────────────────────────────────────────────────────

    def _build_index(self, progress=None) -> None:
        """从 docs/（唯一事实源）全量重建两路索引与 meta。
        progress(stage, current, total, detail)：分块/嵌入阶段上报（#36），可空。"""
        self.index_dir.mkdir(parents=True, exist_ok=True)

        texts: List[str] = []       # 原始块文本：向量索引 + 展示
        lex_texts: List[str] = []   # 带标题路径前缀：仅词法 BM25 索引
        chunk_ids: List[str] = []
        metadatas: List[Dict] = []
        doc_list = self.store.read_corpus()
        n_docs = len(doc_list)

        def _p(stage, cur, total, detail=""):
            if progress:
                try:
                    progress(stage, cur, total, detail)
                except Exception:
                    pass

        for di, doc in enumerate(doc_list, 1):
            _p("chunking", di, n_docs, doc.get("path", ""))
            for ci, ck in enumerate(chunk_document(doc["content"], doc.get("title", ""))):
                if not ck["text"].strip():
                    continue
                texts.append(ck["text"])
                lex_texts.append(ck["indexed_text"])
                chunk_ids.append(f"{doc['id']}#chunk{ci}")
                metadatas.append({
                    "source": doc["path"],
                    "folder": doc["folder"],
                    "title": doc["title"],
                    "chunk": ci,
                    "chapter": ck["chapter"],
                    "article": ck["article"],
                })

        _p("embedding", 0, 0, f"{len(texts)} 块向量化")
        self.vector.build(texts, chunk_ids, metadatas)
        self.lexical.build(lex_texts, chunk_ids)
        schema.save_meta(self.meta_path, doc_list, chunk_ids, self.index_config)
        self._loaded = True
        self._loaded_meta_mtime = self._meta_mtime()

        if texts:
            logger.info(
                "KB '%s' indexed: %d docs, %d chunks (tokenizer=%s)",
                self.name, len(doc_list), len(texts), self.lexical.tokenizer_name,
            )
        else:
            logger.warning("No content chunks found for KB %s", self.name)

    def _meta_mtime(self) -> Optional[float]:
        try:
            return self.meta_path.stat().st_mtime
        except OSError:
            return None

    def _ensure_loaded(self) -> None:
        """加载或重建索引。meta 契约不匹配 / chroma 损坏 → 从 docs/ 重建。

        以 meta 文件 mtime 做过期检测：磁盘上的库被其他进程（评测脚本、
        其他 profile、手工操作）改动后，本进程的内存索引自动重新加载，
        而不是继续用过期数据作答。
        """
        if self._loaded and self._loaded_meta_mtime == self._meta_mtime():
            return
        meta = schema.load_meta(self.meta_path, self.index_config)
        if meta is not None and self.vector.open():
            stored = self.vector.all_chunks()
            if stored is not None and stored["ids"]:
                self.lexical.build(stored["documents"], stored["ids"])
                self._loaded = True
                self._loaded_meta_mtime = self._meta_mtime()
                return
        self._build_index()

    # ── Search ──────────────────────────────────────────────────────────────

    def _reranker(self):
        """词法 reranker（覆盖度精排，修块排序）。词法通道不可用时返回 None。"""
        return LexicalReranker(self.lexical) if self.lexical.available else None

    def search(self, query: str, top_k: int = 5) -> List[Dict[str, Any]]:
        """三段式混合检索（见 pipeline 模块）。任一通道不可用自动降级。
        查询改写（#32）：原查询 + LLM 改写各召回、RRF 累加合并，提升非标准问法的召回。"""
        extra = _query_rewrites(query)
        with self._lock:
            self._ensure_loaded()
            return search_pipeline(query, top_k, self.lexical, self.vector,
                                   reranker=self._reranker(), extra_queries=extra)

    def explain_search(self, query: str, top_k: int = 8) -> Dict[str, Any]:
        """检索链路可视化（#21）：跑带解释的检索并附带真实问答路由信息。

        路由按库体量分流——小库走全文注入(fulltext)、不经此检索；大库走检索
        (retrieval)。本方法总是跑检索以产出链路数据，但如实返回该库实际问答
        会走哪条路，供 UI 标注（避免用户以为小库问答也按此链路筛选）。"""
        with self._lock:
            self._ensure_loaded()
            payload = explain_pipeline(query, top_k, self.lexical, self.vector, reranker=self._reranker())
        total_bytes = self.store.total_md_bytes()
        payload["route"] = {
            "actual": "fulltext" if total_bytes <= FULLTEXT_BUDGET_BYTES else "retrieval",
            "total_bytes": total_bytes,
            "fulltext_budget_bytes": FULLTEXT_BUDGET_BYTES,
        }
        return payload


# ── Manager ─────────────────────────────────────────────────────────────────

class KBManager:
    """Manages all knowledge bases."""

    def __init__(self):
        self._cache: Dict[str, KnowledgeBase] = {}
        self._cache_lock = threading.Lock()

    def list_kbs(self) -> List[Dict[str, Any]]:
        """List all KBs. Cheap: counts come from docs_meta.json, chroma is
        never loaded here so the UI list stays snappy."""
        root = kb_index_root()
        root.mkdir(parents=True, exist_ok=True)

        kbs = []
        for d in sorted(root.iterdir()):
            if d.is_dir() and (d / "kb.yaml").exists():
                kb = self._get_or_create(d.name)
                cfg = kb.config()
                kbs.append({
                    "name": kb.name,
                    "description": cfg.get("description", ""),
                    "created_at": cfg.get("created_at", ""),
                    "doc_count": len(kb.list_documents()),
                    "indexed_chunks": kb.meta_chunk_count(),
                })
        return kbs

    def get_kb(self, name: str) -> KnowledgeBase:
        return self._get_or_create(name)

    def create_kb(self, name: str, description: str = "") -> KnowledgeBase:
        kb = self._get_or_create(name)
        kb.save_config(description=description)
        return kb

    def delete_kb(self, name: str) -> Dict[str, Any]:
        kb = self._get_or_create(name)
        result = kb.delete()
        with self._cache_lock:
            self._cache.pop(name, None)
        return result

    def _get_or_create(self, name: str) -> KnowledgeBase:
        with self._cache_lock:
            if name not in self._cache:
                self._cache[name] = KnowledgeBase(name)
            return self._cache[name]


# ── Singleton ───────────────────────────────────────────────────────────────

_manager: Optional[KBManager] = None
_manager_lock = threading.Lock()


def get_manager() -> KBManager:
    global _manager
    with _manager_lock:
        if _manager is None:
            _manager = KBManager()
        return _manager


# ── Prompt-side context assembly ────────────────────────────────────────────

#: KB 权威性规则。背景：知识库资料被删除后，agent 曾经由"同会话历史"和
#: "session_search 跨会话搜索"两条旁路复用已删资料的旧答案（2026-06-12 实测）。
#: 选库问答的语义是"以库为准"，必须显式压制库外旧数据来源。
#: 实测教训：抽象的"历史可能过期"压不过上下文里模型自己的旧计算过程，
#: 必须给出具体事实（当前文档清单）让失效判断可执行——见 _authority_rules()。
_AUTHORITY_RULES_BODY = (
    "知识库使用规则（必须遵守）：\n"
    "0. 输出格式硬性要求：回答的第一行必须是“依据文档：<文档名>”，且文档名"
    "必须出自上面的清单。**需要计算或推导的问题属于正常情况**：只要计算所用"
    "的数值（如工资标准、系数、补贴金额）来自清单内文档，就引用提供这些数值"
    "的文档（可多个），然后给出计算过程和结果——计算结果本身不需要原文写明。"
    "只有当所需的数值依据在文档中确实找不到时，第一行才写“依据文档：无”并"
    "回答“知识库中当前没有该信息（资料可能已变更）”。\n"
    "1. 上述知识库内容是当前最新状态，是回答本问题的唯一权威事实来源。"
    "其正文里写明的事实——包括文中提到的日期、过渡期、生效时间、历史沿革、"
    "制度调整——都属当前**有效内容**，必须据此直接回答；**不得**因为正文里"
    "出现了某个日期或提到过某次调整，就推断该事实“已过期/已失效”而拒答。"
    "事实“失效”只发生在一种情形：它只见于下面清单之外的文档（即已被删除"
    "的文档）；只要答案写在上面提供的文档正文里，就一律照实回答。\n"
    "2. 知识库资料会被增删修改。本会话或历史会话中的旧回答（包括具体数字、"
    "计算过程）若引用了上面清单之外的文档，说明该文档已被删除，其内容与"
    "结论已全部失效，禁止复用、禁止凭记忆重算。\n"
    "3. 禁止使用 session_search、记忆检索等工具到历史会话中查找本应来自"
    "该知识库的事实。\n"
    "3.5 多份文档对同一事项规定不一致时：优先采用带有效力说明指明为准的"
    "文档；无效力说明时，优先采用标题与该事项更对口的专门文档（如薪酬、"
    "津补贴问题以《薪酬管理办法》为准，而非泛泛提及的其他办法），并在"
    "答案中说明你选择了哪份文档作为依据、为什么。\n"
    "3.7 部分匹配不要硬拒：若知识库内容**与问题相关但未完全覆盖**所问（如问 A 只查到"
    "相近的 B、只规定了部分情形/条件、只有上位原则而无具体数值），应**先把找到的相关"
    "内容如实呈现**并说明它与问题的关系，再指出哪一部分知识库未涵盖——不要因为"
    "“不完全对上”就直接答“没有”。\n"
    "4. 只有当知识库内容**与问题完全无关、找不到任何可用依据**时，才明确告知用户"
    "“知识库中当前没有该信息（资料可能已变更）”——即使本会话先前给出过答案，也必须改为"
    "此回答，并说明所依据的资料已不在知识库中。"
)


def _authority_rules(kb: "KnowledgeBase") -> str:
    """权威性规则 + 当前文档清单（让"历史回答是否失效"成为可核对的事实）。"""
    md_names = sorted(
        d["name"] for d in kb.store.list_documents() if d["name"].endswith(".md")
    )
    notes = kb.get_doc_notes()
    labeled = [f"{n}（效力说明：{notes[n]}）" if notes.get(n) else n for n in md_names]
    inventory = "、".join(labeled) if labeled else "（库内当前没有任何文档）"
    return (
        f"当前知识库「{kb.name}」的文档清单（仅有这 {len(md_names)} 份，"
        f"清单之外的文档均已被删除）：{inventory}\n\n" + _AUTHORITY_RULES_BODY
    )


def build_kb_miss_context(kb_name: str) -> str:
    """零命中（或库为空）时注入的指令——与命中分支同一套权威性语义。"""
    kb = get_manager().get_kb(kb_name)
    return (
        f"（知识库「{kb_name}」中未检索到与该问题相关的内容，请如实告知用户"
        "“知识库中当前没有该信息（资料可能已变更）”。不得复用历史对话中的"
        "相关答案，也不得用 session_search、记忆检索等工具到历史会话中查找"
        "替代答案，更不要编造库内信息。）\n\n" + _authority_rules(kb)
    )


def _all_chunks(kb: "KnowledgeBase") -> List[Dict[str, Any]]:
    """小库全块注入用：按文档顺序产出全部 chunk（文本+来源+章节路径）。编号即注入 [n]，
    build_kb_context 与 collect_citations 共用此顺序，保证答案 [n] 与引用卡片一一对应。"""
    out: List[Dict[str, Any]] = []
    for doc in kb.store.read_corpus():
        for ck in chunk_document(doc["content"], doc.get("title", "")):
            if ck["text"].strip():
                out.append({
                    "text": ck["text"],
                    "source": doc["path"],
                    "chapter": ck.get("chapter", ""),
                    "article": ck.get("article", ""),
                })
    return out


def _format_all_chunks(kb_name: str, kb: "KnowledgeBase", chunks: List[Dict[str, Any]]) -> str:
    """小库全块注入：整库所有 chunk 编号 [n] 注入——内容与整库全文等价（零检索损失），
    但块级编号让引用精确到条/表（修 bug2 "引用全库"），退役 whole-doc fulltext。"""
    notes = kb.get_doc_notes()
    lines = [
        f"以下是知识库「{kb_name}」的全部内容（库较小，已按段落/条目编号 ━━ [n] ━━ 完整提供，"
        "标注来源文档与章节路径）。请据此回答用户问题，并在**每个结论句末尾用 [n] 标注它所"
        "依据的片段编号**（可多个如 [1][3]），便于溯源核对；若与问题无关，请如实说明知识库"
        "中未找到相关内容。",
        "涉及数值计算或表格查询时：先从下方内容中摘出所需数值并注明出处，再分步列式计算；"
        "如有代码执行工具可用其验算。提问中的条目写法可能与表格规范写法略有差异（如“M4-1”"
        "对应表格中的“M/P4-1”、“等级1”对应“第一档”），请按语义对应到表格条目。",
        "",
    ]
    for i, c in enumerate(chunks, 1):
        source = c.get("source", "未知")
        path = " › ".join(p for p in (c.get("chapter", ""), c.get("article", "")) if p)
        lines.append(f"━━ [{i}] {source}" + (f"｜{path}" if path else "") + " ━━")
        if notes.get(source):
            lines.append(f"【效力说明】{notes[source]}")
        lines.append((c.get("text") or "").strip())
        lines.append("")
    return "\n".join(lines)


#: 宽问题信号词——命中即走文档摘要层（分层检索 §4）。误判容忍：宽误判窄=退回
#: 块检索；窄误判宽=多给摘要，均不致命。后续可换轻量 LLM 意图分类（留档位）。
_WIDE_INTENT_SIGNALS = (
    "总结", "概述", "综述", "概括", "汇总", "梳理", "罗列", "列举", "有哪些",
    "哪些方面", "哪些内容", "涵盖", "包括哪些", "包含哪些", "整体上", "全部",
    "所有", "对比", "比较", "介绍一下", "简介", "框架", "构成", "概况",
)


def _classify_intent(query: str) -> str:
    """启发式查询意图：'wide'（总结/有哪些/涵盖→文档摘要层）| 'narrow'（其余→块检索）。"""
    return "wide" if any(s in (query or "") for s in _WIDE_INTENT_SIGNALS) else "narrow"


def _format_doc_summaries(kb: "KnowledgeBase") -> str:
    """宽问题注入：全库文档摘要清单（每文档一段摘要代表），给广度而非深度。
    无摘要的文档用标题 + 正文开头兜底（摄入降级/存量未 backfill）。"""
    corpus = kb.store.read_corpus()
    if not corpus:
        return ""
    meta = kb.get_doc_meta()
    notes = kb.get_doc_notes()
    lines = [
        f"以下是知识库「{kb.name}」全部 {len(corpus)} 份文档的摘要清单（每份一段摘要代表"
        "其内容），用于回答“总结 / 有哪些 / 涵盖哪些方面”这类需要纵观全库的宏观问题。"
        "请综合所有摘要全面作答、覆盖所有相关文档，并注明结论涉及哪些文档；需要某文档"
        "的具体条文或数值时，用 read_file 读取下方对应路径，或就具体子问题再向知识库提问。",
        "",
    ]
    paths: Dict[str, str] = {}
    for doc in corpus:
        src = doc["path"]
        m = meta.get(src) or {}
        lines.append(f"━━ 文档：{src} ━━")
        if notes.get(src):
            lines.append(f"【效力说明】{notes[src]}")
        summary = (m.get("summary") or "").strip()
        if summary:
            lines.append(f"摘要：{summary}")
            kps = m.get("key_points") or []
            if kps:
                lines.append("涉及：" + "、".join(kps))
        else:
            head = (doc.get("content") or "").strip().replace("\n", " ")[:120]
            lines.append(f"（摘要未生成）标题：{doc.get('title', '')}｜开头：{head}")
        lines.append("")
        cand = kb.store.docs_dir / src
        if cand.exists():
            paths[src] = str(cand)
    if paths:
        lines.append("来源文档完整路径（需要完整内容时用 read_file 读取）：")
        for s, p in paths.items():
            lines.append(f"- {s}: {p}")
        lines.append("")
    return "\n".join(lines)


def _select_injected(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """从检索结果按"去重 + RETRIEVAL_CONTEXT_BUDGET_BYTES 预算"选出真正注入的命中块。
    build_kb_context 的注入与 collect_citations 的引用卡片共用此函数，保证答案里的
    [n] 编号与卡片一一对应（injected 是 results 的去重/预算子集，不是原始 top-k）。"""
    injected: List[Dict[str, Any]] = []
    seen: set = set()
    used = 0
    for r in results:
        text = (r.get("text") or "").strip()
        if not text:
            continue
        key = (r.get("source", ""), text[:60])
        if key in seen:
            continue
        size = len(text.encode("utf-8"))
        if injected and used + size > RETRIEVAL_CONTEXT_BUDGET_BYTES:
            continue  # 预算满则跳过更弱的，不 break（让小块还有机会进）
        seen.add(key)
        used += size
        injected.append(r)
    if not injected and results:
        injected = results[:1]
    return injected


def build_kb_context(kb_name: str, query: str, top_k: int = 5) -> Optional[str]:
    """Retrieve from *kb_name* and format an injection block for the prompt.

    小库（全部 MD ≤ FULLTEXT_BUDGET_BYTES）直接全文注入——没有切块损失，
    表格/数值类问题不再需要二次读文件。大库走三段式检索，附来源全文路径，
    片段不够时 agent 可用 read_file 取完整文档。返回 None 表示无可用内容
    （调用方明确告知用户，不编造）。
    """
    kb = get_manager().get_kb(kb_name)

    # 小库：全块注入（所有 chunk 编号 [n]，内容与整库全文等价、零检索损失，宽窄问题都
    # 完整；块级编号让引用精确到条/表，修 bug2 "引用全库"）。退役 whole-doc fulltext。
    if kb.store.total_md_bytes() <= FULLTEXT_BUDGET_BYTES:
        chunks = _all_chunks(kb)
        if chunks:
            return _format_all_chunks(kb_name, kb, chunks) + "\n" + _authority_rules(kb) + "\n"
        return None

    # 大库宽问题（总结/有哪些/涵盖）：先注入全库文档摘要（广度）——破解 top-k 块检索对
    # 宏观问题的结构性覆盖不足（实测某 23 文档制度库总结题 top_k=5 仅覆盖 2~8 文档）；再叠加
    # 下方检索块（深度）。hybrid 对意图误判鲁棒：跨库问题靠摘要覆盖全、主题内枚举（"招聘
    # 有哪些方式"）靠块给细节，不必精确区分两类"有哪些"。
    wide = _classify_intent(query) == "wide"
    summary_block = _format_doc_summaries(kb) if wide else ""

    results = kb.search(query, top_k=top_k)
    if not results:
        # 宽问题即便无块命中，摘要层仍能答"有哪些/总结"类问题
        if wide and summary_block.strip():
            return summary_block + "\n" + _authority_rules(kb) + "\n"
        return None

    # 注入命中 chunk（≈条/整表）本身，而非整篇文档：命中块已带答案
    # （§11.2 实测展开依赖度≈0），降 token / lost-in-the-middle、容纳更多文档；
    # 完整文档留 read_file 路径兜底，需要跨条/全文时模型自取。
    doc_notes = kb.get_doc_notes()
    injected = _select_injected(results)

    # 命中来源文档的完整路径（read_file 兜底）
    doc_paths: Dict[str, str] = {}
    for r in results:
        source = r.get("source", "")
        if source and source not in doc_paths:
            candidate = kb.store.docs_dir / source
            if candidate.exists():
                doc_paths[source] = str(candidate)

    lines = [
        f"以下是从知识库「{kb_name}」中检索到的相关片段（按相关度排序，每段以 ━━ [n] ━━"
        "标注编号、来源文档与章节路径）。请据此回答，并在**每个结论句末尾用 [n] 标注它"
        "所依据的片段编号**（n 即对应片段的编号，可多个如 [1][3]），便于溯源核对；"
        "若与问题无关，请如实说明知识库中未找到相关内容。需要某文档的完整内容"
        "（跨条/上下文）时，用 read_file 读取下方对应路径。",
        "涉及数值计算或表格查询时：先从下方内容中摘出所需数值并注明出处，再分步列式"
        "计算；如有代码执行工具可用其验算。提问中的条目写法可能与表格规范写法略有差异"
        "（如“M4-1”对应表格中的“M/P4-1”、“等级1”对应“第一档”），请按语义对应到表格条目。",
        "",
    ]
    for i, r in enumerate(injected, 1):
        source = r.get("source", "未知")
        path = " › ".join(p for p in (r.get("chapter", ""), r.get("article", "")) if p)
        head = f"━━ [{i}] {source}" + (f"｜{path}" if path else "") + " ━━"
        lines.append(head)
        if doc_notes.get(source):
            lines.append(f"【效力说明】{doc_notes[source]}")
        lines.append((r.get("text") or "").strip())
        lines.append("")
    if doc_paths:
        lines.append("来源文档完整路径（需要完整内容时用 read_file 读取）：")
        for source, path in doc_paths.items():
            lines.append(f"- {source}: {path}")
        lines.append("")
    lines.append(_authority_rules(kb))
    lines.append("")
    body = "\n".join(lines)
    # 宽问题：全库摘要（广度）置于检索块（深度）之前
    if wide and summary_block.strip():
        return summary_block + "\n" + body
    return body


def collect_citations(kb_name: str, query: str, top_k: int = 5) -> Dict[str, Any]:
    """真实问答会注入的命中块清单——编号与 build_kb_context 注入的 [n] 完全一致，
    供答案下方"引用卡片"展示（#27）。

    诚实语义：这是"模型可见的依据块"，非"系统验证的事实依据"——前端须如此标注。
    小库走全块注入：返回全部 chunk（route=fulltext-blocks，编号与注入 [n] 对齐），
    前端证据过滤只展示答案真正引用的块（修 bug2 "引用全库"）。大库窄问题返回命中块。
    """
    kb = get_manager().get_kb(kb_name)
    if kb.store.total_md_bytes() <= FULLTEXT_BUDGET_BYTES:
        # 小库全块注入：引用为全部 chunk（编号与注入 [n] 一致），前端证据过滤只展示答案
        # 真正引用的块（修 bug2 "引用全库"——之前整库整篇都标成来源）。
        notes = kb.get_doc_notes()
        doc_meta = kb.get_doc_meta()
        cites = []
        for i, c in enumerate(_all_chunks(kb), 1):
            source = c.get("source", "未知")
            path = " › ".join(p for p in (c.get("chapter", ""), c.get("article", "")) if p)
            try:
                terms = kb.lexical.matched_terms(query, c.get("text", ""))
            except Exception:
                terms = []
            cites.append({
                "index": i,
                "source": source,
                "path": path,
                "excerpt": (c.get("text") or "").strip(),
                "score": 0.0,
                "doc_note": notes.get(source, ""),
                "source_url": (doc_meta.get(source) or {}).get("source_url", ""),
                "terms": terms,
            })
        return {"route": "fulltext-blocks", "citations": cites}
    # 大库宽问题：答案由全库文档摘要（广度）生成，故引用为**文档级**——把每个文档（摘要+
    # 要点作 excerpt）作候选，前端证据过滤只展示答案真正涉及的文档。块级引用对"有哪些/
    # 总结"这类广度答案不匹配（答案列制度名、块是制度正文，对不上）——实测引用"感觉不对"。
    if _classify_intent(query) == "wide":
        notes = kb.get_doc_notes()
        doc_meta = kb.get_doc_meta()
        cites = []
        for i, doc in enumerate(kb.store.read_corpus(), 1):
            source = doc.get("path", "未知")
            m = doc_meta.get(source) or {}
            summary = (m.get("summary") or "").strip()
            kps = m.get("key_points") or []
            # excerpt 用摘要+要点（答案由摘要生成，证据过滤需匹配摘要文本才能命中该文档）；
            # 无摘要回退正文头。
            excerpt = (summary + (("　" + "、".join(kps)) if kps else "")) or (doc.get("content") or "")[:300]
            cites.append({
                "index": i,
                "source": source,
                "path": "",
                "excerpt": excerpt.strip(),
                "score": 0.0,
                "doc_note": notes.get(source, ""),
                "source_url": m.get("source_url", ""),
                "terms": [],
            })
        return {"route": "summary", "citations": cites}
    results = kb.search(query, top_k=top_k)
    injected = _select_injected(results)
    notes = kb.get_doc_notes()
    doc_meta = kb.get_doc_meta()
    cites: List[Dict[str, Any]] = []
    for i, r in enumerate(injected, 1):
        source = r.get("source", "未知")
        path = " › ".join(p for p in (r.get("chapter", ""), r.get("article", "")) if p)
        text = (r.get("text") or "").strip()
        score = r.get("combined_score")
        if score is None:
            score = r.get("score", 0)
        try:
            terms = kb.lexical.matched_terms(query, text)
        except Exception:
            terms = []
        cites.append({
            "index": i,
            "source": source,
            "path": path,
            "excerpt": text,  # 完整命中块（前端完全展示，长块滚动），不截断
            "score": round(float(score or 0), 4),
            "doc_note": notes.get(source, ""),
            "source_url": (doc_meta.get(source) or {}).get("source_url", ""),  # 网页摄入的原文链接
            "terms": terms,  # 查询在该块命中的词，供前端高亮关键信息
        })
    return {"route": "retrieval", "citations": cites}
