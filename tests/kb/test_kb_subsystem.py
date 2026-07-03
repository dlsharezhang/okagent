"""Ok Agent 知识库子系统单元测试（非上游）。

覆盖数据契约（原子写/版本失配重建）、分词器、RRF 融合、降级链，
以及 KnowledgeBase 端到端（建库→入文档→检索→全文路由→删除）。
"""
import json
import threading
from pathlib import Path

import pytest

from tui_gateway.kb import schema
from tui_gateway.kb.engine import chunk_text
from tui_gateway.kb.lexical import LexicalIndex, tokenize_bigram, resolve_tokenizer
from tui_gateway.kb.pipeline import explain_pipeline, rrf_fuse, search_pipeline, MIN_VECTOR_SIM


# ── schema ───────────────────────────────────────────────────────────────────

def test_atomic_write_creates_parent_and_content(tmp_path):
    p = tmp_path / "a" / "b" / "f.txt"
    schema.atomic_write_text(p, "你好")
    assert p.read_text(encoding="utf-8") == "你好"
    leftovers = [f for f in p.parent.iterdir() if f.name.startswith(".f.txt.")]
    assert leftovers == []


def test_meta_roundtrip_and_contract_mismatch(tmp_path):
    meta_path = tmp_path / "docs_meta.json"
    cfg = {"tokenizer": "jieba", "embedding": "e1", "chunk_max_chars": "800"}
    docs = [{"id": "a.md", "title": "a", "folder": "", "path": "a.md", "content": "x"}]
    schema.save_meta(meta_path, docs, ["a.md#chunk0"], cfg)

    loaded = schema.load_meta(meta_path, cfg)
    assert loaded is not None
    assert loaded["doc_ids"] == ["a.md"]
    assert schema.meta_chunk_count(meta_path) == 1

    # 部件配置变化 → 契约失配 → None（触发重建）
    assert schema.load_meta(meta_path, {**cfg, "tokenizer": "bigram"}) is None

    # schema 版本失配 → None
    raw = json.loads(meta_path.read_text(encoding="utf-8"))
    raw["schema_version"] = 999
    meta_path.write_text(json.dumps(raw), encoding="utf-8")
    assert schema.load_meta(meta_path, cfg) is None

    # 损坏 JSON → None，不抛异常
    meta_path.write_text("{broken", encoding="utf-8")
    assert schema.load_meta(meta_path, cfg) is None
    assert schema.meta_chunk_count(meta_path) == 0


def test_validate_kb_name():
    assert schema.validate_kb_name("正常库名") is None
    for bad in ("", "  ", "a/b", "a\\b", "..", "x" * 101):
        assert schema.validate_kb_name(bad) is not None


# ── lexical ──────────────────────────────────────────────────────────────────

def test_bigram_tokenizer_splits_cjk_runs():
    toks = tokenize_bigram("员工年假申请流程 salary2024")
    assert "员工" in toks and "年假" in toks  # 不再整串单 token
    assert "salary2024" in toks


def test_jieba_tokenizer_resolves_with_fallback():
    name, fn = resolve_tokenizer("jieba")
    assert name in ("jieba", "bigram")
    toks = fn("员工薪酬管理办法")
    assert any("薪酬" in t for t in toks)


def test_lexical_index_search_chinese():
    idx = LexicalIndex()
    chunks = ["员工年假为每年十天", "薪酬由基本工资和绩效构成", "办公室设备管理规定"]
    idx.build(chunks, ["c0", "c1", "c2"])
    assert idx.available
    hits = idx.search("年假有几天", top_n=3)
    assert hits and hits[0][0] == "c0"  # 旧版整串 token 化时此查询零命中
    hits2 = idx.search("工资构成", top_n=3)
    assert hits2 and hits2[0][0] == "c1"


# ── pipeline ─────────────────────────────────────────────────────────────────

class _FakeVector:
    def __init__(self, hits):
        self._hits = hits

    def search(self, query, top_n):
        return self._hits[:top_n]

    def get_chunk(self, cid):
        return {"text": f"text-{cid}", "meta": {"source": f"{cid}.md", "folder": "", "title": cid}}


class _FakeLexical:
    def __init__(self, hits):
        self._hits = hits

    def search(self, query, top_n):
        return self._hits[:top_n]


def _vec_hit(cid, sim):
    return {"id": cid, "similarity": sim, "excerpt": f"v-{cid}",
            "meta": {"source": f"{cid}.md", "folder": "", "title": cid}}


def test_rrf_fuse_double_channel_wins():
    # c1 在两路都上榜，RRF 应排第一；旧版分数相加会被 c2 的归一化满分干扰
    merged = rrf_fuse([("c1", 5.0), ("c2", 4.9)], [_vec_hit("c1", 0.5), _vec_hit("c3", 0.49)])
    assert max(merged, key=lambda c: merged[c]["rrf"]) == "c1"
    assert merged["c1"]["bm25_score"] == 1.0 and merged["c1"]["vector_score"] == 0.5


