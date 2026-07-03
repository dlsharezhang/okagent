// Ok Agent: research RPC client (research.* methods on the gateway WS).
// A "topic" == one directory <HERMES_HOME>/research/<slug>/ holding 历次 reports.
import { ensureActiveGatewayOpen } from '@/store/gateway'

export interface ResearchTopic {
  slug: string
  title: string
  topic: string
  // Linked chat session (latest report's frontmatter). Empty for legacy artifacts.
  session_id: string
  report_count: number
  latest_time: number
}

export interface ResearchReportMeta {
  file: string
  title: string
  created: string
  topic: string
  session_id: string
  mtime: number
}

async function researchRequest<T>(
  method: string,
  params: Record<string, unknown> = {},
  timeoutMs = 30_000
): Promise<T> {
  const gateway = await ensureActiveGatewayOpen()

  if (!gateway) {
    throw new Error('Gateway 未连接')
  }

  return gateway.request<T>(method, params, timeoutMs)
}

export function listResearchTopics(): Promise<ResearchTopic[]> {
  return researchRequest<{ topics: ResearchTopic[] }>('research.list').then(r => r.topics)
}

export function listResearchReports(slug: string): Promise<ResearchReportMeta[]> {
  return researchRequest<{ reports: ResearchReportMeta[] }>('research.reports', { slug }).then(r => r.reports)
}

export function getResearchReport(slug: string, file: string): Promise<{ title: string; markdown: string }> {
  return researchRequest('research.report', { slug, file })
}

// 把报告渲染成格式友好的 PDF（后端缓存），返回 base64。PDF 生成较重，给足超时。
export function getResearchPdf(slug: string, file: string): Promise<{ pdf_base64: string }> {
  return researchRequest('research.pdf', { slug, file }, 90_000)
}

export function deleteResearchTopic(slug: string): Promise<{ deleted: boolean; slug: string }> {
  return researchRequest('research.delete', { slug })
}
