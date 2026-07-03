// Ok Agent: 「办公任务」编排 RPC（task.run）—— 一句话目标 → AI 规划工具链 → 逐步执行 → 交付。
// 对标豆包"办公任务模式"。后端 tui_gateway/task_methods.py。
import { ensureActiveGatewayOpen } from '@/store/gateway'

export interface TaskStep {
  tool: string
  use_file?: number
  use_prev_text?: boolean
  params?: Record<string, unknown>
}

export interface TaskStepResult {
  tool: string
  ok: boolean
  preview?: string
  note?: string
}

export interface TaskDeliverable {
  kind: 'ppt' | 'excel'
  deck_id?: string
  title?: string
  slide_count?: number
  filename?: string
  xlsx_b64?: string
}

export interface TaskResult {
  steps: TaskStep[]
  results: TaskStepResult[]
  deliverables: TaskDeliverable[]
  final_text: string
}

// 一句话目标(+附件) → 规划并执行工具链。链路可能很长（多工具串行），超时给足。
export function taskRun(request: string, files: { filename: string; dataB64: string }[]): Promise<TaskResult> {
  const gateway = ensureActiveGatewayOpen()

  return gateway.then(gw => {
    if (!gw) {
      throw new Error('Gateway 未连接')
    }

    return gw.request<TaskResult>(
      'task.run',
      { request, files: files.map(f => ({ filename: f.filename, data_b64: f.dataB64 })) },
      600_000
    )
  })
}
