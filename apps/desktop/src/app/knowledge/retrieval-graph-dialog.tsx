// 检索链路分析（任务 #21，v3 三列检查器）：输入问题 → 跑 kb.explain_search →
// 观察 BM25 + 向量语义如何召回、RRF 融合、排序、入选上下文并送入大模型。
//
// 三列：检索流程(各阶段真实条数/耗时) · 命中片段(排序卡片，词法命中词高亮、
// 入选标记) · 片段详情(来源文档 / 命中方式 / 原文上下文 / 发送给模型的内容)。
// 底部：大模型上下文预览（拼装文本 + token 估算）。数据全部来自后端 explain_search
// 真实 trace（与真实问答 search_pipeline 由测试钉住一致）。route 字段如实标注该库
// 实际走全文注入还是检索，避免"小库也按此链路筛选"的误导。
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { useI18n } from '@/i18n'
import { explainKb, type KbDocument, type KbExplain, type KbExplainResult, type KbInfo, listKbDocs } from '@/lib/kb'
import { cn } from '@/lib/utils'
import { notifyError } from '@/store/notifications'

type Signal = 'both' | 'lexical' | 'vector'
type KbCopy = ReturnType<typeof useI18n>['t']['knowledge']

const SIGNAL_COLOR: Record<Signal, string> = {
  both: '#10b981',
  lexical: '#0ea5e9',
  vector: '#a855f7'
}

function signalOf(r: KbExplainResult): Signal {
  const lex = r.bm25_score > 0
  const vec = r.vector_score > 0

  return lex && vec ? 'both' : lex ? 'lexical' : 'vector'
}

function signalLabel(sig: Signal, t: KbCopy): string {
  return sig === 'both' ? t.signalBoth : sig === 'lexical' ? t.signalLexical : t.signalVector
}

function basename(path: string): string {
  const parts = path.split(/[\\/]/)

  return parts[parts.length - 1] || path
}

function formatSize(bytes: number): string {
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  }

  if (bytes >= 1024) {
    return `${(bytes / 1024).toFixed(0)} KB`
  }

  return `${bytes} B`
}

// 在文本里把词法命中词高亮（子串匹配，按长度降序避免短词吃掉长词）
function highlight(text: string, terms: string[]): React.ReactNode {
  if (terms.length === 0) {
    return text
  }

  const escaped = [...new Set(terms)].filter(Boolean).sort((a, b) => b.length - a.length).map(t => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))

  if (escaped.length === 0) {
    return text
  }

  const re = new RegExp(`(${escaped.join('|')})`, 'gi')
  const parts = text.split(re)

  return parts.map((p, i) =>
    i % 2 === 1 ? (
      <mark className="rounded-sm bg-(--ui-accent)/20 px-0.5 text-(--ui-accent)" key={i}>
        {p}
      </mark>
    ) : (
      <span key={i}>{p}</span>
    )
  )
}

interface Props {
  kb: KbInfo | null
  open: boolean
  onClose: () => void
}

