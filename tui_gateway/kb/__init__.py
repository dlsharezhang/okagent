"""Ok Agent 知识库子系统（非上游）。

模块边界：
  schema    磁盘数据契约（版本化、原子写）
  store     文档存储 — docs/ 为唯一事实源，索引永远可由其重建
  lexical   精确层（分词器 + BM25，可替换）
  vector    语义层（ChromaDB，embedding 可替换）
  pipeline  召回 → RRF 融合 → 精排 hook
  engine    生命周期编排 + KBManager + build_kb_context
  eval/     黄金集与检索质量回归（recall@k / MRR）

对外只暴露下面四个名字；网关与 RPC 层不应 import 内部模块。
"""
from tui_gateway.kb.engine import (  # noqa: F401
    build_kb_context,
    build_kb_miss_context,
    get_manager,
    kb_index_root,
)
from tui_gateway.kb.schema import validate_kb_name  # noqa: F401

__all__ = [
    "build_kb_context",
    "build_kb_miss_context",
    "get_manager",
    "kb_index_root",
    "validate_kb_name",
]
