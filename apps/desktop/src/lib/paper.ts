// Ok Agent: 工具技能 ·「论文写作」RPC 客户端（paper.*）。
// 架构A：上传源材料 + 方向 → 大纲 IR → 逐节起草 → 导出期刊格式 .docx。后端 tui_gateway/paper_methods.py。
import { ensureActiveGatewayOpen } from '@/store/gateway'

export interface PaperSection {
  num: string
  level: number
  heading: string
  points?: string[]
  body?: string
}

export interface PaperIR {
  title_cn: string
  title_en?: string
  keywords_cn?: string[]
  keywords_en?: string[]
  abstract_cn?: string
  abstract_en?: string
  sections: PaperSection[]
  // 用户后填的要素
  authors?: string
  affiliation_cn?: string
  affiliation_en?: string
  fund?: string
  references?: string[]
  author_bio?: string
  contact?: string
  note?: string
}

async function req<T>(method: string, params: Record<string, unknown> = {}, timeoutMs = 180_000): Promise<T> {
  const gateway = await ensureActiveGatewayOpen()

  if (!gateway) {
    throw new Error('Gateway 未连接')
  }

  return gateway.request<T>(method, params, timeoutMs)
}

// 源材料(文本或文件) + 方向 → 论文 IR + 提取出的源材料文本(逐节起草复用)。
export function paperOutline(p: {
  text?: string
  filename?: string
  dataB64?: string
  direction: string
}): Promise<{ paper: PaperIR; material: string }> {
  return req('paper.outline', { text: p.text, filename: p.filename, data_b64: p.dataB64, direction: p.direction })
}

// 基于大纲 + 源材料文本，起草某一节正文。
export function paperDraftSection(p: {
  paper: PaperIR
  num: string
  text: string
  words?: number
}): Promise<{ num: string; heading: string; body: string }> {
  return req('paper.draft_section', { paper: p.paper, num: p.num, text: p.text, words: p.words })
}

// 论文 IR(含各节 body、作者要素、参考文献) → 期刊格式 .docx。
export function paperExport(paper: PaperIR): Promise<{ filename: string; docx_b64: string; path: string; size: number }> {
  return req('paper.export', { paper }, 120_000)
}

// 去 AI 味：不改事实地把一段正文自然化改写、降低机器腔。
export function paperNaturalize(text: string): Promise<{ text: string; original_len: number; new_len: number }> {
  return req('paper.naturalize', { text }, 120_000)
}
