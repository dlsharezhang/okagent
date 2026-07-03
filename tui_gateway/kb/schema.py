"""KB 数据契约层 — 磁盘格式的唯一定义处。

设计原则：
  - ``docs/`` 目录是唯一事实源；kb.yaml / docs_meta.json / chroma 索引都是
    派生数据，损坏或版本不匹配时的统一答案是"从 docs/ 重建"，而不是迁移。
  - 所有写入走原子写（临时文件 + os.replace），杜绝写一半损坏。
  - meta 中记录 schema 版本与索引部件配置（分词器、embedding），任一变化
    都会使索引失效并触发重建——换部件不需要手工清数据。
"""
import json
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

#: 磁盘格式版本。改变 docs_meta.json / kb.yaml 结构时 +1，旧版本一律重建。
SCHEMA_VERSION = 1

_NAME_RE = re.compile(r"^[^/\\\0]{1,100}$")


def validate_kb_name(name: str) -> Optional[str]:
    """Return an error string if *name* is not a safe KB directory name."""
    if not isinstance(name, str) or not name.strip():
        return "知识库名称不能为空"
    name = name.strip()
    if name in (".", "..") or not _NAME_RE.match(name) or ".." in name:
        return "知识库名称包含非法字符"
    return None


def atomic_write_text(path: Path, content: str) -> None:
    """原子写文本：同目录临时文件 + os.replace，崩溃不会留下半个文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ── kb.yaml ──────────────────────────────────────────────────────────────────

def load_config(config_path: Path, name: str) -> Dict[str, Any]:
    if not config_path.exists():
        return {"name": name, "description": "", "created_at": ""}
    try:
        import yaml
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
        cfg["name"] = name
        return cfg
    except Exception as e:
        logger.warning("Failed to load config for %s: %s", name, e)
        return {"name": name, "description": "", "created_at": ""}


def save_config(config_path: Path, name: str, description: str = "") -> None:
    import yaml
    from datetime import datetime

    cfg = {
        "schema_version": SCHEMA_VERSION,
        "name": name,
        "description": description,
        "created_at": "",
    }
    if config_path.exists():
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                existing = yaml.safe_load(f) or {}
            if existing.get("created_at"):
                cfg["created_at"] = existing["created_at"]
            # 保留扩展元数据（doc_notes 等）——save 不应丢失未知字段
            for k, v in existing.items():
                if k not in cfg:
                    cfg[k] = v
        except Exception as e:
            logger.warning("Unreadable kb.yaml for %s, recreating: %s", name, e)
    if not cfg["created_at"]:
        cfg["created_at"] = datetime.now().isoformat()
    atomic_write_text(config_path, yaml.dump(cfg, allow_unicode=True))


# ── docs_meta.json ───────────────────────────────────────────────────────────

def save_meta(
    meta_path: Path,
    doc_list: List[Dict[str, Any]],
    chunk_ids: List[str],
    index_config: Dict[str, str],
) -> None:
    meta = {
        "schema_version": SCHEMA_VERSION,
        "index_config": dict(index_config),
        "documents": doc_list,
        "doc_ids": [d["id"] for d in doc_list],
        "chunk_ids": chunk_ids,
    }
    atomic_write_text(meta_path, json.dumps(meta, ensure_ascii=False, indent=2))


def load_meta(meta_path: Path, index_config: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """读取 meta；schema 版本或索引部件配置不匹配时返回 None（→ 重建）。"""
    if not meta_path.exists():
        return None
    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
    except Exception as e:
        logger.warning("Corrupt docs_meta.json at %s (%s) — will rebuild", meta_path, e)
        return None
    if meta.get("schema_version") != SCHEMA_VERSION:
        logger.info(
            "docs_meta schema %s != %s at %s — will rebuild",
            meta.get("schema_version"), SCHEMA_VERSION, meta_path,
        )
        return None
    if meta.get("index_config") != index_config:
        logger.info(
            "index_config changed (%s -> %s) at %s — will rebuild",
            meta.get("index_config"), index_config, meta_path,
        )
        return None
    return meta


def meta_chunk_count(meta_path: Path) -> int:
    """Indexed chunk count straight from docs_meta.json — never loads chroma."""
    if not meta_path.exists():
        return 0
    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            return len(json.load(f).get("chunk_ids", []))
    except Exception:
        return 0
