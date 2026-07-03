// Ok Agent: 工具模块 · PPT 自动制作 RPC 客户端（ppt.* on the dashboard WS）。
// 一句话/大纲 → LLM 生成 Deck IR → python-pptx 渲染 → 可编辑 .pptx。后端 tui_gateway/ppt_methods.py。
import { ensureActiveGatewayOpen } from '@/store/gateway'

export interface PptDeckMeta {
  id: string
  title: string
  subtitle: string
  slide_count: number
  created_at: string
  pptx: string
}

export interface PptSlide {
  type: string
  title?: string
  subtitle?: string
  items?: string[]
  bullets?: string[]
  left_title?: string
  left?: string[]
  right_title?: string
  right?: string[]
  notes?: string
}

async function req<T>(method: string, params: Record<string, unknown> = {}, timeoutMs = 30_000): Promise<T> {
  const gateway = await ensureActiveGatewayOpen()

  if (!gateway) {
    throw new Error('Gateway 未连接')
  }

  return gateway.request<T>(method, params, timeoutMs)
}

// 内容来源（#106）：知识库检索 或 上传文档当素材；都不给＝纯靠模型知识。
export interface PptSource {
  kb?: string
  filename?: string
  dataB64?: string
}

// 生成 PPT：一句话/大纲（+可选材料来源 + 可选自动配图）→ Deck IR → .pptx。
// 数据图表由模型在 Deck IR 里自动决定（有真实数据才出图表）；配图开了会更慢，超时给足。
export function createPpt(
  requirement: string,
  pages?: number,
  source?: PptSource,
  withImages?: boolean
): Promise<PptDeckMeta> {
  return req<{ deck: PptDeckMeta }>(
    'ppt.create',
    { requirement, pages, kb: source?.kb, filename: source?.filename, data_b64: source?.dataB64, with_images: withImages },
    withImages ? 300_000 : 180_000
  ).then(r => r.deck)
}

export function listPpt(): Promise<PptDeckMeta[]> {
  return req<{ decks: PptDeckMeta[] }>('ppt.list').then(r => r.decks)
}

// 取大纲（Deck IR 的 slides）供前端预览。
export function getPpt(deckId: string): Promise<{ deck: PptDeckMeta; slides: PptSlide[] }> {
  return req('ppt.get', { deck_id: deckId })
}

// 取 .pptx 本地绝对路径（用默认应用打开 / 拖拽）。
export function getPptPath(deckId: string): Promise<string> {
  return req<{ path: string }>('ppt.path', { deck_id: deckId }).then(r => r.path)
}

export function deletePpt(deckId: string): Promise<{ deleted: string }> {
  return req('ppt.delete', { deck_id: deckId })
}