def test_pipeline_vector_noise_gate_and_degradation():
    # 向量低于阈值的命中被丢弃；纯词法降级仍可用
    vec = _FakeVector([_vec_hit("junk", MIN_VECTOR_SIM - 0.01)])
    lex = _FakeLexical([("c9", 3.0)])
    results = search_pipeline("q", 5, lex, vec)
    assert [r["source"] for r in results] == ["c9.md"]
    assert results[0]["excerpt"] == "text-c9"  # 词法独有命中回填文本

    # 两路全空 → []
    assert search_pipeline("q", 5, _FakeLexical([]), _FakeVector([])) == []


def test_pipeline_result_shape_matches_ui_contract():
    results = search_pipeline("q", 5, _FakeLexical([("c1", 2.0)]), _FakeVector([_vec_hit("c1", 0.6)]))
    assert set(results[0]) == {
        "source", "folder", "title", "chapter", "article", "text", "excerpt",
        "vector_score", "bm25_score", "combined_score",
    }


def test_chunk_document_attaches_chapter_path_and_prefix():
    from tui_gateway.kb.engine import chunk_document

    content = (
        "第五章 休假管理\n\n"
        "第二十二条 甲规定内容。\n\n"
        "第二十三条 乙规定内容。"
    )
    # 小 max 强制每段独立成块，便于校验章/条归属
    cks = chunk_document(content, title="员工手册", max_chars=12)
    assert all(c["chapter"].startswith("第五章") for c in cks)  # 章下沉到每块
    arts = [c["article"] for c in cks if c["article"]]
    assert "第二十二条" in arts and "第二十三条" in arts  # 条号抽出
    # 以条开头的块：词法索引文本带"《文档》章节"前缀，原文 text 保持干净
    art_chunk = next(c for c in cks if c["article"] == "第二十二条")
    assert art_chunk["indexed_text"].startswith("员工手册 第五章")
    assert "员工手册" not in art_chunk["text"]


def test_reflow_merges_wrapped_fragments():
    # PDF 硬换行碎片应合并回完整"条"，结构标记处才断段
    from tui_gateway.kb.store import _reflow_blocks

    blocks = [
        "第一条 为完善公司",
        "（以下",
        "简称公司）的管理，制定本办法。",
        "第二条 本办法适用于全体员工。",
    ]
    paras = _reflow_blocks(blocks)
    assert len(paras) == 2  # 两条，各自完整
    assert paras[0] == "第一条 为完善公司（以下简称公司）的管理，制定本办法。"
    assert paras[1].startswith("第二条")


def test_chunk_text_packs_paragraphs_and_splits_long_at_sentences():
    # 短段按段落打包；断点落在段落边界
    text = "第一条 " + "甲" * 80 + "。\n\n第二条 " + "乙" * 80 + "。"
    chunks = chunk_text(text, max_chars=1200)
    assert len(chunks) == 1 and "第一条" in chunks[0] and "第二条" in chunks[0]

    # 超长单段按句子切，不切到半句（每块以句末标点收尾、不超上限）
    long_para = "".join(f"这是第{i}款的具体内容规定。" for i in range(150))
    chunks2 = chunk_text(long_para, max_chars=300)
    assert len(chunks2) > 1
    assert all(len(c) <= 300 for c in chunks2)
    assert all(c.endswith("。") for c in chunks2)  # 无半句截断


def test_lexical_matched_terms_are_real():
    # 命中词只返回"查询分词中真正出现在 chunk 里的词"，按查询顺序去重
    idx = LexicalIndex("bigram")
    idx.build(["年休假满十年享十五天", "请假需提前申请"], ["c0", "c1"])
    terms = idx.matched_terms("年休假怎么算", "年休假满十年享十五天")
    assert "年休" in terms and "休假" in terms  # bigram 切出的命中
    assert all(t in "年休假怎么算" for t in terms)  # 不会凭空多词
    assert idx.matched_terms("年休假", "请假需提前申请") == []  # 无交集则为空


def test_gen_eval_judge_and_refusal():
    from tui_gateway.kb.eval.run_gen_eval import is_refusal, judge

    assert judge("产假为15天，难产增加15天", ["产假", "15天"]) is True
    assert judge("不清楚", ["产假", "15天"]) is False
    assert judge("", ["产假"]) is False
    # 空白归一：关键词带空格（PDF 抽取）、模型输出无空格，仍应判对
    assert judge("用餐补助30元/天", ["30 元"]) is True

    # LLM 评判结论解析：模型常先讲理由再给 YES/NO，不能只看开头
    from tui_gateway.kb.eval.run_gen_eval import parse_verdict

    assert parse_verdict("YES，答案正确") is True
    assert parse_verdict("答案完全正确，YES") is True  # 先理由后 YES（曾误判为 NO）
    assert parse_verdict("NO，答案缺少关键信息") is False
    assert parse_verdict("该答案不正确") is False
    assert parse_verdict("答案正确且与参考一致") is True
    assert is_refusal("知识库中当前没有该信息") is True
    assert is_refusal("产假15天") is False


