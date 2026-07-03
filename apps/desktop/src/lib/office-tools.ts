// Ok Agent: 工具模块 · 办公小工具 RPC 客户端（office.* on the dashboard WS）。
// 这批以 call_llm 为主、轻后端：邮件/周报润色，后续 summarize/translate 等同址扩展。
// 后端 tui_gateway/office_tools.py。
import { ensureActiveGatewayOpen } from '@/store/gateway'

export type PolishKind = 'email' | 'weekly' | 'general'
export type PolishTone = 'formal' | 'friendly' | 'concise'
export type PolishLength = 'keep' | 'shorter' | 'expand'
export type PolishLang = 'zh' | 'en' | 'keep'

export interface PolishOptions {
  kind: PolishKind
  tone: PolishTone
  length: PolishLength
  lang: PolishLang
}

async function req<T>(method: string, params: Record<string, unknown> = {}, timeoutMs = 60_000): Promise<T> {
  const gateway = await ensureActiveGatewayOpen()

  if (!gateway) {
    throw new Error('Gateway 未连接')
  }

  return gateway.request<T>(method, params, timeoutMs)
}

// 草稿 → 润色后的邮件/周报/文本。LLM 单次调用，给足超时。
export function polishText(text: string, opts: PolishOptions): Promise<string> {
  return req<{ text: string }>('office.polish', { text, ...opts }, 90_000).then(r => r.text)
}

export type SummarizeMode = 'summary' | 'keypoints' | 'contract'

// 长文/合同/PDF 总结：传 text 或 (filename+dataB64) 二选一。长文走后端 map-reduce，超时给足。
export function summarizeDoc(p: {
  text?: string
  filename?: string
  dataB64?: string
  mode: SummarizeMode
}): Promise<string> {
  return req<{ summary: string }>(
    'office.summarize',
    { text: p.text, filename: p.filename, data_b64: p.dataB64, mode: p.mode },
    240_000
  ).then(r => r.summary)
}

export type OcrTranslate = 'none' | 'zh' | 'en'

export interface OcrResult {
  text: string
  translation?: string
  translation_error?: string
}

// 图片 → OCR 文字（+可选翻译）。复用底座 OCR 引擎，首次可能 lazy-install，给足超时。
export function ocrImage(p: { filename?: string; dataB64: string; translate: OcrTranslate }): Promise<OcrResult> {
  return req<OcrResult>(
    'office.ocr',
    { filename: p.filename, data_b64: p.dataB64, translate: p.translate === 'none' ? undefined : p.translate },
    120_000
  )
}

export interface TranscribeResult {
  transcript: string
  minutes?: string
  minutes_error?: string
  provider: string
}

// 音频/视频 → 转写文字（+可选会议纪要）。本地 whisper，长音频较慢、首次更久，给足超时。
export function transcribeAudio(p: { filename?: string; dataB64: string; minutes: boolean }): Promise<TranscribeResult> {
  return req<TranscribeResult>(
    'office.transcribe',
    { filename: p.filename, data_b64: p.dataB64, minutes: p.minutes },
    600_000
  )
}

export interface OfficeImage {
  image_b64: string
  mime: string
}

// 文生图（配图）：prompt + 比例 → 图片。复用创作模块 image_gen provider。
export function imageGen(prompt: string, aspectRatio: string): Promise<OfficeImage> {
  return req<OfficeImage>('office.image_gen', { prompt, aspect_ratio: aspectRatio }, 180_000)
}

// 抠图（去背景）→ 透明 PNG。u2netp 本地（首次下模型）。
export function imageMatte(dataB64: string): Promise<OfficeImage> {
  return req<OfficeImage>('office.image_matte', { data_b64: dataB64 }, 120_000)
}

export type PdfOp = 'merge' | 'extract' | 'compress' | 'to_word'

export interface PdfToolResult {
  filename: string
  data_b64: string
  mime: string
  size: number
  orig_size?: number
  new_size?: number
}

// PDF 小工具：合并/提取/压缩/转 Word。纯本地确定性处理，返回结果文件 base64。
export function pdfTool(
  op: PdfOp,
  files: { filename: string; dataB64: string }[],
  params?: { from_page?: number; to_page?: number }
): Promise<PdfToolResult> {
  return req<PdfToolResult>(
    'office.pdf_tool',
    { op, files: files.map(f => ({ filename: f.filename, data_b64: f.dataB64 })), ...(params ?? {}) },
    180_000
  )
}

export interface ExcelStep {
  op: string
  [k: string]: unknown
}

export interface ExcelResult {
  steps: ExcelStep[]
  columns: string[]
  rows: unknown[][]
  total_rows: number
  xlsx_b64: string
  warnings: string[]
}

// AI 操作 Excel：上传表 + 自然语言需求 → LLM 产操作 IR → pandas 执行 → 结果预览 + 下载。
export function excelRun(p: { filename: string; dataB64: string; request: string }): Promise<ExcelResult> {
  return req<ExcelResult>('office.excel', { filename: p.filename, data_b64: p.dataB64, request: p.request }, 180_000)
}

export interface Note {
  id: string
  text: string
  done: boolean
  created_at: string
}

export function notesList(): Promise<Note[]> {
  return req<{ items: Note[] }>('notes.list').then(r => r.items)
}

export function notesAdd(text: string): Promise<Note> {
  return req<{ item: Note }>('notes.add', { text }).then(r => r.item)
}

export function notesUpdate(id: string, patch: { done?: boolean; text?: string }): Promise<Note> {
  return req<{ item: Note }>('notes.update', { id, ...patch }).then(r => r.item)
}

export function notesDelete(id: string): Promise<{ deleted: string }> {
  return req('notes.delete', { id })
}

// 一段零散速记 → AI 整理成多条待办，全部入库，返回新增项。
export function notesAiCapture(text: string): Promise<Note[]> {
  return req<{ added: Note[] }>('notes.ai_capture', { text }, 90_000).then(r => r.added)
}

// 读本地文件/Blob 为 base64（去掉 dataURI 前缀），供上传/粘贴类工具用（File extends Blob）。
export function readFileBase64(file: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).split(',')[1] ?? '')
    reader.onerror = () => reject(reader.error ?? new Error('读取文件失败'))
    reader.readAsDataURL(file)
  })
}
