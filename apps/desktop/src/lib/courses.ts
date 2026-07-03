// Ok Agent: learning-course RPC client (learning.* methods on the gateway WS).
// A "course" == one domain-tutor 学习档案 at <HERMES_HOME>/learning/<slug>.md.
import { ensureActiveGatewayOpen } from '@/store/gateway'

export interface Course {
  slug: string
  title: string
  // Linked chat session (from 档案 frontmatter). Empty for legacy 档案 that
  // predate the session_id header — the desktop degrades those gracefully.
  session_id: string
  current_module: string
  mastery: string
  updated: string
  mtime: number
}

async function learningRequest<T>(method: string, params: Record<string, unknown> = {}): Promise<T> {
  const gateway = await ensureActiveGatewayOpen()

  if (!gateway) {
    throw new Error('Gateway 未连接')
  }

  return gateway.request<T>(method, params, 30_000)
}

export function listCourses(): Promise<Course[]> {
  return learningRequest<{ courses: Course[] }>('learning.list').then(r => r.courses)
}

export function deleteCourse(slug: string): Promise<{ deleted: boolean; slug: string }> {
  return learningRequest('learning.delete', { slug })
}