def test_golden_files_wellformed_and_force_retrieval_flag():
    # golden 三件套字段齐全、非空；run_gen_eval 必须保留 force_retrieval 开关（#28 数据闸门）
    # golden 数据含内部语料事实，不入库——放 data/kb-eval/（gitignore）；缺失时跳过数据校验
    import inspect
    import json
    from pathlib import Path
    from tui_gateway.kb.eval import run_gen_eval

    assert "force_retrieval" in inspect.signature(run_gen_eval.run).parameters

    golden_dir = Path(run_gen_eval.__file__).resolve().parents[3] / "data" / "kb-eval"
    if not golden_dir.is_dir():
        pytest.skip("data/kb-eval 不存在（golden 数据不随仓库分发）")
    for name in ("golden.jsonl", "golden_zhongzi.jsonl", "golden_calc.jsonl", "golden_recall.jsonl"):
        cases = [json.loads(l) for l in (golden_dir / name).read_text(encoding="utf-8").splitlines() if l.strip()]
        assert cases, f"{name} 不应为空"
        for c in cases:
            assert {"query", "expected_source", "answer_keywords"} <= set(c), f"{name} 字段缺失: {c}"
            assert c["answer_keywords"], f"{name} answer_keywords 不应为空: {c['query']}"


def test_reranker_phrase_boost():
    # 短语加成（召回提升 #25）：含完整查询短语的块顶过只覆盖单词的高分短块
    from tui_gateway.kb.lexical import LexicalIndex
    from tui_gateway.kb.pipeline import LexicalReranker

    idx = LexicalIndex()  # jieba
    idx.build(["P7职级交通费据实报销不超过700元", "P7职级岗位工资第一档5700元"], ["c0", "c1"])
    rr = LexicalReranker(idx, beta=3.0)
    # c0 短块基础分更高（长度惩罚少），但 c1 含完整短语"岗位工资"
    cands = [
        {"combined_score": 0.020, "full_text": "P7职级交通费据实报销不超过700元", "chapter": "", "article": ""},
        {"combined_score": 0.015, "full_text": "P7职级岗位工资第一档5700元", "chapter": "", "article": ""},
    ]
    out = rr("P7职级岗位工资是多少", cands)
    assert "岗位工资" in out[0]["full_text"]  # 含完整短语的块被短语加成顶到第一


def test_lexical_coverage_and_reranker():
    from tui_gateway.kb.pipeline import LexicalReranker

    idx = LexicalIndex("bigram")
    idx.build(["年休假满十年享十五天", "报销流程说明"], ["c0", "c1"])
    assert idx.coverage("年休假", "年休假满十年") == 1.0
    assert idx.coverage("年休假", "报销流程") == 0.0

    # RRF 同分时，覆盖查询词更多的候选被 reranker 顶到第一
    rr = LexicalReranker(idx, beta=3.0)
    cands = [
        {"combined_score": 0.5, "excerpt": "报销流程说明", "chapter": "", "article": ""},
        {"combined_score": 0.5, "excerpt": "年休假满十年享十五天", "chapter": "", "article": ""},
    ]
    out = rr("年休假多少天", cands)
    assert "年休假" in out[0]["excerpt"]


def test_explain_pipeline_trace_and_consistency():
    # explain 的"入选"结果必须与真实问答路径 search_pipeline 完全一致（防漂移）
    lex = _FakeLexical([("c1", 5.0), ("c2", 4.0)])
    vec = _FakeVector([_vec_hit("c1", 0.6), _vec_hit("c3", 0.4)])
    payload = explain_pipeline("q", 2, lex, vec)
    selected = [r for r in payload["results"] if r["selected"]]
    baseline = search_pipeline("q", 2, _FakeLexical([("c1", 5.0), ("c2", 4.0)]),
                               _FakeVector([_vec_hit("c1", 0.6), _vec_hit("c3", 0.4)]))
    assert [r["source"] for r in selected] == [r["source"] for r in baseline]

    # trace 四阶段齐全、条数合理；context 段数 == 入选数
    stages = {s["id"]: s for s in payload["trace"]["stages"]}
    assert set(stages) == {"bm25", "vector", "rrf", "topk"}
    assert stages["bm25"]["count"] == 2 and stages["vector"]["count"] == 2
    assert stages["topk"]["count"] == len(selected)
    assert payload["context"]["segment_count"] == len(selected)
    # 每条命中带可视化所需的额外字段
    assert {"full_text", "lexical_terms", "selected"} <= set(payload["results"][0])


# ── engine 端到端（真实 chroma，走 tmp HERMES_HOME）──────────────────────────

@pytest.fixture
def kb_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    import tui_gateway.kb.engine as engine_mod
    monkeypatch.setattr(engine_mod, "_manager", None)
    return tmp_path


