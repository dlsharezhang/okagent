// Ok Agent: 工具 ·「办公任务」—— 一句话目标(+附件) → AI 自动规划该调哪些工具 → 串起来执行 → 交付。
// 对标豆包"办公任务模式"：把 8 个工具变成 agent 能一句话自主调用的积木。展示执行计划(透明)。后端 task.run。
import type * as React from 'react'
import { useCallback, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { readFileBase64 } from '@/lib/office-tools'
import { getPptPath } from '@/lib/ppt'
import { type TaskDeliverable, type TaskResult, type TaskStep, taskRun } from '@/lib/task'
import { notify, notifyError } from '@/store/notifications'

interface Picked {
  name: string
  b64: string
}

const TOOL_NAME: Record<string, string> = {
  summarize: '总结',
  polish: '润色',
  ppt: '做 PPT',
  ocr: '截图取字',
  transcribe: '录音转写',
  excel: 'Excel 处理'
}

function planLabel(s: TaskStep): string {
  const src = s.use_file != null ? `用文件${s.use_file + 1}` : s.use_prev_text ? '用上一步结果' : '用你的需求'
  const p = s.params ?? {}
  const extra = p.requirement ? `：${String(p.requirement)}` : p.request ? `：${String(p.request)}` : p.mode ? `（${String(p.mode)}）` : ''
  return `${TOOL_NAME[s.tool] ?? s.tool}（${src}）${extra}`
}

export function TaskView() {
  const [request, setRequest] = useState('')
  const [files, setFiles] = useState<Picked[]>([])
  const [result, setResult] = useState<TaskResult | null>(null)
  const [loading, setLoading] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)

  const onPick = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(e.target.files ?? [])
    e.target.value = ''

    if (!picked.length) {
      return
    }

    try {
      const read = await Promise.all(picked.map(async f => ({ name: f.name, b64: await readFileBase64(f) })))
      setFiles(prev => [...prev, ...read])
    } catch (err) {
      notifyError(err, '读取文件失败')
    }
  }

  const run = useCallback(async () => {
    if (!request.trim()) {
      notify({ kind: 'error', message: '请描述要完成的任务' })

      return
    }

    setLoading(true)
    setResult(null)

    try {
      setResult(await taskRun(request.trim(), files.map(f => ({ filename: f.name, dataB64: f.b64 }))))
    } catch (e) {
      notifyError(e, '任务执行失败')
    } finally {
      setLoading(false)
    }
  }, [request, files])

  const openDeliverable = async (d: TaskDeliverable) => {
    try {
      if (d.kind === 'ppt' && d.deck_id) {
        await window.hermesDesktop?.openPath?.(await getPptPath(d.deck_id))
      } else if (d.kind === 'excel' && d.xlsx_b64) {
        const a = document.createElement('a')
        a.href = `data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64,${d.xlsx_b64}`
        a.download = d.filename ?? '结果.xlsx'
        a.click()
      }
    } catch (e) {
      notifyError(e, '打开交付物失败')
    }
  }

  const copyFinal = async () => {
    try {
      await navigator.clipboard.writeText(result?.final_text ?? '')
      notify({ kind: 'success', message: '已复制' })
    } catch (e) {
      notifyError(e, '复制失败')
    }
  }

  return (
    <div className="min-h-0 flex-1 overflow-auto px-6 pb-6">
      <div className="mx-auto w-full max-w-3xl">
        <p className="mb-3 text-xs text-muted-foreground">
          说一句要完成的事（可带附件），AI 自动判断该用哪些工具、串起来一次办完。例「把这份报告总结后做成 10 页 PPT」「把这段录音转成纪要再润色成邮件」。
        </p>

        <textarea
          className="h-24 w-full resize-none rounded-lg border border-(--ui-stroke-tertiary) bg-background p-3 text-sm leading-relaxed text-foreground outline-none focus:border-(--theme-primary)"
          disabled={loading}
          onChange={e => setRequest(e.target.value)}
          placeholder="例：把这份季度报告先总结成要点，再做成一份面向管理层的 12 页 PPT"
          value={request}
        />

        <div className="mt-2 flex flex-wrap items-center gap-2">
          <input className="hidden" multiple onChange={e => void onPick(e)} ref={fileRef} type="file" />
          <Button disabled={loading} onClick={() => fileRef.current?.click()} size="xs" type="button" variant="ghost">
            <Codicon className="mr-1" name="cloud-upload" size="0.75rem" />
            加附件（可选）
          </Button>
          {files.map((f, i) => (
            <span className="flex items-center gap-1 rounded bg-muted px-1.5 py-0.5 text-[0.7rem] text-foreground" key={`${f.name}-${i}`}>
              <Codicon name="file" size="0.7rem" />
              <span className="max-w-40 truncate">
                文件{i + 1}：{f.name}
              </span>
              <button aria-label="移除" onClick={() => setFiles(prev => prev.filter((_, idx) => idx !== i))} type="button">
                <Codicon className="hover:text-red-500" name="close" size="0.7rem" />
              </button>
            </span>
          ))}
        </div>

        <div className="mt-3">
          <Button disabled={loading} onClick={() => void run()} size="sm" type="button" variant="secondary">
            {loading ? (
              <>
                <Codicon className="mr-1" name="loading" size="0.85rem" spinning />
                执行中…（AI 规划并逐步办，可能要一会）
              </>
            ) : (
              <>
                <Codicon className="mr-1" name="rocket" size="0.85rem" />
                开始办
              </>
            )}
          </Button>
        </div>

        {result && (
          <div className="mt-4 space-y-3">
            {/* 执行计划（透明） */}
            <div className="rounded-lg border border-(--ui-stroke-tertiary) bg-muted/30 p-3">
              <div className="mb-1 text-xs font-medium text-muted-foreground">AI 的执行计划</div>
              <ol className="ml-4 list-decimal space-y-0.5 text-sm text-foreground">
                {result.steps.map((s, i) => (
                  <li key={i}>{planLabel(s)}</li>
                ))}
              </ol>
            </div>

            {/* 各步结果 */}
            <div className="space-y-1">
              {result.results.map((r, i) => (
                <div className="flex items-start gap-2 rounded-md border border-(--ui-stroke-tertiary) px-3 py-2 text-sm" key={i}>
                  <Codicon className={r.ok ? 'mt-0.5 text-(--theme-primary)' : 'mt-0.5 text-red-500'} name={r.ok ? 'check' : 'error'} size="0.85rem" />
                  <div className="min-w-0 flex-1">
                    <span className="text-foreground">{r.tool}</span>
                    {(r.preview || r.note) && (
                      <span className="ml-2 text-xs text-muted-foreground">{r.preview || r.note}</span>
                    )}
                  </div>
                </div>
              ))}
            </div>

            {/* 交付物 */}
            {result.deliverables.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {result.deliverables.map((d, i) => (
                  <Button key={i} onClick={() => void openDeliverable(d)} size="sm" type="button" variant="secondary">
                    <Codicon className="mr-1" name={d.kind === 'ppt' ? 'link-external' : 'cloud-download'} size="0.8rem" />
                    {d.kind === 'ppt' ? `打开 PPT《${d.title ?? ''}》` : `下载 ${d.filename ?? '结果.xlsx'}`}
                  </Button>
                ))}
              </div>
            )}

            {/* 最终文字结果 */}
            {result.final_text && result.deliverables.length === 0 && (
              <div>
                <div className="mb-1 flex items-center justify-between">
                  <span className="text-xs font-medium text-muted-foreground">结果</span>
                  <Button onClick={() => void copyFinal()} size="xs" type="button" variant="ghost">
                    <Codicon className="mr-1" name="copy" size="0.75rem" />
                    复制
                  </Button>
                </div>
                <div className="max-h-80 overflow-auto whitespace-pre-wrap rounded-lg border border-(--ui-stroke-tertiary) bg-muted/30 p-3 text-sm leading-relaxed text-foreground">
                  {result.final_text}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
