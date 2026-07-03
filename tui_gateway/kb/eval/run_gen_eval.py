"""KB 生成级评测 —— 把"检索好不好"升级到"答得对不对"。

对每个 golden case：用 build_kb_context 的**真实注入**让模型作答，再判答案是否
含正确事实（answer_keywords 全中 = answer_accuracy），并识别"拒答"。这是端到端
问答质量度量，补 run_eval（只测检索）的盲区。

用法（不自动读密钥，由你显式传 provider；OpenAI 兼容 /chat/completions）：
    OKAGENT_EVAL_BASE_URL=https://api.deepseek.com/v1 \
    OKAGENT_EVAL_API_KEY=sk-xxx \
    OKAGENT_EVAL_MODEL=deepseek-chat \
    venv/bin/python -m tui_gateway.kb.eval.run_gen_eval \
        --docs-dir <仅含PDF的语料目录> --golden <golden.jsonl> <库名> [--limit N]

或对现有库：HERMES_HOME=... 同上去掉 --docs-dir。
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# 尽量贴近真实问答：build_kb_context 已含权威性规则 + "依据文档"要求，这里
# 只补一个通用 system，user 放注入内容 + 问题。
_SYSTEM = (
    "你是企业知识库助手。只依据用户消息中提供的知识库内容回答；若内容不含答案，"
    "明确说“知识库中当前没有该信息”，不要编造或用常识补全。回答简洁、直接给结论。"
)

_REFUSAL_HINTS = ("没有该信息", "未找到", "知识库中当前没有", "无法回答", "未提供")


def call_llm(base_url: str, api_key: str, model: str, system: str, user: str,
             timeout: int = 90, retries: int = 4) -> str:
    """OpenAI 兼容 /chat/completions（stdlib，无第三方依赖）。
    带重试+指数退避——provider 连续请求时常掐连接（SSL EOF / 429 限流），重试可越过。"""
    body = json.dumps({
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0,
    }).encode("utf-8")
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                base_url.rstrip("/") + "/chat/completions",
                data=body,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.load(resp)
            return data["choices"][0]["message"]["content"]
        except (urllib.error.URLError, OSError, TimeoutError, json.JSONDecodeError) as e:
            last = e
            if attempt < retries - 1:
                time.sleep(1.5 * (2 ** attempt))  # 1.5 / 3 / 6 s
    raise last if last else RuntimeError("call_llm failed")


def _norm(s: str) -> str:
    """归一化：去全部空白——PDF 抽取文本常带空格（"30 元"），模型自然输出无空格
    （"30元"），不归一会假阴性。"""
    return "".join(str(s).split())


def judge(answer: str, keywords) -> bool:
    """答案准确性：期望事实关键词（空白归一后）全部出现在答案里。"""
    if not answer:
        return False
    a = _norm(answer)
    return all(_norm(kw) in a for kw in keywords)


def is_refusal(answer: str) -> bool:
    return any(h in answer for h in _REFUSAL_HINTS)


_JUDGE_SYSTEM = (
    "你是评分员。判断「模型答案」是否**正确回答了问题**。「参考要点」是答案**至少应覆盖**"
    "的关键事实（不是完整答案、也不是上限）：只要答案事实正确、覆盖了这些要点、且不与之"
    "矛盾，就算正确——答案**更详细、补充了其他正确信息、用了同义或不同措辞，都不扣分**。"
    "先输出 YES 或 NO，再用一句话说理由。"
)


def parse_verdict(verdict: str) -> bool:
    """稳健解析评判结论——模型常先讲理由再给 YES/NO，不能只看开头。
    取 YES/NO 谁先出现；无英文则中文否定优先。"""
    if not verdict:
        return False
    head = verdict.strip().splitlines()[0].upper()
    yi, ni = head.find("YES"), head.find("NO")
    if yi != -1 and (ni == -1 or yi < ni):
        return True
    if ni != -1:
        return False
    low = verdict[:50]
    if any(neg in low for neg in ("不正确", "不符合", "不一致", "错误", "否")):
        return False
    return any(pos in low for pos in ("正确", "符合", "一致", "是的", "对的"))


def llm_judge(base_url: str, api_key: str, model: str, query: str, keywords, answer: str):
    """LLM-as-judge：容忍同义/改写/更详细，判答案是否正确。返回 (是否正确, 评判原文)。"""
    user = (
        f"问题：{query}\n"
        f"参考要点（答案至少应覆盖的关键事实）：{'、'.join(keywords)}\n"
        f"模型答案：{answer}\n\n该答案是否正确回答了问题、且覆盖了参考要点？"
    )
    verdict = call_llm(base_url, api_key, model, _JUDGE_SYSTEM, user).strip()
    return parse_verdict(verdict), verdict


def run(kb_name, golden_path, base_url, api_key, model, docs_dir=None, limit=0,
        use_judge=False, force_retrieval=False):
    import tui_gateway.kb.engine as engine_mod
    from tui_gateway.kb.engine import build_kb_context

    if force_retrieval:
        # 强制小库也走检索+rerank+命中块（平时 ≤120KB 整库全文注入、跳过检索）。
        # 用于数据闸门：对比"全文注入" vs "检索路由"下的 answer_accuracy，
        # 量化能否取消 fulltext（见 #28）。
        engine_mod.FULLTEXT_BUDGET_BYTES = 0

    if docs_dir is not None:
        import tempfile
        os.environ["HERMES_HOME"] = tempfile.mkdtemp(prefix="kb-geneval-")
        from tui_gateway.kb import get_manager
        kb = get_manager().create_kb(kb_name, description="gen-eval fixture")
        for f in sorted(Path(docs_dir).iterdir()):
            if f.is_file() and f.suffix.lower() in (".md", ".pdf", ".docx", ".doc"):
                r = kb.add_document(str(f))
                if r.get("status") != "ok":
                    print(f"语料导入失败 {f.name}: {r.get('message')}")
                    return 2

    cases = [json.loads(l) for l in Path(golden_path).read_text(encoding="utf-8").splitlines() if l.strip()]
    if limit:
        cases = cases[:limit]

    correct = refused = errored = 0
    fails = []
    for i, c in enumerate(cases):
        if i:
            time.sleep(0.6)  # 请求间隔，避免连续打满触发 provider 限流
        ctx = build_kb_context(kb_name, c["query"]) or "（知识库未检索到相关内容）"
        user = f"{ctx}\n\n用户问题：{c['query']}"
        try:
            ans = call_llm(base_url, api_key, model, _SYSTEM, user)
        except (urllib.error.URLError, KeyError, TimeoutError, OSError) as e:
            errored += 1
            fails.append((c["query"], f"[调用失败] {e}"))
            continue
        verdict = ""
        try:
            if use_judge:
                ok, verdict = llm_judge(base_url, api_key, model, c["query"], c["answer_keywords"], ans)
            else:
                ok = judge(ans, c["answer_keywords"])
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            errored += 1
            fails.append((c["query"], f"[评判失败] {e}"))
            continue
        if ok:
            correct += 1
        else:
            if is_refusal(ans):
                refused += 1
            tail = f"  ｜判定：{verdict.replace(chr(10), ' ')[:50]}" if verdict else ""
            fails.append((c["query"], ans.strip().replace("\n", " ")[:100] + tail))

    n = len(cases)
    judge_label = "LLM 评判" if use_judge else "关键词子串"
    route_label = "强制检索路由" if force_retrieval else "实际路由"
    print(f"KB: {kb_name}  cases: {n}  model: {model}  判分: {judge_label}  路由: {route_label}")
    print(f"  answer_accuracy: {correct}/{n} = {correct / n:.2%}  （答案正确）")
    print(f"  refused:         {refused}/{n}  （模型称知识库无此信息）")
    if errored:
        print(f"  errored:         {errored}/{n}  （API 调用失败）")
    if fails:
        print("\n未答对/异常：")
        for q, got in fails:
            print(f"  Q: {q}\n     A: {got}")
    return 0 if correct == n else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("kb_name")
    ap.add_argument("--golden", type=Path, required=True)
    ap.add_argument("--docs-dir", type=Path, help="用仅含 PDF 的目录建临时库")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 个 case（省钱冒烟）")
    ap.add_argument("--provider-file", type=Path,
                    help="provider 凭据 JSON（默认 ~/.okagent-eval.json）：{base_url, api_key, model}")
    ap.add_argument("--judge", action="store_true",
                    help="用 LLM 评判答案对错（容忍同义/改写，比关键词子串准；每题多一次调用）")
    ap.add_argument("--force-retrieval", action="store_true",
                    help="强制小库走检索+rerank+命中块（绕过整库全文注入），数据闸门对比用（#28）")
    args = ap.parse_args()

    # provider 凭据来源（优先级）：① 环境变量 OKAGENT_EVAL_*；
    # ② provider 文件（--provider-file 或默认 ~/.okagent-eval.json），JSON：
    #    {"base_url": "...", "api_key": "...", "model": "..."}
    # 设一次文件，以后命令里不用再贴 key（也不进 shell 历史）。不自动读 app 的 .env/auth.json。
    base_url = os.environ.get("OKAGENT_EVAL_BASE_URL")
    api_key = os.environ.get("OKAGENT_EVAL_API_KEY")
    model = os.environ.get("OKAGENT_EVAL_MODEL")
    if not (base_url and api_key and model):
        pf = args.provider_file or (Path.home() / ".okagent-eval.json")
        if Path(pf).exists():
            try:
                cfg = json.loads(Path(pf).read_text(encoding="utf-8"))
                base_url = base_url or cfg.get("base_url")
                api_key = api_key or cfg.get("api_key")
                model = model or cfg.get("model")
            except (json.JSONDecodeError, OSError) as e:
                print(f"provider 文件解析失败 {pf}: {e}", file=sys.stderr)
                sys.exit(3)
    if not (base_url and api_key and model):
        print(
            "缺少 provider 配置。二选一（不自动读 app 的 .env/auth.json，保护密钥）：\n"
            "  A. 设环境变量 OKAGENT_EVAL_BASE_URL / OKAGENT_EVAL_API_KEY / OKAGENT_EVAL_MODEL；\n"
            "  B. 写一次 ~/.okagent-eval.json（key 不进命令/历史）：\n"
            '     {\"base_url\": \"https://api.deepseek.com/v1\", \"api_key\": \"sk-xxx\", \"model\": \"deepseek-chat\"}',
            file=sys.stderr,
        )
        sys.exit(3)

    sys.exit(run(args.kb_name, args.golden, base_url, api_key, model, args.docs_dir,
                 args.limit, args.judge, args.force_retrieval))


if __name__ == "__main__":
    main()