def _make_kb(name="测试库"):
    from tui_gateway.kb import get_manager
    mgr = get_manager()
    return mgr, mgr.create_kb(name, description="单测")


def test_engine_end_to_end(kb_home, tmp_path):
    mgr, kb = _make_kb()
    src = tmp_path / "请假制度.md"
    src.write_text("# 请假制度\n\n员工年假为每年十天，需提前在 OA 系统申请。\n\n"
                   "病假需提供医院证明。", encoding="utf-8")
    res = kb.add_document(str(src))
    assert res["status"] == "ok"

    # 列表契约
    listed = mgr.list_kbs()
    entry = next(e for e in listed if e["name"] == "测试库")
    assert entry["doc_count"] == 1 and entry["indexed_chunks"] >= 1

    # 小库 → 全块注入路由（所有 chunk 编号 [n]，内容完整）；注入必须携带 KB 权威性规则
    from tui_gateway.kb import build_kb_context
    ctx = build_kb_context("测试库", "年假几天")
    assert ctx and "全部内容" in ctx and "━━ [1]" in ctx and "十天" in ctx
    assert "唯一权威事实来源" in ctx and "session_search" in ctx

    # 检索（绕过全文路由直接调 search）
    hits = kb.search("年假几天", top_k=3)
    assert hits and hits[0]["source"] == "请假制度.md"

    # 删除文档 → 索引同步；删除库 → 目录消失
    assert kb.delete_document("请假制度.md")["status"] == "ok"
    assert kb.meta_chunk_count() == 0
    assert mgr.delete_kb("测试库")["status"] == "ok"
    assert not (kb_home / "knowledge-bases" / "测试库").exists()


def test_select_injected_dedup_budget():
    # _select_injected：去重（同 source + 同前 60 字）+ 预算 + 空兜底（重构等价性护栏）
    from tui_gateway.kb.engine import _select_injected
    import tui_gateway.kb.engine as engine_mod

    dup = [{"source": "a.md", "text": "差旅标准每晚四百元" + "x" * 100},
           {"source": "a.md", "text": "差旅标准每晚四百元" + "x" * 100},
           {"source": "b.md", "text": "年假十天"}]
    assert [r["source"] for r in _select_injected(dup)] == ["a.md", "b.md"]

    orig = engine_mod.RETRIEVAL_CONTEXT_BUDGET_BYTES
    engine_mod.RETRIEVAL_CONTEXT_BUDGET_BYTES = 1
    try:
        out = _select_injected([{"source": "a.md", "text": "块一" * 50},
                                {"source": "b.md", "text": "块二" * 50}])
        assert len(out) == 1 and out[0]["source"] == "a.md"  # 预算满仍兜底 top1
    finally:
        engine_mod.RETRIEVAL_CONTEXT_BUDGET_BYTES = orig
    assert _select_injected([]) == []


def test_collect_citations_matches_injection(kb_home, tmp_path):
    # 引用卡片（#27）：collect_citations 的编号必须与 build_kb_context 注入的 [n] 一致
    from tui_gateway.kb import build_kb_context
    from tui_gateway.kb.engine import collect_citations
    import tui_gateway.kb.engine as engine_mod

    _, kb = _make_kb("引用库")
    src = tmp_path / "制度.md"
    src.write_text("第一条 差旅住宿每晚四百元。\n\n第二条 市内交通实报实销。\n\n"
                   "第三条 餐补每天一百元。", encoding="utf-8")
    assert kb.add_document(str(src))["status"] == "ok"

    orig = engine_mod.FULLTEXT_BUDGET_BYTES
    engine_mod.FULLTEXT_BUDGET_BYTES = 1  # 强制走检索路由
    try:
        out = collect_citations("引用库", "差旅住宿标准")
        assert out["route"] == "retrieval"
        cites = out["citations"]
        assert cites and [c["index"] for c in cites] == list(range(1, len(cites) + 1))
        assert {"source", "path", "excerpt", "score", "terms"} <= set(cites[0])
        # 与真实注入逐条对齐：每个 [n] source 在注入文本中同号出现
        ctx = build_kb_context("引用库", "差旅住宿标准")
        for c in cites:
            assert f"[{c['index']}] {c['source']}" in ctx
    finally:
        engine_mod.FULLTEXT_BUDGET_BYTES = orig

    # 小库全块注入路由 → 引用为全部 chunk，编号与注入 [n] 对齐（前端证据过滤出真正引用的块）
    full = collect_citations("引用库", "差旅住宿标准")
    assert full["route"] == "fulltext-blocks"
    fcites = full["citations"]
    assert fcites and [c["index"] for c in fcites] == list(range(1, len(fcites) + 1))
    assert "source_url" in fcites[0]
    fctx = build_kb_context("引用库", "差旅住宿标准")
    for c in fcites:
        assert f"[{c['index']}] {c['source']}" in fctx


