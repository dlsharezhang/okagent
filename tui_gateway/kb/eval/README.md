# 知识库评测（KB eval）

两层评测，回归纪律：**任何检索/分块/注入相关改动，先在 golden 补 case，改完跑评测，
指标不得回退。** 命令均在仓库根目录（`hermes-agent/`）执行，`venv/bin/python`。

> **golden 数据不入库**：评测集基于真实语料构造、含内部事实，统一放
> `data/kb-eval/`（已 gitignore）。以下命令中的 `<小库名>` / `<大库名>` 换成
> 你本地知识库的实际名称（本地完整命令备忘见 `data/kb-eval/README.local.md`）。

- `run_eval.py` —— **检索级**（无需联网/密钥）：doc hit@k/MRR + 答案级
  passage_hit@k / context_recall / 展开依赖度。
- `run_gen_eval.py` —— **生成级**（需 provider）：用真实注入让模型作答，判
  answer_accuracy（答案含正确事实）+ 拒答率，区分"检索没给到"vs"给到但没答对"。
- `data/kb-eval/golden.jsonl` —— 小库（fulltext 路由，18 case）。
- `data/kb-eval/golden_zhongzi.jsonl` —— 大库（retrieval 路由，18 case）。
- `data/kb-eval/golden_calc.jsonl` —— 计算/表格专项（8 case）。多为跨表计算（结果不在原文），
  **判分用 `run_gen_eval --judge`**（关键词子串/检索级 context_recall 对计算结果天然失败）。
  用途：数据闸门评估能否取消整库全文注入 fulltext（见 §二·数据闸门）。

每条 case：`{"query", "expected_source"(文档名), "answer_keywords"(答案必含的事实串)}`。

---

## 一、检索级评测（run_eval）

```bash
# 小库——用已建库（HERMES_HOME 指向 dev 数据）
HERMES_HOME=data/okagent-kb-home \
  venv/bin/python -m tui_gateway.kb.eval.run_eval <小库名>

# 大库——用"仅含 PDF 的目录"建临时库（隔离，不动用户数据）
#   先备好 PDF 目录：mkdir -p /tmp/oka_pdfs && cp ~/.okagent/knowledge-bases/<大库名>/docs/*.pdf /tmp/oka_pdfs/
venv/bin/python -m tui_gateway.kb.eval.run_eval --docs-dir /tmp/oka_pdfs \
  --golden data/kb-eval/golden_zhongzi.jsonl <大库名>

# 可选：--force-retrieval（强制小库走检索路由，量化全文展开依赖）
#       --tokenizer bigram（对比分词器）  --top-k 5
```

**指标解读**：
- `hit@k` / `MRR`：正确**文档**是否进前 k（文档级；注意向量通道 HNSW 重建有 ±1 case 噪声，
  以多次稳定值为准）。
- `passage_hit@k`：答案关键词是否在前 k 个**检索 chunk**里（块级精度，与全文展开无关）。
- `context_recall`：答案关键词是否在 `build_kb_context` 的**最终注入上下文**里（整链路是否送到）。
- `展开依赖度` = context_recall − passage_hit@k：答案靠展开补进、不在检索 chunk 的比例
  （越低越说明"不依赖全文展开"）。

---

## 二、生成级评测（run_gen_eval，需 provider）

> 不自动读 app 的 `.env`/`auth.json`（保护密钥）。OpenAI 兼容 `/chat/completions`
> （DeepSeek / OpenAI / Grok 等均可）。**先 `--limit 3` 冒烟省钱。**
>
> **凭据两种来源（推荐 B，key 不进命令/历史）：**
> - A. 环境变量 `OKAGENT_EVAL_BASE_URL` / `OKAGENT_EVAL_API_KEY` / `OKAGENT_EVAL_MODEL`
>   （注意 `KEY=值` 等号两边**不能有空格**）。
> - B. 写一次 `~/.okagent-eval.json`（之后命令里完全不用带凭据）：
>   ```json
>   {"base_url": "https://api.deepseek.com/v1", "api_key": "sk-xxx", "model": "deepseek-chat"}
>   ```
>   然后直接：`venv/bin/python -m tui_gateway.kb.eval.run_gen_eval <小库名> --golden data/kb-eval/golden.jsonl --limit 3`

