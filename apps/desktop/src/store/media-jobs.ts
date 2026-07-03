// Ok Agent: 创作模块「后台生成」任务管理。
// 长任务（图/视频生成）发起后即在后台跑——状态提到全局，不依赖创作页是否挂载；
// 用户切走/去别的模块都继续。完成/失败 → 桌面通知 + 全局浮层指示；
// 回到创作页由 MediaView 订阅本 store 自动恢复"生成中"并刷新出结果。
import { atom } from 'nanostores'

import { mediaNotify, type MediaStep } from '@/lib/media-studio'

export interface MediaJob {
  id: string
  taskId: string
  taskTitle: string
  kind: 'image' | 'video'
  status: 'running' | 'done' | 'error'
  startedAt: number
  step?: MediaStep
  error?: string
}

export const $mediaJobs = atom<MediaJob[]>([])

function patchJob(id: string, patch: Partial<MediaJob>): void {
  $mediaJobs.set($mediaJobs.get().map(j => (j.id === id ? { ...j, ...patch } : j)))
}

function dropJob(id: string): void {
  $mediaJobs.set($mediaJobs.get().filter(j => j.id !== id))
}

function notify(kind: 'image' | 'video', title: string, ok: boolean): void {
  const what = kind === 'video' ? '视频' : '图片'
  const name = title || '未命名作品'

  void window.hermesDesktop?.notify({
    title: ok ? `${what}生成完成` : `${what}生成失败`,
    body: name
  })
  // 同步推微信（best-effort，没接通道就静默）——切走/锁屏也能收到。
  void mediaNotify(ok ? `✅《${name}》${what}生成完成。` : `⚠️《${name}》${what}生成失败。`)
}

// 发起一个后台生成任务。run = 实际 RPC（generateImage / editImage / generateVideo）。
// 立即返回 jobId、不阻塞调用方；完成/失败异步落到本 store + 弹桌面通知。
export function startMediaJob(opts: {
  kind: 'image' | 'video'
  run: () => Promise<MediaStep>
  taskId: string
  taskTitle: string
}): string {
  const id = `job_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`
  $mediaJobs.set([
    ...$mediaJobs.get(),
    { id, kind: opts.kind, startedAt: Date.now(), status: 'running', taskId: opts.taskId, taskTitle: opts.taskTitle }
  ])

  void opts.run().then(
    step => {
      patchJob(id, { status: 'done', step })
      notify(opts.kind, opts.taskTitle, true)
      window.setTimeout(() => dropJob(id), 8000) // 完成片刻后自动从指示器移除
    },
    (err: unknown) => {
      patchJob(id, { error: err instanceof Error ? err.message : String(err), status: 'error' })
      notify(opts.kind, opts.taskTitle, false)
      window.setTimeout(() => dropJob(id), 10000)
    }
  )

  return id
}

// 手动清除某条（指示器上点掉失败/完成项）。
export function dismissMediaJob(id: string): void {
  dropJob(id)
}