def test_collect_citations_wide_is_document_level(kb_home, tmp_path):
    # 大库宽问题（总结/有哪些）：答案由文档摘要生成，引用须为**文档级**（route=summary、
    # 覆盖全部文档、excerpt 为摘要），而非零散的 chunk——否则引用与广度答案对不上。
    from tui_gateway.kb import build_kb_context  # noqa: F401
    from tui_gateway.kb.engine import collect_citations
    import tui_gateway.kb.engine as engine_mod

    _, kb = _make_kb("宽库")
    for name, body in [("制度A", "甲正文"), ("制度B", "乙正文")]:
        src = tmp_path / f"{name}.md"
        src.write_text(f"# {name}\n\n{body}", encoding="utf-8")
        assert kb.add_document(str(src))["status"] == "ok"
    # 直接塞摘要（不依赖 LLM）
    kb.set_doc_meta("制度A.md", {"summary": "制度A 的摘要内容"})
    kb.set_doc_meta("制度B.md", {"summary": "制度B 的摘要内容"})

    orig = engine_mod.FULLTEXT_BUDGET_BYTES
    engine_mod.FULLTEXT_BUDGET_BYTES = 1  # 强制大库
    try:
        out = collect_citations("宽库", "总结一下都有哪些制度")  # wide 意图
        assert out["route"] == "summary"
        assert {c["source"] for c in out["citations"]} == {"制度A.md", "制度B.md"}
        assert any("摘要" in c["excerpt"] for c in out["citations"])
    finally:
        engine_mod.FULLTEXT_BUDGET_BYTES = orig


def test_extract_docx_reads_tables():
    # docx 表格布局（简历/报名表）内容在 cells 里——extract_docx 须读表格，否则空/不全
    import os
    import tempfile

    from docx import Document

    from tui_gateway.kb.store import extract_docx

    doc = Document()
    doc.add_paragraph("个人简历")
    t = doc.add_table(rows=2, cols=2)
    t.cell(0, 0).text = "姓名"
    t.cell(0, 1).text = "张三"
    t.cell(1, 0).text = "学历"
    t.cell(1, 1).text = "硕士研究生"
    fd, path = tempfile.mkstemp(suffix=".docx")
    os.close(fd)
    doc.save(path)
    try:
        txt = extract_docx(path)
        assert "个人简历" in txt  # 段落
        assert "姓名" in txt and "张三" in txt and "硕士研究生" in txt  # 表格 cells
    finally:
        os.remove(path)


def test_extract_image_ocr(monkeypatch, tmp_path):
    # 图片摄入：OCR 识别图中文字入库。mock 引擎，不依赖真实 OCR 装好。
    from tui_gateway.kb import ocr as kb_ocr
    from tui_gateway.kb import store as store_mod

    monkeypatch.setattr(kb_ocr, "available", lambda: True)
    monkeypatch.setattr(kb_ocr, "ocr_image", lambda p: ["学历证书", "计算机科学 2020"])
    img = tmp_path / "证书.png"
    img.write_bytes(b"not-a-real-png")  # extract_image 只把路径交给（被 mock 的）OCR
    txt = store_mod.extract_image(str(img))
    assert "学历证书" in txt and "2020" in txt
    assert ".png" in store_mod.IMAGE_EXTS and ".png" in store_mod.DOC_EXTS  # 图片格式已纳入


def test_extract_image_ocr_unavailable(monkeypatch, tmp_path):
    # OCR 引擎不可用 → 抛 OcrUnavailableError（add_document 据此给友好提示，不静默吞）
    from tui_gateway.kb import ocr as kb_ocr
    from tui_gateway.kb import store as store_mod

    monkeypatch.setattr(kb_ocr, "available", lambda: False)
    img = tmp_path / "x.png"
    img.write_bytes(b"x")
    with pytest.raises(store_mod.OcrUnavailableError):
        store_mod.extract_image(str(img))


def test_chunk_table_not_split():
    # 表格强制整块为一个 chunk（#32）：超长也不切，表头↔末行同块、标题/单位并入
    from tui_gateway.kb.engine import chunk_document

    rows = "\n".join(f"| M{i} | {i * 100} | {i * 100 + 50} |" for i in range(1, 30))
    table = "岗位工资标准详见下表（单位：元）\n\n| 职级 | 第一档 | 第二档 |\n|---|---|---|\n" + rows
    md = "第一章 总则\n\n前言段落内容。\n\n" + table + "\n\n后记段落内容。"
    chunks = chunk_document(md)

    tbl = [c for c in chunks if "职级" in c["text"]]
    assert len(tbl) == 1  # 整表只在一个 chunk
    assert "第一档" in tbl[0]["text"] and "M29" in tbl[0]["text"]  # 表头与末行同块
    assert "单位：元" in tbl[0]["text"]  # 紧邻标题/单位并入
    assert "后记段落" not in tbl[0]["text"]  # 不与后文合并


