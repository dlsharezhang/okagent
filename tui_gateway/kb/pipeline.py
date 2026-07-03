"""KB 检索编排层 — 召回 → RRF 融合 → 精排（hook）。

三段式：
  1. 召回：词法（BM25）与向量两路独立取 top-N 候选，各自先过质量门
     （词法只收正分；向量丢弃相似度 < MIN_VECTOR_SIM 的命中）。
  2. 融合：RRF（Reciprocal Rank Fusion，按名次而非分数合并）。两路分数
     量纲不可比，旧版"归一化相加"会把垃圾 top1 放大成满分；RRF 天然免疫。
  3. 精排：reranker hook 预留（见 ``Reranker`` 协议）。v1 不启用——候选
     规模小，先由 eval 数据决定是否值得引入。

降级链：向量通道不可用 → 纯词法；词法不可用 → 纯向量；两路都空 → []，
上层 build_kb_context 返回 None，网关明确告知"未检索到"而不是让模型编造。
"""
import logging
from time import perf_counter
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

#: 向量命中低于该余弦相似度视为噪声，进不了融合。
MIN_VECTOR_SIM = 0.1

#: 词法命中低于通道最高分该比例视为弱命中，不参与融合。
#: BM25 分数跨查询不可比，但同一查询内的相对差距可信——9.87 与 3.3 的
#: 命中不应在名次上被当作 1 与 4 的微小差距。
REL_LEX_FLOOR = 0.35

#: RRF 平滑常数（业界惯用 60）。
RRF_K = 60

#: 通道权重。当前 embedding（MiniLM，英文为主）对中文可靠性低，向量
#: 通道降权；升级中文 embedding（vector.EMBEDDING_NAME 变化）后用
#: eval 黄金集重新标定。
WEIGHT_LEXICAL = 1.0
WEIGHT_VECTOR = 0.6

#: 精排 hook：接收 (query, candidates) 返回重排后的 candidates。
Reranker = Callable[[str, List[Dict[str, Any]]], List[Dict[str, Any]]]

#: 词法 rerank 强度：combined_score *= (1 + RERANK_BETA * IDF加权查询词覆盖度)。
#: 由 eval（passage_hit@1）标定——IDF 加权覆盖度 + beta=3：passage_hit@1 两库
#: 均 42%→58%（固定索引下 doc_hit@1 与 passage_hit@5 不回退；beta≥1.5 后饱和）。
#: 0 等于关闭。
RERANK_BETA = 3.0


