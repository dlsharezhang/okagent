// Ok Agent: knowledge-base RPC client (kb.* methods on the gateway WS).
import { ensureActiveGatewayOpen } from '@/store/gateway'

export interface KbInfo {
  name: string
  description: string
  created_at: string
  doc_count: number
  indexed_chunks: number
  unindexed?: boolean
}

export interface KbDocument {
  name: string
  path: string
  size: number
  type: string
  modified: number
  note?: string
  source_type?: string
  source_url?: string
}

export interface KbSearchResult {
  source: string
  folder: string
  title: string
  chapter: string
  article: string
  text?: string
  excerpt: string
  vector_score: number
  bm25_score: number
  combined_score: number
}

// 检索链路可视化（#21）：kb.explain_search 的返回结构。
export interface KbExplainResult extends KbSearchResult {
  full_text: string
  lexical_terms: string[]
  selected: boolean
}

export interface KbExplainStage {
  id: 'bm25' | 'vector' | 'rrf' | 'topk'
  count: number
  ms: number
}

export interface KbExplain {
  name: string
  query: string
  results: KbExplainResult[]
  trace: { stages: KbExplainStage[]; recall_n: number; total_ms: number }
  context: { text: string; segment_count: number; approx_tokens: number }
  route: { actual: 'fulltext' | 'retrieval'; total_bytes: number; fulltext_budget_bytes: number }
}

async function kbRequest<T>(method: string, params: Record<string, unknown> = {}): Promise<T> {
  const gateway = await ensureActiveGatewayOpen()

  if (!gateway) {
    throw new Error('Gateway 未连接')
  }

  // Indexing/search load the embedding model on first use — allow extra time.
  return gateway.request<T>(method, params, 120_000)
}

export function listKbs(): Promise<KbInfo[]> {
  return kbRequest<{ kbs: KbInfo[] }>('kb.list').then(r => r.kbs)
}

export function createKb(name: string, description: string): Promise<{ name: string }> {
  return kbRequest('kb.create', { name, description })
}

export function updateKb(name: string, description: string): Promise<{ name: string }> {
  return kbRequest('kb.update', { name, description })
}

export function deleteKb(name: string): Promise<{ status: string }> {
  return kbRequest('kb.delete', { name })
}

export function listKbDocs(name: string): Promise<KbDocument[]> {
  return kbRequest<{ documents: KbDocument[] }>('kb.docs', { name }).then(r => r.documents)
}

export function addKbDocument(
  name: string,
  path: string,
  overwrite = false
): Promise<{ status: string; reason?: string; message: string; char_count?: number }> {
  return kbRequest('kb.add_document', { name, path, overwrite })
}

// 文字笔记摄入（#32）：把一段文字（可选标题）直接入库。
export function addKbText(
  name: string,
  title: string,
  text: string,
  overwrite = false
): Promise<{ status: string; reason?: string; message: string; md_file?: string; char_count?: number }> {
  return kbRequest('kb.add_text', { name, title, text, overwrite })
}

// 网页链接摄入（#32）：抓正文 → 翻译入库 + 摘要/核心价值 + 保留 URL。
export function addKbUrl(
  name: string,
  url: string,
  overwrite = false
): Promise<{ status: string; reason?: string; message: string; md_file?: string; char_count?: number; title?: string }> {
  return kbRequest('kb.add_url', { name, url, overwrite })
}

export function reindexKb(name: string): Promise<{ status: string; doc_count: number; indexed_chunks: number }> {
  return kbRequest('kb.reindex', { name })
}

export function reparseKb(
  name: string
): Promise<{ status: string; reparsed: number; skipped: number; failed: number; details: string[]; doc_count: number; indexed_chunks: number }> {
  return kbRequest('kb.reparse', { name })
}

// 长操作（reparse / 摘要 backfill）实时进度（#36）：前端轮询显示具体进展，替代纯 spinner。
export interface KbProgress {
  op: string
  stage: string
  current: number
  total: number
  detail: string
  ts: string
}

export function kbProgress(name: string): Promise<{ name: string; progress: KbProgress | null }> {
  return kbRequest('kb.progress', { name })
}

// 聊天框"优化提问"（#37）：把用户输入的问题用 LLM 优化得更清晰易答，返回优化后文本，
// 由用户预览后自行选择是否采用。失败/无 provider 后端返回原文。
export function optimizePrompt(text: string): Promise<{ optimized: string }> {
  return kbRequest('prompt.optimize', { text })
}

export function setKbDocNote(name: string, filename: string, note: string): Promise<{ name: string; filename: string; note: string }> {
  return kbRequest('kb.set_doc_note', { name, filename, note })
}

export function removeKbDocument(name: string, filename: string): Promise<{ status: string }> {
  return kbRequest('kb.remove_document', { name, filename })
}

export function getKbDocContent(name: string, filename: string): Promise<{ content: string }> {
  return kbRequest('kb.doc_content', { name, filename })
}

export function searchKb(name: string, query: string, topK = 5): Promise<KbSearchResult[]> {
  return kbRequest<{ results: KbSearchResult[] }>('kb.search', { name, query, top_k: topK }).then(r => r.results)
}

export function explainKb(name: string, query: string, topK = 8): Promise<KbExplain> {
  return kbRequest<KbExplain>('kb.explain_search', { name, query, top_k: topK })
}

// 引用卡片（#27）：kb.citations 返回本次问答**真实注入**的命中块，编号与答案里的
// [n] 一致。诚实语义=模型可见的依据块，非系统验证的事实。小库 fulltext 路由 citations 为空。
export interface KbCitation {
  index: number
  source: string
  path: string
  excerpt: string
  score: number
  doc_note: string
  source_url: string
  terms: string[]
}

export interface KbCitations {
  name: string
  route: 'fulltext' | 'retrieval'
  citations: KbCitation[]
}

export function citationsKb(name: string, query: string, topK = 5): Promise<KbCitations> {
  return kbRequest<KbCitations>('kb.citations', { name, query, top_k: topK })
}
