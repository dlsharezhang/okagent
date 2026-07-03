// Ok Agent 引用卡片（#27）：答案下方展示"模型标注/可见的依据片段"。
// 实时 MVP：仅当前会话刚生成的、带知识库的答案显示（按 sessionId 认领 $pendingKbTurns）；
// 历史消息不显示（kb_name 未随消息持久化，见 store/kb.ts）。
// 诚实语义：这是"模型标注的依据块"，非"系统验证的事实依据"。
// 编号一致性：citationsKb 返回的块编号 = build_kb_context 注入的 [n]（同走
// _select_injected），故答案里的 [n] 能精确映射到下方卡片。
// TODO(i18n)：文案暂中文硬编码，后续随汉化体系补 key。
import { useEffect, useMemo, useState, type FC, type ReactNode } from 'react'
import { useStore } from '@nanostores/react'

import { citationsKb, type KbCitation } from '@/lib/kb'
import { $pendingKbTurns, consumePendingKbTurn } from '@/store/kb'
import { evidenceRanges } from './kb-citation-evidence'

// 模块级：messageId → 本轮认领的 {kb, query}。重启清空（实时语义）。
const claimedTurns = new Map<string, { kb: string; query: string }>()

function parseCitedIndexes(text: string): number[] {
  const seen = new Set<number>()
  const re = /\[(\d{1,2})\]/g
  let m: RegExpExecArray | null
  while ((m = re.exec(text)) !== null) {
    seen.add(Number(m[1]))
  }
  return [...seen]
}

// 按区间在块原文上渲染高亮。
function renderRanges(block: string, ranges: Array<[number, number]>) {
  if (ranges.length === 0) {
    return block
  }
  const out: ReactNode[] = []
  let pos = 0
  ranges.forEach(([s, e], i) => {
    if (s > pos) {
      out.push(block.slice(pos, s))
    }
    out.push(
      <mark key={i} className="rounded-sm bg-amber-300/50 px-0.5 font-medium text-foreground">
        {block.slice(s, e)}
      </mark>
    )
    pos = e
  })
  if (pos < block.length) {
    out.push(block.slice(pos))
  }
  return out
}

export const KbCitationFooter: FC<{
  messageId: string
  messageText: string
  createdAt?: number | Date
  sessionId?: string | null
}> = ({ messageId, messageText, createdAt, sessionId }) => {
  // 按 sessionId 取本会话的待认领轮——避免多会话同时提问时跨会话串库（实测）。
  const turns = useStore($pendingKbTurns)
  const pending = sessionId ? turns[sessionId] : undefined
  const [cites, setCites] = useState<KbCitation[] | null>(null)
  const [open, setOpen] = useState(false)

  // 认领：把"本次提问的 {库,问题}"绑定到本轮答案消息（幂等）。两道门，缺一不可（实测踩坑）：
  // 1) 不死等整轮 status complete——agent 模式（如 GPT-5.5）答完文本后 status 可能长时间
  //    running（后续工具/思考），死等会导致卡片永不出现；
  // 2) 必须排除"恢复的历史消息"——否则当场提问时 pending 变化会触发已挂载历史消息的认领
  //    effect，被历史消息抢走 pending、真正的新答案反而认领不到。用消息创建时间门控：
  //    只认领"本次提问时刻之后创建"的消息。
  useEffect(() => {
    if (!messageId || !sessionId || !pending || claimedTurns.has(messageId)) {
      return
    }
    const createdMs = createdAt ? new Date(createdAt).getTime() : Date.now()
    if (createdMs < pending.at - 3000) {
      return // 历史消息（创建于本次提问之前），不认领
    }
    const turn = consumePendingKbTurn(sessionId)
    if (turn) {
      claimedTurns.set(messageId, turn)
    }
  }, [messageId, sessionId, pending, createdAt])

  const turn = claimedTurns.get(messageId)

  // 拉取本轮真实注入的命中块（编号与答案里的 [n] 一致）。
  useEffect(() => {
    if (!turn) {
      return
    }
    let alive = true
    citationsKb(turn.kb, turn.query)
      .then(res => {
        // retrieval=命中块、fulltext=整库文档；都交给证据过滤（evidenceRanges）决定展示哪些
        if (alive) {
          setCites(res.citations)
        }
      })
      .catch(() => {
        if (alive) {
          setCites([])
        }
      })
    return () => {
      alive = false
    }
  }, [turn])

  const cited = useMemo(() => parseCitedIndexes(messageText), [messageText])
  // 每个命中块算"与答案的公共证据片段"；只保留有证据的块——过滤检索召回的无关噪音块，
  // 让卡片只展示"答案确实引用了的来源"。
  const withEv = useMemo(
    () =>
      (cites ?? [])
        .map(c => ({ cite: c, ranges: evidenceRanges(c.excerpt, messageText) }))
        .filter(x => x.ranges.length > 0),
    [cites, messageText]
  )

  if (!turn || withEv.length === 0) {
    return null // 命中块都不含答案出处（大库召回未命中/答案来自完整文档）→ 不拿无关块充数
  }

  // 模型标了 [n] 则进一步只取被引用的块（仍须有证据）。
  const byCited = cited.length > 0 ? withEv.filter(x => cited.includes(x.cite.index)) : []
  const shown = byCited.length > 0 ? byCited : withEv

  return (
    <div className="mt-2 text-[0.78rem] text-muted-foreground" data-slot="kb-citation-footer">
      <button
        type="button"
        className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 hover:text-foreground"
        onClick={() => setOpen(o => !o)}
      >
        <span>📎 引用来源 {shown.length} 段</span>
        <span aria-hidden="true">{open ? '▾' : '▸'}</span>
      </button>
      {open && (
        <ul className="mt-1 flex flex-col gap-1.5 border-l-2 border-border pl-2">
          {shown.map(({ cite: c, ranges }) => (
            <li key={c.index} className="flex flex-col gap-0.5">
              <span className="font-medium text-foreground/90">
                [{c.index}] {c.source}
                {c.path ? <span className="text-muted-foreground"> › {c.path}</span> : null}
                {c.source_url ? (
                  <a
                    className="ml-1.5 font-normal text-[#3b82f6] hover:underline"
                    href={c.source_url}
                    onClick={e => e.stopPropagation()}
                    rel="noreferrer"
                    target="_blank"
                  >
                    ↗ 原文
                  </a>
                ) : null}
              </span>
              <span className="block max-h-52 overflow-y-auto whitespace-pre-wrap rounded bg-muted/30 p-1.5 text-muted-foreground">
                {renderRanges(c.excerpt, ranges)}
              </span>
              {c.doc_note ? (
                <span className="text-[0.72rem] text-muted-foreground/80">效力说明：{c.doc_note}</span>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      <div className="mt-0.5 text-[0.68rem] text-muted-foreground/60">
        高亮为答案引用的依据片段，仅供溯源核对
      </div>
    </div>
  )
}
