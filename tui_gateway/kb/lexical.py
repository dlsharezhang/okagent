"""KB 精确层 — 分词器与 BM25 词法索引（可替换部件）。

分词器以名字注册，所用名字会写入 docs_meta.json 的 index_config；
换分词器 = 索引自动失效重建，无需手工迁移。

默认 jieba（搜索模式），缺失时自动降级为 CJK 字符 bigram——bigram 召回
略糙但零依赖，保证词法通道永远不会像旧版那样整串中文当单 token 而失效。
"""
import logging
import re
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

_CJK_RUN = re.compile(r"^[一-鿿]+$")
_CLEAN = re.compile(r"[^a-z0-9一-鿿]+")


def _bigram_cjk(run: str) -> List[str]:
    if len(run) == 1:
        return [run]
    return [run[i:i + 2] for i in range(len(run) - 1)]


def _split_cjk_latin(text: str) -> str:
    """中英文/数字边界插空格——否则"P7职级"这类混合串会当成一个 token 不切分，
    P7/M7 等职级查询检索失效（实测召回大头）。"""
    text = re.sub(r"([a-z0-9])([一-鿿])", r"\1 \2", text)
    return re.sub(r"([一-鿿])([a-z0-9])", r"\1 \2", text)


def tokenize_bigram(text: str) -> List[str]:
    """零依赖兜底：英文/数字按词，中文连续串切 bigram。"""
    text = _split_cjk_latin(_CLEAN.sub(" ", text.lower()))
    result: List[str] = []
    for t in text.split():
        if _CJK_RUN.match(t):
            result.extend(_bigram_cjk(t))
        elif len(t) > 1:
            result.append(t)
    return result


def tokenize_jieba(text: str) -> List[str]:
    import jieba
    text = _split_cjk_latin(_CLEAN.sub(" ", text.lower()))
    result: List[str] = []
    for t in text.split():
        if _CJK_RUN.match(t):
            result.extend(w for w in jieba.cut_for_search(t) if w.strip())
        elif len(t) > 1:
            result.append(t)
    return result


_TOKENIZERS: Dict[str, Callable[[str], List[str]]] = {
    "jieba": tokenize_jieba,
    "bigram": tokenize_bigram,
}


def resolve_tokenizer(preferred: str = "jieba") -> tuple:
    """Return (name, fn)，preferred 不可用时降级 bigram 并告警。"""
    if preferred == "jieba":
        try:
            import jieba  # noqa: F401
            return "jieba", tokenize_jieba
        except ImportError:
            logger.warning("jieba unavailable — falling back to bigram tokenizer")
            return "bigram", tokenize_bigram
    fn = _TOKENIZERS.get(preferred)
    if fn is None:
        logger.warning("unknown tokenizer %r — falling back to bigram", preferred)
        return "bigram", tokenize_bigram
    return preferred, fn


class LexicalIndex:
    """BM25 词法索引。构建失败时 available=False，检索自动降级纯向量。"""

    def __init__(self, tokenizer_name: str = "jieba"):
        self.tokenizer_name, self._tokenize = resolve_tokenizer(tokenizer_name)
        self._bm25: Any = None
        self._chunk_ids: List[str] = []

    @property
    def available(self) -> bool:
        return self._bm25 is not None

    def build(self, chunks: List[str], chunk_ids: List[str]) -> None:
        self._bm25 = None
        self._chunk_ids = list(chunk_ids)
        if not chunks:
            return
        try:
            from rank_bm25 import BM25Okapi
            self._bm25 = BM25Okapi([self._tokenize(c) for c in chunks])
        except ImportError:
            logger.warning("rank_bm25 unavailable — lexical channel disabled")
        except Exception as e:
            logger.warning("BM25 build failed (%s) — lexical channel disabled", e)

    def coverage(self, query: str, text: str) -> float:
        """查询词覆盖度 [0,1]，rerank 用。BM25 可用时按 IDF 加权——覆盖到"罕见/
        区分性强"的查询词比覆盖常见词更值钱（"租房补贴"比"的""是"重要）。
        BM25 不可用则退化为不重复词占比。"""
        q = list(dict.fromkeys(self._tokenize(query)))
        if not q:
            return 0.0
        text_set = set(self._tokenize(text))
        if self._bm25 is not None:
            # +eps：未登录查询词（不在语料）仍计微小权重，不至于完全不算
            w = {t: max(self._bm25.idf.get(t, 0.0), 0.0) + 0.05 for t in q}
            total = sum(w.values())
            present = sum(wt for t, wt in w.items() if t in text_set)
            return present / total if total > 0 else 0.0
        present = sum(1 for t in q if t in text_set)
        return present / len(q)

    def matched_terms(self, query: str, text: str) -> List[str]:
        """检索链路可视化用：查询分词中真正出现在该 chunk 文本里的词（按查询
        顺序去重）。词法命中是"有词可指"的（与向量语义不同），故可如实展示。"""
        chunk_tokens = set(self._tokenize(text))
        seen: set = set()
        terms: List[str] = []
        for tok in self._tokenize(query):
            if tok in chunk_tokens and tok not in seen:
                seen.add(tok)
                terms.append(tok)
        return terms

    def search(self, query: str, top_n: int) -> List[tuple]:
        """Return [(chunk_id, raw_score)]，按分数降序，只含正分命中。"""
        if self._bm25 is None:
            return []
        scores = self._bm25.get_scores(self._tokenize(query))
        order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
        out = []
        for idx in order[:top_n]:
            if scores[idx] <= 0 or idx >= len(self._chunk_ids):
                continue
            out.append((self._chunk_ids[idx], float(scores[idx])))
        return out