export function RetrievalGraphDialog({ kb, open, onClose }: Props) {
  const { t } = useI18n()
  const k = t.knowledge
  const [query, setQuery] = useState('')
  const [data, setData] = useState<KbExplain | null>(null)
  const [loading, setLoading] = useState(false)
  const [tab, setTab] = useState<'explain' | 'debug'>('explain')
  const [picked, setPicked] = useState(0)
  const [docs, setDocs] = useState<KbDocument[]>([])
  const lastKb = useRef<string | null>(null)

  // 切库时清空
  if (kb && lastKb.current !== kb.name) {
    lastKb.current = kb.name

    if (data !== null) {
      setData(null)
    }
  }

  // 拉文档元数据（类型/大小/更新时间），供片段详情的"来源文档"展示
  useEffect(() => {
    if (!open || !kb) {
      return
    }

    let alive = true
    void listKbDocs(kb.name)
      .then(d => alive && setDocs(d))
      .catch(() => {})

    return () => {
      alive = false
    }
  }, [open, kb])

  const docByName = useMemo(() => {
    const m = new Map<string, KbDocument>()

    for (const d of docs) {
      m.set(d.name, d)
      m.set(basename(d.path), d)
    }

    return m
  }, [docs])

  const run = useCallback(async () => {
    const q = query.trim()

    if (!kb || !q) {
      return
    }

    setLoading(true)

    try {
      const res = await explainKb(kb.name, q, 8)
      setData(res)
      setPicked(0)
    } catch (err) {
      notifyError(err, k.retrievalFailed)
      setData(null)
    } finally {
      setLoading(false)
    }
  }, [kb, query, k])

  const stageMap = useMemo(() => {
    const m: Record<string, { count: number; ms: number }> = {}

    for (const s of data?.trace.stages ?? []) {
      m[s.id] = { count: s.count, ms: s.ms }
    }

    return m
  }, [data])

  return (
    <Dialog onOpenChange={o => !o && onClose()} open={open}>
      <DialogContent className="max-w-[1080px]">
        <DialogHeader>
          <DialogTitle>
            {k.analysisTitle}
            {kb ? <span className="ml-2 text-xs font-normal text-(--ui-text-tertiary)">{kb.name}</span> : null}
          </DialogTitle>
          <DialogDescription>{k.analysisSubtitle}</DialogDescription>
        </DialogHeader>

        <div className="flex items-center gap-2">
          <Input
            autoFocus
            onChange={e => setQuery(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter') {
                void run()
              }
            }}
            placeholder={k.retrievalPlaceholder}
            value={query}
          />
          <Button disabled={loading || !query.trim()} onClick={() => void run()} type="button">
            {loading ? (
              <>
                <Codicon name="loading" size="0.875rem" spinning /> {k.retrievalRunning}
              </>
            ) : (
              k.retrievalRun
            )}
          </Button>
        </div>

        {data === null ? (
          <EmptyState text={k.retrievalIdle} />
        ) : data.results.length === 0 ? (
          <EmptyState text={k.retrievalEmpty} />
        ) : (
          <>
            {/* 路由如实标注 */}
            <div
              className={cn(
                'flex items-start gap-1.5 rounded-md px-3 py-2 text-[0.7rem] leading-snug',
                data.route.actual === 'fulltext'
                  ? 'bg-amber-500/10 text-amber-700 dark:text-amber-400'
                  : 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-400'
              )}
            >
              <Codicon name={data.route.actual === 'fulltext' ? 'warning' : 'info'} size="0.8rem" />
              <span>{data.route.actual === 'fulltext' ? k.routeFulltextWarn : k.routeRetrievalNote}</span>
            </div>

            <StatsStrip ctx={data.context} stage={stageMap} t={k} totalMs={data.trace.total_ms} />

            <div className="inline-flex rounded-md border border-(--stroke-nous) p-0.5 text-xs">
              <TabButton active={tab === 'explain'} label={k.tabExplain} onClick={() => setTab('explain')} />
              <TabButton active={tab === 'debug'} label={k.tabDebug} onClick={() => setTab('debug')} />
            </div>

            {tab === 'explain' ? (
              <div className="grid grid-cols-[210px_minmax(0,1fr)_300px] gap-3">
                <Flow ctx={data.context} query={data.query} stage={stageMap} t={k} />
                <HitList
                  docByName={docByName}
                  onPick={setPicked}
                  picked={picked}
                  results={data.results}
                  t={k}
                />
                <Detail doc={pickedDoc(data.results, picked, docByName)} result={data.results[picked]} t={k} />
              </div>
            ) : (
              <DebugView results={data.results} t={k} />
            )}

            <ContextFooter ctx={data.context} t={k} />
          </>
        )}

        <p className="text-[0.7rem] leading-snug text-(--ui-text-tertiary)">{k.retrievalNote}</p>
      </DialogContent>
    </Dialog>
  )
}

function pickedDoc(results: KbExplainResult[], idx: number, docByName: Map<string, KbDocument>) {
  const r = results[idx]

  if (!r) {
    return undefined
  }

  return docByName.get(basename(r.source))
}

function TabButton({ active, label, onClick }: { active: boolean; label: string; onClick: () => void }) {
  return (
    <button
      className={cn(
        'rounded px-2.5 py-1 transition-colors',
        active ? 'bg-(--ui-accent) text-white' : 'text-(--ui-text-tertiary) hover:text-foreground'
      )}
      onClick={onClick}
      type="button"
    >
      {label}
    </button>
  )
}