def test_ocr_novel_part():
    # OCR 句子去重合并（#25）：补图片标题、不重复文本层正文
    from tui_gateway.kb.store import _nz_ocr, _ocr_novel_part

    existing = _nz_ocr("为进一步建立健全公司薪酬体系，依据国家法律制定本办法。")
    # 标题(图片) + 已在文本层的正文 → 只返回标题，避免重复正文
    assert _ocr_novel_part("第一条 为进一步建立健全公司薪酬体系，依据国家法律制定本办法。", existing) == "第一条"
    # 整句已在文本层 → 空
    assert _ocr_novel_part("为进一步建立健全公司薪酬体系", existing) == ""
    # 完全新（扫描页内容，文本层为空）→ 整句保留
    assert _ocr_novel_part("张三 项目经理 2020年入职云帆物流", "") == "张三 项目经理 2020年入职云帆物流"
    # 标点/全半角差异下，文本层已有的正文不被重复（返回值不含正文片段）
    assert "为进一步" not in _ocr_novel_part("（以下简称“公司”）为进一步建立健全公司薪酬体系", existing)


def test_add_text_note_ingestion(kb_home, tmp_path):
    # 文字笔记摄入（#32）：原样入库 md + 来源元数据 note + 可检索
    _, kb = _make_kb("笔记库")
    r = kb.add_text("学习笔记", "RAG 的召回靠 BM25 与向量两路融合再 rerank。")
    assert r["status"] == "ok" and r["md_file"].endswith(".md")

    meta = kb.get_doc_meta()
    note_files = [k for k, v in meta.items() if v.get("source_type") == "note"]
    assert note_files and meta[note_files[0]].get("ingested_at")

    assert kb.search("RAG 召回 融合", top_k=3)  # 笔记可被检索命中

    assert kb.add_text("", "")["status"] == "error"  # 空内容拒绝
    # 标题非法字符清洗，不抛
    assert kb.add_text("含/非法:字符*的标题", "正文内容测试。")["status"] == "ok"


def test_add_url_web_ingestion(kb_home, tmp_path, monkeypatch):
    # 网页摄入（#32）：抓取+翻译入库（均 mock、不联网），元数据带 url/summary/core_value
    from tui_gateway.kb import ingest
    _, kb = _make_kb("网页库")

    monkeypatch.setattr(ingest, "fetch_web", lambda url: {
        "title": "Retrieval Augmented Generation",
        "text": "RAG combines BM25 and vector retrieval, then reranks."})
    monkeypatch.setattr(ingest, "translate_and_brief", lambda text, **kw: {
        "translated": "RAG 把 BM25 与向量检索结合，再做重排序以提升召回。",
        "summary": "RAG 检索融合方法。", "core_value": "用于提升知识库问答召回准确率。"})

    r = kb.add_url("https://example.com/rag")
    assert r["status"] == "ok" and r.get("title")

    meta = kb.get_doc_meta()
    url_files = [k for k, v in meta.items() if v.get("source_type") == "url"]
    assert url_files
    m = meta[url_files[0]]
    assert m["source_url"] == "https://example.com/rag"
    assert m["summary"] and m["core_value"] and m["ingested_at"]
    assert kb.search("RAG 召回 重排", top_k=3)  # 中文译文可被中文检索命中

    def boom(url):
        raise ValueError("网络不通")
    monkeypatch.setattr(ingest, "fetch_web", boom)
    bad = kb.add_url("https://bad.example.com")
    assert bad["status"] == "error" and bad["reason"] == "fetch_failed"


def test_kb_context_authority_rules(kb_home, tmp_path):
    """三个注入分支都必须带权威性规则——资料删除后历史旧答案不得复用。"""
    from tui_gateway.kb import build_kb_context, build_kb_miss_context
    import tui_gateway.kb.engine as engine_mod

    _, kb = _make_kb("权威库")
    src = tmp_path / "规则.md"
    src.write_text("差旅住宿标准为每晚四百元。" * 10, encoding="utf-8")
    assert kb.add_document(str(src))["status"] == "ok"

    # 检索分支（压低预算强制走检索）
    orig_budget = engine_mod.FULLTEXT_BUDGET_BYTES
    engine_mod.FULLTEXT_BUDGET_BYTES = 1
    try:
        ctx = build_kb_context("权威库", "差旅住宿标准")
        assert ctx and "检索到的相关片段" in ctx
        # 注入命中 chunk 本身（含答案）+ 来源 + read_file 路径兜底
        assert "规则.md" in ctx and "每晚四百元" in ctx
        assert "read_file" in ctx
        assert "分步列式计算" in ctx
        assert "唯一权威事实来源" in ctx and "禁止复用" in ctx
        assert "文档清单" in ctx and "规则.md" in ctx  # 失效判断必须可核对

        # 注入预算压到 1 字节 → 仍兜底注入 top1 命中块 + read_file 路径，不空手
        orig_exp = engine_mod.RETRIEVAL_CONTEXT_BUDGET_BYTES
        engine_mod.RETRIEVAL_CONTEXT_BUDGET_BYTES = 1
        try:
            ctx2 = build_kb_context("权威库", "差旅住宿标准")
            assert ctx2 and "每晚四百元" in ctx2  # 至少 top1 命中块进上下文
            assert "来源文档完整路径" in ctx2
        finally:
            engine_mod.RETRIEVAL_CONTEXT_BUDGET_BYTES = orig_exp
    finally:
        engine_mod.FULLTEXT_BUDGET_BYTES = orig_budget

    # 零命中分支
    miss = build_kb_miss_context("权威库")
    assert "未检索到" in miss and "session_search" in miss and "不要编造" in miss
    assert "文档清单" in miss