class LexicalReranker:
    """词法精排：按"查询词覆盖度"对融合候选重排，把覆盖更多查询词（更可能是
    答案所在条）的块顶上来——修 passage_hit@1（正确段落常排不到第一）。
    无需重模型、确定性、桌面友好，吃 chapter/article 元数据做标题路径加成。"""

    def __init__(self, lexical_index, beta: float = RERANK_BETA):
        self.lex = lexical_index
        self.beta = beta

    def __call__(self, query: str, candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not candidates or not getattr(self.lex, "available", False):
            return candidates
        # query 相邻词拼成的短语（如"岗位"+"工资"→"岗位工资"）——高区分度信号：
        # 精确含完整短语的块该被顶上来（薪档表有"岗位工资"、福利办法没有），破解
        # "大表格块 BM25 长度惩罚 → 基础分低 → 线性覆盖度乘数拉不回"的困局。
        q_tokens = self.lex._tokenize(query)
        phrases = [q_tokens[i] + q_tokens[i + 1] for i in range(len(q_tokens) - 1)]
        for c in candidates:
            body = c.get("full_text") or c.get("text") or c.get("excerpt", "")
            text = " ".join((body, c.get("chapter", ""), c.get("article", "")))
            cov = self.lex.coverage(query, text)
            phrase_cov = (sum(1 for p in phrases if p and p in text) / len(phrases)) if phrases else 0.0
            c["combined_score"] = round(
                c["combined_score"] * (1 + self.beta * cov + self.beta * phrase_cov), 6
            )
        candidates.sort(key=lambda x: x["combined_score"], reverse=True)
        return candidates


def rrf_fuse(
    lexical: List[tuple],
    vector: List[Dict[str, Any]],
    k: int = RRF_K,
) -> Dict[str, Dict[str, Any]]:
    """两路候选按名次做 RRF。返回 {chunk_id: entry}，entry 带各通道原始分。

    lexical: [(chunk_id, raw_bm25_score)]  已按分数降序
    vector:  [{id, similarity, excerpt, meta}]  已按相似度降序
    """
    merged: Dict[str, Dict[str, Any]] = {}

    for rank, item in enumerate(vector):
        cid = item["id"]
        merged[cid] = {
            "rrf": WEIGHT_VECTOR / (k + rank + 1),
            "vector_score": item["similarity"],
            "bm25_score": 0.0,
            "excerpt": item["excerpt"],
            "meta": item["meta"],
        }

    max_lex = lexical[0][1] if lexical else 0.0
    for rank, (cid, raw) in enumerate(lexical):
        if max_lex > 0 and raw < max_lex * REL_LEX_FLOOR:
            break  # 已按分数降序，后面只会更弱
        norm = round(raw / max_lex, 4) if max_lex > 0 else 0.0
        if cid in merged:
            merged[cid]["rrf"] += WEIGHT_LEXICAL / (k + rank + 1)
            merged[cid]["bm25_score"] = norm
        else:
            merged[cid] = {
                "rrf": WEIGHT_LEXICAL / (k + rank + 1),
                "vector_score": 0.0,
                "bm25_score": norm,
                "excerpt": None,  # 词法独有命中，文本由调用方回填
                "meta": None,
            }
    return merged


def search_pipeline(
    query: str,
    top_k: int,
    lexical_index,
    vector_index,
    reranker: Optional[Reranker] = None,
    extra_queries: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """完整三段式检索。返回 UI 契约形状的结果列表（按融合分降序）。

    extra_queries：查询改写（#32）产出的额外检索查询。原查询 + 各改写分别召回，RRF
    分数跨查询**累加**——被多个改写命中的块自然加权，破解"问法不标准命中不到"。精排
    仍用原 query（保持语义锚点）。"""
    recall_n = max(top_k * 3, 10)
    queries = [query] + [q for q in (extra_queries or []) if q and q != query]

    merged: Dict[str, Dict[str, Any]] = {}
    for q in queries:
        vec_hits = [
            h for h in vector_index.search(q, recall_n)
            if h["similarity"] >= MIN_VECTOR_SIM
        ]
        lex_hits = lexical_index.search(q, recall_n)
        sub = rrf_fuse(lex_hits, vec_hits)
        for cid, entry in sub.items():
            if cid in merged:
                merged[cid]["rrf"] += entry["rrf"]
                merged[cid]["vector_score"] = max(merged[cid]["vector_score"], entry["vector_score"])
                merged[cid]["bm25_score"] = max(merged[cid]["bm25_score"], entry["bm25_score"])
                if merged[cid]["excerpt"] is None and entry["excerpt"] is not None:
                    merged[cid]["excerpt"], merged[cid]["meta"] = entry["excerpt"], entry["meta"]
            else:
                merged[cid] = dict(entry)

    if not merged:
        return []

    results = []
    for cid, entry in merged.items():
        excerpt, meta = entry["excerpt"], entry["meta"]
        if excerpt is None:  # 词法独有命中：从向量存储回填文本与元数据
            chunk = vector_index.get_chunk(cid)
            excerpt, meta = chunk["text"], chunk["meta"]
        meta = meta or {}
        full = excerpt or ""
        results.append({
            "source": meta.get("source", ""),
            "folder": meta.get("folder", ""),
            "title": meta.get("title", ""),
            "chapter": meta.get("chapter", ""),
            "article": meta.get("article", ""),
            "text": full,               # 完整 chunk（≈条），供上下文组装注入
            "excerpt": full[:500],      # 截断版，供 UI 列表展示
            "vector_score": entry["vector_score"],
            "bm25_score": entry["bm25_score"],
            "combined_score": round(entry["rrf"], 4),
        })
    results.sort(key=lambda x: x["combined_score"], reverse=True)
    results = results[:max(top_k * 2, top_k)]  # 给精排留余量

    if reranker is not None:
        try:
            results = reranker(query, results)
        except Exception as e:
            logger.warning("reranker failed (%s) — keeping RRF order", e)

    return results[:top_k]


def _estimate_tokens(text: str) -> int:
    """粗略 token 估算（无模型分词器，仅用于 UI"约 N tokens"展示）：
    CJK 字符约 1 token/字，其余按 ~4 字符/token。仅供量级参考。"""
    cjk = sum(1 for ch in text if "一" <= ch <= "鿿")
    other = len(text) - cjk
    return int(cjk + other / 4 + 0.5)


def explain_pipeline(
    query: str,
    top_k: int,
    lexical_index,
    vector_index,
    reranker: Optional[Reranker] = None,
) -> Dict[str, Any]:
    """检索链路可视化（任务 #21）用的"带解释"检索：与 search_pipeline 同样的
    召回→融合→排序逻辑，但额外测量各阶段耗时/条数、回填每条命中的全文与词法
    命中词、标注哪些入选最终上下文，并拼出"发送给大模型的内容"预览。

    只读分析，不参与真实问答；real Q&A 仍走 search_pipeline（本函数与其结果一致性
    由 tests/kb 回归测试钉住，防逻辑漂移）。返回结构是本方法独有契约（比
    search_pipeline 多 full_text/lexical_terms/selected 等字段）。
    """
    recall_n = max(top_k * 3, 10)

    t0 = perf_counter()
    vec_hits = [
        h for h in vector_index.search(query, recall_n)
        if h["similarity"] >= MIN_VECTOR_SIM
    ]
    t1 = perf_counter()
    lex_hits = lexical_index.search(query, recall_n)
    t2 = perf_counter()

    merged = rrf_fuse(lex_hits, vec_hits) if (vec_hits or lex_hits) else {}

    candidates: List[Dict[str, Any]] = []
    for cid, entry in merged.items():
        excerpt, meta = entry["excerpt"], entry["meta"]
        if excerpt is None:  # 词法独有命中：从向量存储回填全文与元数据
            chunk = vector_index.get_chunk(cid)
            excerpt, meta = chunk["text"], chunk["meta"]
        meta = meta or {}
        full_text = excerpt or ""
        candidates.append({
            "source": meta.get("source", ""),
            "folder": meta.get("folder", ""),
            "title": meta.get("title", ""),
            "chapter": meta.get("chapter", ""),
            "article": meta.get("article", ""),
            "excerpt": full_text[:500],
            "full_text": full_text,
            "vector_score": entry["vector_score"],
            "bm25_score": entry["bm25_score"],
            "combined_score": round(entry["rrf"], 4),
            "lexical_terms": (
                lexical_index.matched_terms(query, full_text)
                if getattr(lexical_index, "available", False) else []
            ),
        })
    candidates.sort(key=lambda x: x["combined_score"], reverse=True)
    candidates = candidates[:max(top_k * 2, top_k)]
    if reranker is not None:
        try:
            candidates = reranker(query, candidates)
        except Exception as e:
            logger.warning("reranker failed (%s) — keeping RRF order", e)
    t3 = perf_counter()

    # 入选最终上下文：与 search_pipeline 一致取前 top_k
    selected_n = min(top_k, len(candidates))
    for i, c in enumerate(candidates):
        c["selected"] = i < selected_n

    context_text = "\n\n".join(c["full_text"] for c in candidates[:selected_n])
    ms = lambda a, b: round((b - a) * 1000, 1)

    return {
        "query": query,
        "results": candidates,
        "trace": {
            "stages": [
                {"id": "bm25", "count": len(lex_hits), "ms": ms(t1, t2)},
                {"id": "vector", "count": len(vec_hits), "ms": ms(t0, t1)},
                {"id": "rrf", "count": len(merged), "ms": ms(t2, t3)},
                {"id": "topk", "count": selected_n, "ms": 0.0},
            ],
            "recall_n": recall_n,
            "total_ms": ms(t0, t3),
        },
        "context": {
            "text": context_text,
            "segment_count": selected_n,
            "approx_tokens": _estimate_tokens(context_text),
        },
    }