function EmptyState({ text }: { text: string }) {
  return (
    <div className="grid min-h-44 place-items-center rounded-lg border border-dashed border-(--stroke-nous) px-6 text-center text-xs text-muted-foreground">
      {text}
    </div>
  )
}

function StatsStrip({
  stage,
  totalMs,
  ctx,
  t
}: {
  stage: Record<string, { count: number; ms: number }>
  totalMs: number
  ctx: KbExplain['context']
  t: KbCopy
}) {
  const cards: { icon: string; label: string; value: string; tint: string }[] = [
    { icon: 'symbol-keyword', label: t.statBm25, value: t.unitItems(stage.bm25?.count ?? 0), tint: '#0ea5e9' },
    { icon: 'type-hierarchy-sub', label: t.statVector, value: t.unitItems(stage.vector?.count ?? 0), tint: '#a855f7' },
    { icon: 'merge', label: t.statRrf, value: t.unitItems(stage.rrf?.count ?? 0), tint: '#10b981' },
    { icon: 'inbox', label: t.statSelected, value: t.unitItems(ctx.segment_count), tint: '#f59e0b' },
    { icon: 'watch', label: t.statTime, value: `${Math.round(totalMs)}ms`, tint: '#64748b' }
  ]

  return (
    <div className="grid grid-cols-5 gap-2">
      {cards.map(c => (
        <div className="rounded-lg border border-(--stroke-nous) px-3 py-2" key={c.label}>
          <div className="flex items-center gap-1 text-[0.65rem] text-(--ui-text-tertiary)">
            <Codicon name={c.icon} size="0.75rem" style={{ color: c.tint }} />
            {c.label}
          </div>
          <div className="mt-0.5 text-base font-semibold tabular-nums">{c.value}</div>
        </div>
      ))}
    </div>
  )
}

function Flow({
  query,
  stage,
  ctx,
  t
}: {
  query: string
  stage: Record<string, { count: number; ms: number }>
  ctx: KbExplain['context']
  t: KbCopy
}) {
  const fmt = (id: string) => {
    const s = stage[id]

    return s ? `${t.unitItems(s.count)} · ${s.ms}ms` : ''
  }

  const steps = [
    { icon: 'account', title: t.flowStepQuestion, sub: query },
    { icon: 'symbol-keyword', title: t.flowStepBm25, sub: fmt('bm25') },
    { icon: 'type-hierarchy-sub', title: t.flowStepVector, sub: fmt('vector') },
    { icon: 'merge', title: t.flowStepRrf, sub: fmt('rrf') },
    { icon: 'filter', title: t.flowStepTopk, sub: t.unitItems(stage.topk?.count ?? 0) },
    { icon: 'sparkle', title: t.flowStepModel, sub: t.tokensApprox(ctx.approx_tokens) }
  ]

  return (
    <div className="rounded-lg border border-(--stroke-nous) p-2.5">
      <div className="mb-2 text-xs font-medium">{t.flowTitle}</div>
      <ol className="space-y-1">
        {steps.map((s, i) => (
          <li className="flex gap-2" key={s.title}>
            <div className="flex flex-col items-center">
              <span className="flex size-6 items-center justify-center rounded-full bg-(--ui-chat-bubble-background) text-(--ui-accent)">
                <Codicon name={s.icon} size="0.8rem" />
              </span>
              {i < steps.length - 1 && <span className="my-0.5 w-px flex-1 bg-(--stroke-nous)" />}
            </div>
            <div className="min-w-0 pb-1.5">
              <div className="truncate text-[0.72rem] font-medium">{s.title}</div>
              {s.sub && <div className="truncate text-[0.65rem] text-(--ui-text-tertiary)">{s.sub}</div>}
            </div>
          </li>
        ))}
      </ol>
    </div>
  )
}