def test_table_rows_merged_cell_fill():
    """PDF 表格合并单元格还原：None 延续格纵向继承，首行跨列继承左侧，
    真空字符串不填充（不无中生有）。源于薪酬办法津补贴表解析事故。"""
    from tui_gateway.kb.store import _table_rows_to_markdown

    rows = [
        ["津补贴（单位：元）", None, None],
        ["职级", "通勤", "其他"],
        ["M7", "-", "防暑降温补贴"],
        ["M6", None, None],          # 跨行合并：继承 M7 行
        ["P7", "300", ""],           # 真空串保持为空
        ["P6", None, None],          # 继承 P7 行
    ]
    md = _table_rows_to_markdown(rows)
    lines = md.splitlines()
    # 跨列大标题行上提为表格标题，真正列名行作表头（双表头会让严谨模型拒答）
    assert lines[0] == "【津补贴（单位：元）】"
    assert lines[1] == "| 职级 | 通勤 | 其他 |"
    assert "| M6 | - | 防暑降温补贴 |" in md      # 纵向继承 M7
    assert "| P7 | 300 |  |" in md                # 空串不被填充
    assert "| P6 | 300 |  |" in md                # 纵向继承 P7（含其空串列）


def test_read_md_preview_and_traversal(kb_home, tmp_path):
    """解析结果预览（W9）：按文档名读 md，源文件名也映射到同名 md；防路径穿越。"""
    _, kb = _make_kb("预览库")
    src = tmp_path / "规章.md"
    src.write_text("第一条 内容。", encoding="utf-8")
    assert kb.add_document(str(src))["status"] == "ok"

    assert "第一条" in (kb.store.read_md("规章.md") or "")
    assert kb.store.read_md("../../../etc/passwd") is None  # 穿越防护
    assert kb.store.read_md("不存在.md") is None


def test_add_document_structured_errors(kb_home, tmp_path):
    """导入失败返回结构化 reason + 中文 message（不抛英文堆栈）。"""
    _, kb = _make_kb("鲁棒库")

    bad = tmp_path / "data.zip"  # .zip 不在 DOC_EXTS
    bad.write_text("x", encoding="utf-8")
    r = kb.add_document(str(bad))
    assert r["status"] == "error" and r["reason"] == "unsupported"
    assert "暂不支持" in r["message"]

    legacy = tmp_path / "old.doc"
    legacy.write_bytes(b"\xd0\xcf\x11\xe0fake")
    r = kb.add_document(str(legacy))
    assert r["status"] == "error" and r["reason"] == "legacy_office"
    assert ".docx" in r["message"]

    # 旧版 .xls/.ppt 同样给"另存为"精确提示（而非笼统 unsupported）
    for legacy_ext, hint in ((".xls", ".xlsx"), (".ppt", ".pptx")):
        f = tmp_path / f"old{legacy_ext}"
        f.write_bytes(b"\xd0\xcf\x11\xe0fake")
        r = kb.add_document(str(f))
        assert r["status"] == "error" and r["reason"] == "legacy_office"
        assert hint in r["message"]

    r = kb.add_document(str(tmp_path / "nope.pdf"))
    assert r["status"] == "error" and r["reason"] == "not_found"

    # 损坏/非法 docx：python-docx 抛异常 → 分类，不冒泡英文堆栈
    fake_docx = tmp_path / "broken.docx"
    fake_docx.write_text("not a real docx", encoding="utf-8")
    r = kb.add_document(str(fake_docx))
    assert r["status"] == "error" and r["reason"] in ("corrupt", "parse_failed")
    assert "「broken.docx」" in r["message"]

    empty = tmp_path / "empty.md"
    empty.write_text("   \n", encoding="utf-8")
    r = kb.add_document(str(empty))
    assert r["status"] == "error" and r["reason"] == "empty"

    # 导入上限防护（W13）：解析后超字符上限 → too_large（压低阈值触发）
    import tui_gateway.kb.store as store_mod
    orig = store_mod.MAX_EXTRACTED_CHARS
    store_mod.MAX_EXTRACTED_CHARS = 100
    try:
        big = tmp_path / "big.md"
        big.write_text("超长内容" * 100, encoding="utf-8")
        r = kb.add_document(str(big))
        assert r["status"] == "error" and r["reason"] == "too_large"
        assert "上限" in r["message"]
    finally:
        store_mod.MAX_EXTRACTED_CHARS = orig