```bash
# 冒烟（前 3 题）
OKAGENT_EVAL_BASE_URL=https://api.deepseek.com/v1 \
OKAGENT_EVAL_API_KEY=sk-xxx \
OKAGENT_EVAL_MODEL=deepseek-chat \
HERMES_HOME=data/okagent-kb-home \
  venv/bin/python -m tui_gateway.kb.eval.run_gen_eval <小库名> \
    --golden data/kb-eval/golden.jsonl --limit 3

# 全量·小库
OKAGENT_EVAL_BASE_URL=... OKAGENT_EVAL_API_KEY=... OKAGENT_EVAL_MODEL=... \
HERMES_HOME=data/okagent-kb-home \
  venv/bin/python -m tui_gateway.kb.eval.run_gen_eval <小库名> \
    --golden data/kb-eval/golden.jsonl

# 全量·大库（PDF 临时库）
OKAGENT_EVAL_BASE_URL=... OKAGENT_EVAL_API_KEY=... OKAGENT_EVAL_MODEL=... \
  venv/bin/python -m tui_gateway.kb.eval.run_gen_eval <大库名> \
    --golden data/kb-eval/golden_zhongzi.jsonl --docs-dir /tmp/oka_pdfs
```

### 数据闸门：能否取消整库全文注入（fulltext）？（#28）

小库（≤120KB）真实问答走"整库全文注入"、跳过检索。要判断能否改走检索+rerank+命中块，
**不能凭感觉砍**——用计算/表格 golden 对比两种路由的 answer_accuracy（`--force-retrieval`
强制小库也走检索）：

```bash
# A. 当前 fulltext 整库注入（基线）
HERMES_HOME=data/okagent-kb-home \
  venv/bin/python -m tui_gateway.kb.eval.run_gen_eval <小库名> \
    --golden data/kb-eval/golden_calc.jsonl --judge
# B. 强制走检索路由（候选方案）
HERMES_HOME=data/okagent-kb-home \
  venv/bin/python -m tui_gateway.kb.eval.run_gen_eval <小库名> \
    --golden data/kb-eval/golden_calc.jsonl --judge --force-retrieval
```

判据：**仅当 B 的 answer_accuracy 不低于 A**，才考虑降/去 120KB 阈值。
（检索级预判：calc golden 的 context_recall fulltext 62.5% > 强制检索 50%，且表格行检索
召回弱——倾向"保留 fulltext"，待生成级数据最终确认。）

常见 provider：DeepSeek `https://api.deepseek.com/v1` / `deepseek-chat`；
OpenAI `https://api.openai.com/v1` / `gpt-4o-mini`；Grok `https://api.x.ai/v1` / `grok-2`。

**指标解读 / 归因**：
- `answer_accuracy`：模型用我们检索的上下文，**真答对正确事实**的比例（端到端）。
- `refused`：模型称"知识库中没有该信息"。
- 归因：某题 `context_recall` 真但 `answer_accuracy` 假 → **检索给到了、模型没答对**
  （prompt/模型问题）；`refused` 高且对应 `context_recall` 假 → **检索没给到**（回到 rerank/embedding）。

---

## 三、加 case（扩 golden）

1. 从源文档 grep 出**真实事实**（数字/定义/术语），写 `query + expected_source + answer_keywords`。
2. **关键词必须对 reflow 后文本验证为真子串**（碎片 md 会把词切断）——大库验证对
   `extract_pdf(pdf)` 输出、小库对已 reparse 的 md。
3. 关键词取**有区分度**的（"租房补贴">"的/是"），多关键词时全中才算命中。