function HitList({
  results,
  picked,
  onPick,
  docByName,
  t
}: {
  results: KbExplainResult[]
  picked: number
  onPick: (i: number) => void
  docByName: Map<string, KbDocument>
  t: KbCopy
}) {
  return (
    <div className="rounded-lg border border-(--stroke-nous) p-2">
      <div className="mb-1.5 flex items-center justify-between px-1">
        <span className="text-xs font-medium">{t.hitsTitle}</span>
        <span className="text-[0.65rem] text-(--ui-text-tertiary)">{t.sortByScore}</span>
      </div>
      <div className="max-h-[44vh] space-y-1.5 overflow-y-auto pr-1">
        {results.map((r, i) => {
          const sig = signalOf(r)
          const active = picked === i
          const doc = docByName.get(basename(r.source))

          return (
            <button
              className={cn(
                'block w-full rounded-lg border p-2 text-left transition-colors',
                active ? 'border-(--ui-accent) bg-(--ui-accent)/5' : 'border-(--stroke-nous) hover:bg-(--ui-chat-bubble-background)'
              )}
              key={`${r.source}-${i}`}
              onClick={() => onPick(i)}
              type="button"
            >
              <div className="flex items-center gap-1.5">
                <span
                  className="inline-flex size-4 shrink-0 items-center justify-center rounded text-[0.65rem] font-semibold text-white"
                  style={{ background: SIGNAL_COLOR[sig] }}
                >
                  {i + 1}
                </span>
                <span
                  className="rounded px-1 text-[0.6rem] font-semibold text-white"
                  style={{ background: SIGNAL_COLOR[sig] }}
                >
                  {signalLabel(sig, t)}
                </span>
                {r.selected && (
                  <span className="rounded bg-(--ui-accent)/15 px-1 text-[0.6rem] text-(--ui-accent)">{t.selectedBadge}</span>
                )}
                <span className="ml-auto text-[0.65rem] tabular-nums text-(--ui-text-tertiary)">
                  {t.scoreCombined} {r.combined_score.toFixed(2)}
                </span>
              </div>
              <div className="mt-1 truncate text-xs font-medium">{r.title || basename(r.source)}</div>
              <div className="truncate text-[0.65rem] text-(--ui-text-tertiary)">
                {doc?.name ?? basename(r.source)}
                {r.chapter ? ` · ${r.chapter}` : ''}
                {r.article ? ` · ${r.article}` : ''}
              </div>
              <p className="mt-0.5 line-clamp-2 text-[0.7rem] leading-snug text-foreground/80">
                {highlight(r.excerpt, r.lexical_terms)}
              </p>
            </button>
          )
        })}
      </div>
    </div>
  )
}

function Detail({ result, doc, t }: { result: KbExplainResult | undefined; doc: KbDocument | undefined; t: KbCopy }) {
  if (!result) {
    return (
      <div className="grid place-items-center rounded-lg border border-(--stroke-nous) p-4 text-center text-[0.7rem] text-(--ui-text-tertiary)">
        {t.noSelection}
      </div>
    )
  }

  const sig = signalOf(result)

  return (
    <div className="max-h-[44vh] space-y-3 overflow-y-auto rounded-lg border border-(--stroke-nous) p-2.5">
      <div>
        <div className="text-[0.65rem] text-(--ui-text-tertiary)">{t.detailSource}</div>
        <div className="mt-0.5 flex items-start gap-1.5">
          <Codicon className="mt-0.5 shrink-0 text-(--ui-text-tertiary)" name="file" size="0.8rem" />
          <div className="min-w-0">
            <div className="break-words text-xs font-medium">{doc?.name ?? basename(result.source)}</div>
            {doc && (
              <div className="mt-0.5 text-[0.62rem] text-(--ui-text-tertiary)">
                {t.docType} {doc.type || '—'} · {t.docSize} {formatSize(doc.size)}
                {doc.modified ? ` · ${t.docUpdated} ${new Date(doc.modified * 1000).toLocaleDateString()}` : ''}
              </div>
            )}
            {(result.chapter || result.article) && (
              <div className="mt-1 flex items-center gap-1 text-[0.62rem] text-(--ui-accent)">
                <Codicon name="list-tree" size="0.62rem" />
                {t.detailChapter}：{[result.chapter, result.article].filter(Boolean).join(' › ')}
              </div>
            )}
          </div>
        </div>
      </div>

      <div>
        <div className="text-[0.65rem] text-(--ui-text-tertiary)">{t.detailHitWay}</div>
        <div className="mt-1 space-y-1">
          {result.lexical_terms.length > 0 && (
            <div className="flex flex-wrap items-center gap-1">
              <span className="rounded px-1 text-[0.6rem] font-semibold text-white" style={{ background: SIGNAL_COLOR.lexical }}>
                {t.signalLexical}
              </span>
              {result.lexical_terms.map(term => (
                <span className="rounded bg-(--ui-chat-bubble-background) px-1 text-[0.65rem]" key={term}>
                  {term}
                </span>
              ))}
            </div>
          )}
          {result.vector_score > 0 && (
            <div className="flex items-center gap-1">
              <span className="rounded px-1 text-[0.6rem] font-semibold text-white" style={{ background: SIGNAL_COLOR.vector }}>
                {t.signalVector}
              </span>
              <span className="text-[0.65rem] text-(--ui-text-tertiary)">
                {t.semanticSimilarity} {result.vector_score.toFixed(2)}
              </span>
            </div>
          )}
        </div>
      </div>

      <div>
        <div className="text-[0.65rem] text-(--ui-text-tertiary)">{t.detailContext}</div>
        <p className="mt-1 whitespace-pre-wrap rounded bg-(--ui-chat-bubble-background) p-2 text-[0.7rem] leading-relaxed">
          {highlight(result.full_text, result.lexical_terms)}
        </p>
      </div>

      <div className="flex items-center gap-1 text-[0.62rem] text-(--ui-text-tertiary)">
        <span className="inline-block size-2 rounded-full" style={{ background: SIGNAL_COLOR[sig] }} />
        {signalLabel(sig, t)} · {t.scoreCombined} {result.combined_score.toFixed(3)}
      </div>
    </div>
  )
}