def test_format_breadth_and_reindex(kb_home, tmp_path):
    """P1：txt/csv/xlsx 解析、同名冲突、覆盖、重建索引。"""
    import csv as _csv
    import openpyxl

    _, kb = _make_kb("格式库")

    (tmp_path / "笔记.txt").write_text("员工年假为每年十天。", encoding="utf-8")
    with open(tmp_path / "名单.csv", "w", encoding="utf-8", newline="") as f:
        w = _csv.writer(f)
        w.writerow(["职级", "通勤补贴"])
        w.writerow(["M3-2", "200"])
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["职级", "工资"])
    ws.append(["M4-1", "4000"])
    wb.save(tmp_path / "薪酬.xlsx")

    for name in ("笔记.txt", "名单.csv", "薪酬.xlsx"):
        assert kb.add_document(str(tmp_path / name))["status"] == "ok"

    # 同名冲突不静默覆盖
    again = kb.add_document(str(tmp_path / "笔记.txt"))
    assert again["status"] == "error" and again["reason"] == "exists"
    # overwrite=True 放行
    assert kb.add_document(str(tmp_path / "笔记.txt"), overwrite=True)["status"] == "ok"

    # xlsx 表格内容进了库、可检索
    hits = kb.search("M4-1 工资", top_k=3)
    assert hits and hits[0]["source"] == "薪酬.md"

    # 重建索引返回统计
    rr = kb.reindex()
    assert rr["status"] == "ok" and rr["indexed_chunks"] >= 1


def test_preflight_persist_keeps_api_message_intact():
    """回归：turn 开始的 crash-resilience 持久化绝不能改写活消息列表。

    曾经的 bug：_persist_session 在 API 调用前就地把当前轮用户消息替换为
    persist_user_message 原文，导致 KB 增强内容从未到达模型（2026-06-12）。
    """
    from run_agent import AIAgent

    class _Fake:
        _persist_user_message_idx = 1
        _persist_user_message_override = "原始问题"
        _persistence_view = AIAgent._persistence_view
        _persist_session_preflight = AIAgent._persist_session_preflight

        def __init__(self):
            self.saved = None

        def _save_session_log(self, messages):
            self.saved = messages

        def _flush_messages_to_session_db(self, messages, conversation_history=None):
            pass

    fake = _Fake()
    live = [
        {"role": "assistant", "content": "hi"},
        {"role": "user", "content": "【知识库片段…】用户问题：原始问题"},
    ]
    fake._persist_session_preflight(live, [])

    # 活列表（API 即将发送的）保持增强内容
    assert live[1]["content"].startswith("【知识库片段")
    # 持久化侧拿到的是原文
    assert fake.saved[1]["content"] == "原始问题"


def test_doc_notes_injection_and_persistence(kb_home, tmp_path):
    """文档效力说明：写入 kb.yaml、save_config 不丢失、随注入带出。"""
    from tui_gateway.kb import build_kb_context

    _, kb = _make_kb("治理库")
    src = tmp_path / "旧办法.md"
    src.write_text("津贴标准为每月一百元。", encoding="utf-8")
    assert kb.add_document(str(src))["status"] == "ok"

    kb.set_doc_note("旧办法.md", "津贴部分已被《新办法》取代，以新办法为准")
    assert "已被" in kb.get_doc_notes()["旧办法.md"]

    # save_config（如改库描述）不得丢失 doc_notes
    kb.save_config(description="改个描述")
    assert "旧办法.md" in kb.get_doc_notes()

    ctx = build_kb_context("治理库", "津贴标准")
    assert ctx and "【效力说明】" in ctx and "以新办法为准" in ctx
    assert "效力说明：" in ctx  # 文档清单同样标注

    # 清除
    kb.set_doc_note("旧办法.md", "")
    assert kb.get_doc_notes() == {}


def test_engine_rebuilds_on_corrupt_meta(kb_home, tmp_path):
    _, kb = _make_kb("重建库")
    src = tmp_path / "doc.md"
    src.write_text("薪酬由基本工资和绩效工资构成。", encoding="utf-8")
    assert kb.add_document(str(src))["status"] == "ok"

    # 破坏 meta 并冷启动新实例 —— 应从 docs/ 自动重建而不是报错
    kb.meta_path.write_text("{corrupt", encoding="utf-8")
    import tui_gateway.kb.engine as engine_mod
    fresh = engine_mod.KnowledgeBase("重建库")
    hits = fresh.search("工资构成", top_k=3)
    assert hits and hits[0]["source"] == "doc.md"
    assert schema.load_meta(fresh.meta_path, fresh.index_config) is not None
