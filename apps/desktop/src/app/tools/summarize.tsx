// Ok Agent: 工具 ·「长文/合同/PDF 总结」—— 上传文件或粘贴文本 → AI 摘要/要点/合同审阅。
// 后端 office.summarize（fitz/docx 解析 + 长文 map-reduce）。
import type * as React from 'react'
import { useCallback, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { readFileBase64, type SummarizeMode, summarizeDoc } from '@/lib/office-tools'
import { notify, notifyError } from '@/store/notifications'

import { Segmented } from './segmented'

const MODES: { id: SummarizeMode; label: string }[] = [
  { id: 'summary', label: '摘要' },
  { id: 'keypoints', label: '要点提炼' },
  { id: 'contract', label: '合同审阅' }
]

const ACCEPT = '.pdf,.doc,.docx,.txt,.md,.markdown,.csv,.json'

export function SummarizeView() {
  const [text, setText] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [mode, setMode] = useState<SummarizeMode>('summary')
  const [output, setOutput] = useState('')
  const [loading, setLoading] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)

  const onPick = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]

    if (f) {
      setFile(f)
    }

    e.target.value = ''
  }

  const run = useCallback(async () => {
    if (!file && !text.trim()) {
      notify({ kind: 'error', message: '请上传文件或粘贴要总结的内容' })

      return
    }

    setLoading(true)

    try {
      const summary = file
        ? await summarizeDoc({ filename: file.name, dataB64: await readFileBase64(file), mode })
        : await summarizeDoc({ text: text.trim(), mode })
      setOutput(summary)
    } catch (e) {
      notifyError(e, '总结失败')
    } finally {
      setLoading(false)
    }
  }, [file, text, mode])

  const copy = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(output)
      notify({ kind: 'success', message: '已复制' })
    } catch (e) {
      notifyError(e, '复制失败')
    }
  }, [output])

  return (
    <div className="min-h-0 flex-1 overflow-auto px-6 pb-6">
      <div className="mx-auto w-full max-w-5xl">
        <p className="mb-3 text-xs text-muted-foreground">
          上传 PDF / Word / txt，或直接粘贴文本，AI 给出摘要 / 要点 / 合同风险点。仅依据原文，不编造。
        </p>

        <div className="mb-3">
          <Segmented disabled={loading} label="模式" onChange={setMode} options={MODES} value={mode} />
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {/* 左：来源（上传文件 或 粘贴文本） */}
          <div className="flex min-h-0 flex-col">
            <div className="mb-1 flex items-center gap-2">
              <span className="text-xs font-medium text-muted-foreground">来源</span>
              <input accept={ACCEPT} className="hidden" onChange={onPick} ref={fileRef} type="file" />
              <Button disabled={loading} onClick={() => fileRef.current?.click()} size="xs" type="button" variant="ghost">
                <Codicon className="mr-1" name="cloud-upload" size="0.75rem" />
                上传文件
              </Button>
              {file && (
                <span className="flex items-center gap-1 rounded bg-muted px-1.5 py-0.5 text-[0.7rem] text-foreground">
                  <Codicon name="file" size="0.7rem" />
                  <span className="max-w-40 truncate">{file.name}</span>
                  <button aria-label="移除文件" onClick={() => setFile(null)} type="button">
                    <Codicon className="hover:text-red-500" name="close" size="0.7rem" />
                  </button>
                </span>
              )}
            </div>
            <textarea
              className="h-72 w-full resize-none rounded-lg border border-(--ui-stroke-tertiary) bg-background p-3 text-sm leading-relaxed text-foreground outline-none focus:border-(--theme-primary) disabled:opacity-50"
              disabled={loading || !!file}
              onChange={e => setText(e.target.value)}
              placeholder={file ? '已选文件，将优先总结文件内容（清除文件可改用粘贴文本）' : '把要总结的长文/合同内容粘贴到这里…'}
              value={file ? '' : text}
            />
          </div>

          {/* 右：总结结果 */}
          <div className="flex min-h-0 flex-col">
            <div className="mb-1 flex items-center justify-between">
              <span className="text-xs font-medium text-muted-foreground">结果</span>
              {output && (
                <Button onClick={() => void copy()} size="xs" type="button" variant="ghost">
                  <Codicon className="mr-1" name="copy" size="0.75rem" />
                  复制
                </Button>
              )}
            </div>
            <div className="h-72 w-full overflow-auto whitespace-pre-wrap rounded-lg border border-(--ui-stroke-tertiary) bg-muted/30 p-3 text-sm leading-relaxed text-foreground">
              {output || <span className="text-muted-foreground">结果会显示在这里。</span>}
            </div>
          </div>
        </div>

        <div className="mt-3">
          <Button disabled={loading} onClick={() => void run()} size="sm" type="button" variant="secondary">
            {loading ? (
              <>
                <Codicon className="mr-1" name="loading" size="0.85rem" spinning />
                总结中…（长文需多步，请稍候）
              </>
            ) : (
              <>
                <Codicon className="mr-1" name="sparkle" size="0.85rem" />
                生成总结
              </>
            )}
          </Button>
        </div>
      </div>
    </div>
  )
}