function DebugView({ results, t }: { results: KbExplainResult[]; t: KbCopy }) {
  return (
    <div className="max-h-[46vh] overflow-auto rounded-lg border border-(--stroke-nous)">
      <table className="w-full text-[0.68rem]">
        <thead className="sticky top-0 bg-(--ui-chat-bubble-background) text-(--ui-text-tertiary)">
          <tr>
            <th className="px-2 py-1 text-left">#</th>
            <th className="px-2 py-1 text-left">{t.detailSource}</th>
            <th className="px-2 py-1 text-right">{t.scoreCombined}</th>
            <th className="px-2 py-1 text-right">BM25</th>
            <th className="px-2 py-1 text-right">{t.signalVector}</th>
            <th className="px-2 py-1 text-center">{t.selectedBadge}</th>
          </tr>
        </thead>
        <tbody>
          {results.map((r, i) => (
            <tr className="border-t border-(--stroke-nous)" key={`${r.source}-${i}`}>
              <td className="px-2 py-1">{i + 1}</td>
              <td className="max-w-[18rem] truncate px-2 py-1">{r.title || basename(r.source)}</td>
              <td className="px-2 py-1 text-right tabular-nums">{r.combined_score.toFixed(4)}</td>
              <td className="px-2 py-1 text-right tabular-nums">{r.bm25_score.toFixed(2)}</td>
              <td className="px-2 py-1 text-right tabular-nums">{r.vector_score.toFixed(2)}</td>
              <td className="px-2 py-1 text-center">{r.selected ? '✓' : ''}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function ContextFooter({ ctx, t }: { ctx: KbExplain['context']; t: KbCopy }) {
  const [open, setOpen] = useState(false)

  return (
    <div className="rounded-lg border border-(--stroke-nous)">
      <button
        className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs"
        onClick={() => setOpen(o => !o)}
        type="button"
      >
        <Codicon className="text-(--ui-accent)" name="sparkle" size="0.8rem" />
        <span className="font-medium">{t.contextPreviewTitle}</span>
        <span className="text-[0.7rem] text-(--ui-text-tertiary)">{t.contextSummary(ctx.segment_count, ctx.approx_tokens)}</span>
        <span className="ml-auto flex items-center gap-1 text-[0.7rem] text-(--ui-accent)">
          <Codicon name={open ? 'chevron-down' : 'chevron-right'} size="0.7rem" />
          {open ? t.collapseView : t.expandView}
        </span>
      </button>
      {open && (
        <pre className="max-h-48 overflow-auto whitespace-pre-wrap border-t border-(--stroke-nous) p-3 text-[0.7rem] leading-relaxed text-foreground">
          {ctx.text}
        </pre>
      )}
    </div>
  )
}
