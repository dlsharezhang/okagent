// Ok Agent: 工具 ·「录音转文字（自动会议纪要）」—— 上传音频/视频 → 本地 whisper 转写 → 可选整理成纪要。
// 后端 office.transcribe（复用 tools/transcription_tools，实例 provider=local→faster-whisper）。
import type * as React from 'react'
import { useCallback, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { readFileBase64, transcribeAudio, type TranscribeResult } from '@/lib/office-tools'
import { notify, notifyError } from '@/store/notifications'

import { Segmented } from './segmented'

type OutMode = 'minutes' | 'raw'

const OUTPUT: { id: OutMode; label: string }[] = [
  { id: 'minutes', label: '会议纪要 + 原文' },
  { id: 'raw', label: '仅转写文字' }
]

export function MeetingView() {
  const [file, setFile] = useState<File | null>(null)
  const [out, setOut] = useState<OutMode>('minutes')
  const [result, setResult] = useState<TranscribeResult | null>(null)
  const [loading, setLoading] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)

  const onPick = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]

    if (f) {
      setFile(f)
      setResult(null)
    }

    e.target.value = ''
  }

  const run = useCallback(async () => {
    if (!file) {
      notify({ kind: 'error', message: '请先上传音频或视频文件' })

      return
    }

    setLoading(true)

    try {
      setResult(await transcribeAudio({ filename: file.name, dataB64: await readFileBase64(file), minutes: out === 'minutes' }))
    } catch (e) {
      notifyError(e, '转写失败')
    } finally {
      setLoading(false)
    }
  }, [file, out])

  const copy = async (s: string) => {
    try {
      await navigator.clipboard.writeText(s)
      notify({ kind: 'success', message: '已复制' })
    } catch (e) {
      notifyError(e, '复制失败')
    }
  }

  const showMinutes = out === 'minutes'

  return (
    <div className="min-h-0 flex-1 overflow-auto px-6 pb-6">
      <div className="mx-auto w-full max-w-5xl">
        <p className="mb-3 text-xs text-muted-foreground">
          上传会议录音 / 视频，本地转写成文字并可自动整理成会议纪要。音频不出本机（私有化）。
        </p>

        <div className="mb-3 flex flex-wrap items-center gap-3">
          <Segmented disabled={loading} label="输出" onChange={setOut} options={OUTPUT} value={out} />
          <input accept="audio/*,video/*" className="hidden" onChange={onPick} ref={fileRef} type="file" />
          <Button disabled={loading} onClick={() => fileRef.current?.click()} size="xs" type="button" variant="ghost">
            <Codicon className="mr-1" name="cloud-upload" size="0.75rem" />
            上传录音/视频
          </Button>
          {file && (
            <span className="flex items-center gap-1 rounded bg-muted px-1.5 py-0.5 text-[0.7rem] text-foreground">
              <Codicon name="file-media" size="0.7rem" />
              <span className="max-w-48 truncate">{file.name}</span>
              <button aria-label="移除" onClick={() => setFile(null)} type="button">
                <Codicon className="hover:text-red-500" name="close" size="0.7rem" />
              </button>
            </span>
          )}
        </div>

        <Button disabled={loading} onClick={() => void run()} size="sm" type="button" variant="secondary">
          {loading ? (
            <>
              <Codicon className="mr-1" name="loading" size="0.85rem" spinning />
              转写中…（按音频长度，首次需下载模型会更久）
            </>
          ) : (
            <>
              <Codicon className="mr-1" name="sparkle" size="0.85rem" />
              开始转写
            </>
          )}
        </Button>

        {result && (
          <div className={`mt-4 grid grid-cols-1 gap-3 ${showMinutes ? 'md:grid-cols-2' : ''}`}>
            <div className="flex min-h-0 flex-col">
              <div className="mb-1 flex items-center justify-between">
                <span className="text-xs font-medium text-muted-foreground">
                  转写原文{result.provider ? ` · ${result.provider}` : ''}
                </span>
                <Button onClick={() => void copy(result.transcript)} size="xs" type="button" variant="ghost">
                  <Codicon className="mr-1" name="copy" size="0.75rem" />
                  复制
                </Button>
              </div>
              <div className="h-80 w-full overflow-auto whitespace-pre-wrap rounded-lg border border-(--ui-stroke-tertiary) bg-muted/30 p-3 text-sm leading-relaxed text-foreground">
                {result.transcript}
              </div>
            </div>

            {showMinutes && (
              <div className="flex min-h-0 flex-col">
                <div className="mb-1 flex items-center justify-between">
                  <span className="text-xs font-medium text-muted-foreground">会议纪要</span>
                  {result.minutes && (
                    <Button onClick={() => void copy(result.minutes ?? '')} size="xs" type="button" variant="ghost">
                      <Codicon className="mr-1" name="copy" size="0.75rem" />
                      复制
                    </Button>
                  )}
                </div>
                <div className="h-80 w-full overflow-auto whitespace-pre-wrap rounded-lg border border-(--ui-stroke-tertiary) bg-muted/30 p-3 text-sm leading-relaxed text-foreground">
                  {result.minutes || (
                    <span className="text-muted-foreground">{result.minutes_error || '纪要生成中…'}</span>
                  )}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
