// Ok Agent: 工具 ·「邮件/周报润色」—— 口语草稿 → 专业得体的邮件/周报/文本。
// 纯 call_llm（office.polish），是工具模块最轻的「打样」，立后续工具的样式模板。
import { useCallback, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import {
  type PolishKind,
  type PolishLang,
  type PolishLength,
  type PolishOptions,
  type PolishTone,
  polishText
} from '@/lib/office-tools'
import { notify, notifyError } from '@/store/notifications'

import { Segmented } from './segmented'

// 四组风格选项（中文标签）。
const KINDS: { id: PolishKind; label: string }[] = [
  { id: 'email', label: '邮件' },
  { id: 'weekly', label: '周报' },
  { id: 'general', label: '通用' }
]
const TONES: { id: PolishTone; label: string }[] = [
  { id: 'formal', label: '正式' },
  { id: 'friendly', label: '亲切' },
  { id: 'concise', label: '简洁' }
]
const LENGTHS: { id: PolishLength; label: string }[] = [
  { id: 'keep', label: '篇幅不变' },
  { id: 'shorter', label: '更精简' },
  { id: 'expand', label: '适度展开' }
]
const LANGS: { id: PolishLang; label: string }[] = [
  { id: 'keep', label: '原语言' },
  { id: 'zh', label: '中文' },
  { id: 'en', label: '英文' }
]

export function PolishView() {
  const [input, setInput] = useState('')
  const [output, setOutput] = useState('')
  const [opts, setOpts] = useState<PolishOptions>({ kind: 'email', tone: 'formal', length: 'keep', lang: 'keep' })
  const [loading, setLoading] = useState(false)

  const set = <K extends keyof PolishOptions>(k: K) => (v: PolishOptions[K]) =>
    setOpts(prev => ({ ...prev, [k]: v }))

  const run = useCallback(async () => {
    const t = input.trim()

    if (!t) {
      notify({ kind: 'error', message: '请输入要润色的内容' })

      return
    }

    setLoading(true)

    try {
      setOutput(await polishText(t, opts))
    } catch (e) {
      notifyError(e, '润色失败')
    } finally {
      setLoading(false)
    }
  }, [input, opts])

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
          把口语化草稿润色成专业得体的邮件 / 周报 / 文本。保留原意与关键信息（数字、人名、日期不改不编）。
        </p>

        <div className="mb-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
          <Segmented disabled={loading} label="类型" onChange={set('kind')} options={KINDS} value={opts.kind} />
          <Segmented disabled={loading} label="语气" onChange={set('tone')} options={TONES} value={opts.tone} />
          <Segmented disabled={loading} label="篇幅" onChange={set('length')} options={LENGTHS} value={opts.length} />
          <Segmented disabled={loading} label="语言" onChange={set('lang')} options={LANGS} value={opts.lang} />
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {/* 左：草稿输入 */}
          <div className="flex min-h-0 flex-col">
            <div className="mb-1 text-xs font-medium text-muted-foreground">草稿</div>
            <textarea
              className="h-72 w-full resize-none rounded-lg border border-(--ui-stroke-tertiary) bg-background p-3 text-sm leading-relaxed text-foreground outline-none focus:border-(--theme-primary)"
              disabled={loading}
              onChange={e => setInput(e.target.value)}
              placeholder="把要发的邮件/周报先随手写下来，例：领导我这周把知识库的事弄完了，下周想搞下工具模块…"
              value={input}
            />
          </div>

          {/* 右：润色结果 */}
          <div className="flex min-h-0 flex-col">
            <div className="mb-1 flex items-center justify-between">
              <span className="text-xs font-medium text-muted-foreground">润色结果</span>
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
                润色中…
              </>
            ) : (
              <>
                <Codicon className="mr-1" name="sparkle" size="0.85rem" />
                润色
              </>
            )}
          </Button>
        </div>
      </div>
    </div>
  )
}
