"""KB 检索质量回归 — 黄金集跑 hit@k 与 MRR。

用法（仓库根目录）：
    # 推荐：用固定语料建临时库跑回归——基线不随用户实时数据漂移
    venv/bin/python -m tui_gateway.kb.eval.run_eval --docs-dir <语料目录> 任意库名
    # 或对用户现有库实测（注意：用户增删过文档会改变可命中上限）
    HERMES_HOME=data/okagent-kb-home venv/bin/python -m tui_gateway.kb.eval.run_eval <库名>
    # 可选：--golden 自定义集 --top-k 5 --tokenizer bigram（对比分词器）

工程纪律：任何检索相关改动，先在 golden 集补 case，改完用 --docs-dir
固定语料跑本脚本，hit@k / MRR 不得低于改动前。判定按文档级 source 匹配。

golden 集基于真实语料构造、含内部事实，不入库——统一放 data/kb-eval/（gitignore）。
"""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

GOLDEN_DEFAULT = Path(__file__).resolve().parents[3] / "data" / "kb-eval" / "golden.jsonl"


def load_golden(path: Path):
    cases = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            cases.append(json.loads(line))
    return cases


def run(
    kb_name: str,
    golden: Path,
    top_k: int,
    tokenizer: str | None,
    docs_dir: Path | None = None,
    force_retrieval: bool = False,
) -> int:
    if tokenizer:
        import tui_gateway.kb.lexical as lexical_mod
        orig = lexical_mod.LexicalIndex.__init__
        lexical_mod.LexicalIndex.__init__ = (
            lambda self, tokenizer_name=tokenizer: orig(self, tokenizer_name)
        )

    if docs_dir is not None:
        # 固定语料 → 一次性临时 HERMES_HOME，回归基线与用户数据解耦
        tmp_home = tempfile.mkdtemp(prefix="kb-eval-")
        os.environ["HERMES_HOME"] = tmp_home
        from tui_gateway.kb import get_manager
        kb = get_manager().create_kb(kb_name, description="eval fixture")
        for f in sorted(Path(docs_dir).iterdir()):
            if f.is_file() and f.suffix.lower() in (".md", ".pdf", ".docx", ".doc"):
                result = kb.add_document(str(f))
                if result.get("status") != "ok":
                    print(f"语料导入失败: {f.name}: {result.get('message')}")
                    return 2
    else:
        from tui_gateway.kb import get_manager
        kb = get_manager().get_kb(kb_name)

    import tui_gateway.kb.engine as engine_mod
    from tui_gateway.kb.engine import build_kb_context

    if force_retrieval:
        # 强制走检索路由（小库平时整库注入，不经检索筛选）——用于量化"全文展开"
        # 对回答完整度的贡献，即过度依赖程度。
        engine_mod.FULLTEXT_BUDGET_BYTES = 0

    cases = load_golden(golden)
    hits_at = {1: 0, 3: 0, top_k: 0}
    mrr_total = 0.0
    failures = []

    # 答案级指标（基于 golden 的 answer_keywords）：
    #   passage_hit@k —— 答案关键词是否出现在"前 k 个检索到的 chunk"里（块级精度，
    #     反映精准 chunk 自己够不够，与全文展开无关）；
    #   context_recall —— 答案关键词是否出现在 build_kb_context 的最终注入上下文里
    #     （整条流水线是否真把答案送到模型面前）；
    #   两者之差 = "展开依赖度"：答案不在检索 chunk、却靠全文/整库展开补进上下文的比例。
    passage_at = {1: 0, top_k: 0}
    ctx_recall = 0
    kw_cases = 0

    def has_all(text: str, kws) -> bool:
        return all(kw in text for kw in kws)

    for case in cases:
        results = kb.search(case["query"], top_k=top_k)
        sources = [r.get("source", "") for r in results]
        try:
            rank = sources.index(case["expected_source"]) + 1
        except ValueError:
            rank = 0
        if rank:
            mrr_total += 1.0 / rank
            for k in hits_at:
                if rank <= k:
                    hits_at[k] += 1
        else:
            failures.append((case["query"], sources[:3]))

        kws = case.get("answer_keywords")
        if kws:
            kw_cases += 1
            chunk_texts = [
                c.get("full_text", "")
                for c in kb.explain_search(case["query"], top_k=top_k).get("results", [])
            ]
            for k in passage_at:
                if any(has_all(t, kws) for t in chunk_texts[:k]):
                    passage_at[k] += 1
            ctx = build_kb_context(kb_name, case["query"], top_k=top_k) or ""
            if has_all(ctx, kws):
                ctx_recall += 1

    n = len(cases)
    print(f"KB: {kb_name}  cases: {n}  tokenizer: {kb.lexical.tokenizer_name}")
    print("  ── 文档级（检索路由对不对）──")
    for k in sorted(hits_at):
        print(f"  hit@{k}: {hits_at[k]}/{n} = {hits_at[k] / n:.2%}")
    print(f"  MRR:   {mrr_total / n:.4f}")
    if kw_cases:
        route = "强制检索路由" if force_retrieval else "实际路由"
        print(f"  ── 答案级（answer_keywords，{kw_cases} case，{route}）──")
        for k in sorted(passage_at):
            print(f"  passage_hit@{k}: {passage_at[k]}/{kw_cases} = {passage_at[k] / kw_cases:.2%}")
        print(f"  context_recall: {ctx_recall}/{kw_cases} = {ctx_recall / kw_cases:.2%}")
        gap = ctx_recall - passage_at[top_k]
        print(f"  → 展开依赖度（答案靠展开补进、不在检索 chunk）: {gap}/{kw_cases} = {gap / kw_cases:.2%}")
    if failures:
        print("\n文档级未命中：")
        for q, got in failures:
            print(f"  Q: {q}\n     got: {got}")
    return 0 if not failures else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("kb_name")
    ap.add_argument("--golden", type=Path, default=GOLDEN_DEFAULT)
    ap.add_argument("--top-k", type=int, default=5)
    ap.add_argument("--tokenizer", help="覆盖分词器做 A/B（如 bigram）")
    ap.add_argument("--docs-dir", type=Path, help="用该目录语料建临时库跑回归（推荐）")
    ap.add_argument("--force-retrieval", action="store_true",
                    help="强制走检索路由（小库平时整库注入）——量化全文展开依赖度")
    args = ap.parse_args()
    sys.exit(run(args.kb_name, args.golden, args.top_k, args.tokenizer,
                 args.docs_dir, args.force_retrieval))


if __name__ == "__main__":
    main()
