"""KB 语义层 — ChromaDB 向量索引（embedding 为可替换部件）。

默认 embedding 用 bge-small-zh-v1.5（fastembed，纯 ONNX 无 torch，dim=512）——中文
语义区分明显更强（实测 query↔正确块 0.74 vs 串台块 0.40，多文档串台显著改善，
golden_recall passage_hit@1 33%→50% 无回退）。模型首次用时懒下载（约 90MB，缓存到
~/.cache）。设 OKAGENT_KB_EMBEDDING=minilm 可退回 Chroma 内置 all-MiniLM-L6-v2
（零额外依赖、零下载，中文偏弱），用于离线/评测基线对比。

模型加载失败（无网/未装）时不静默改用别的向量空间——抛错让 VectorIndex 关闭向量
通道、降级纯词法（BM25），避免"index_config 标 bge、实际写的是 MiniLM 向量"的空间
错配。换 embedding 时改 EMBEDDING_NAME——名字写入 index_config，库索引自动失效重建。
"""
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

#: embedding 选择：默认 bge-small-zh（中文强）；设 OKAGENT_KB_EMBEDDING=minilm 退回
#: Chroma 内置 MiniLM（零依赖零下载，离线/评测基线用）。
_EMBEDDING_CHOICE = os.environ.get("OKAGENT_KB_EMBEDDING", "bge-small-zh").strip().lower()

#: 写入 index_config 的 embedding 标识；换模型必须换名以触发重建。
EMBEDDING_NAME = (
    "chroma-default-minilm" if _EMBEDDING_CHOICE in ("minilm", "default", "chroma")
    else "fastembed-bge-small-zh"
)

COLLECTION = "kb_docs"

#: 单例 EF——fastembed 模型只加载一次（首次调用懒加载，避免无谓启动开销）。
_EF_CACHE: Any = None


def _embedding_function() -> Any:
    """按 EMBEDDING_NAME 返回 Chroma EmbeddingFunction；MiniLM 走 chroma 默认返回 None。

    build/open 两侧都用它，确保写入与查询同一向量空间。"""
    global _EF_CACHE
    if EMBEDDING_NAME != "fastembed-bge-small-zh":
        return None  # Chroma 内置默认 EF（MiniLM）
    if _EF_CACHE is None:
        from chromadb.api.types import Documents, EmbeddingFunction, Embeddings

        class _FastEmbedZh(EmbeddingFunction[Documents]):
            """fastembed BAAI/bge-small-zh-v1.5（ONNX，无 torch）。"""
            _model = None

            def __init__(self) -> None:  # 显式定义避免 chroma 弃用告警
                pass

            @classmethod
            def _get(cls):
                if cls._model is None:
                    from fastembed import TextEmbedding
                    # 离线打包（#33）：OKAGENT_KB_MODEL_DIR 指向随包预置的模型目录时，
                    # fastembed 从此处加载、无需联网下载；未设则用其默认缓存（首次联网下载）。
                    cache_dir = os.environ.get("OKAGENT_KB_MODEL_DIR", "").strip() or None
                    cls._model = TextEmbedding("BAAI/bge-small-zh-v1.5", cache_dir=cache_dir)
                return cls._model

            def __call__(self, input: Documents) -> Embeddings:
                return [list(map(float, e)) for e in self._get().embed(list(input))]

            @staticmethod
            def name() -> str:
                return "fastembed-bge-small-zh"

            def get_config(self) -> Dict[str, Any]:
                return {}

            @staticmethod
            def build_from_config(config: Dict[str, Any]) -> "EmbeddingFunction":
                return _FastEmbedZh()

        _EF_CACHE = _FastEmbedZh()
    return _EF_CACHE


class VectorIndex:
    """单库 chroma 持久化索引。打不开时 available=False，检索降级纯词法。"""

    def __init__(self, index_dir: Path):
        self.index_dir = index_dir
        self._client: Any = None
        self._collection: Any = None

    @property
    def available(self) -> bool:
        return self._collection is not None

    def _ensure_client(self):
        if self._client is None:
            import chromadb
            self._client = chromadb.PersistentClient(path=str(self.index_dir))

    def open(self) -> bool:
        """尝试打开既有 collection；不存在/损坏返回 False（→ 调用方重建）。"""
        try:
            self._ensure_client()
            self._collection = self._client.get_collection(
                COLLECTION, embedding_function=_embedding_function()
            )
            return True
        except Exception as e:
            logger.info("No usable chroma collection at %s: %s", self.index_dir, e)
            self._collection = None
            return False

    def build(self, chunks: List[str], chunk_ids: List[str], metadatas: List[Dict]) -> None:
        self._collection = None
        try:
            self._ensure_client()
            try:
                self._client.delete_collection(COLLECTION)
            except Exception:
                pass  # 不存在即可忽略
            if not chunks:
                return
            self._collection = self._client.create_collection(
                COLLECTION, metadata={"hnsw:space": "cosine"},
                embedding_function=_embedding_function(),
            )
            self._collection.add(ids=chunk_ids, documents=chunks, metadatas=metadatas)
        except Exception as e:
            logger.warning(
                "Vector index build failed at %s (%s) — vector channel disabled",
                self.index_dir, e,
            )
            self._collection = None

    def close(self) -> None:
        """释放句柄（删除库目录前调用）。"""
        self._collection = None
        self._client = None

    def all_chunks(self) -> Optional[Dict[str, List]]:
        """全部 (ids, documents) — 用于进程重启后重建内存 BM25。"""
        if self._collection is None:
            return None
        try:
            got = self._collection.get()
            return {"ids": list(got.get("ids") or []),
                    "documents": list(got.get("documents") or [])}
        except Exception as e:
            logger.warning("chroma get() failed: %s", e)
            return None

    def get_chunk(self, chunk_id: str) -> Dict[str, Any]:
        """单 chunk 的 text/metadata；失败返回空 dict 字段。"""
        text, meta = "", {}
        if self._collection is not None:
            try:
                fetch = self._collection.get(ids=[chunk_id])
                if fetch and fetch.get("documents"):
                    text = fetch["documents"][0]
                if fetch and fetch.get("metadatas"):
                    meta = fetch["metadatas"][0]
            except Exception as e:
                logger.warning("chroma get(%s) failed: %s", chunk_id, e)
        return {"text": text, "meta": meta}

    def search(self, query: str, top_n: int) -> List[Dict[str, Any]]:
        """Return [{id, similarity, excerpt, meta}]，按相似度降序。"""
        if self._collection is None:
            return []
        try:
            res = self._collection.query(query_texts=[query], n_results=top_n)
        except Exception as e:
            logger.warning("vector query failed: %s", e)
            return []
        out = []
        if res and res.get("ids"):
            for i, cid in enumerate(res["ids"][0]):
                dist = res["distances"][0][i] if res.get("distances") else 0
                meta = res["metadatas"][0][i] if res.get("metadatas") else {}
                doc = res["documents"][0][i] if res.get("documents") else ""
                out.append({
                    "id": cid,
                    "similarity": round(1.0 - dist, 4) if dist else 0.0,
                    "excerpt": doc,
                    "meta": meta or {},
                })
        return out
