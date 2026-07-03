// Ok Agent: composer knowledge-base selection. Read by the composer chip
// (render) and by prompt submission (non-render, via $selectedKb.get()).
// Empty string means "no knowledge base".
//
// Persisted to localStorage: the selection survives app restarts. Without
// this, a dev-stack/app restart silently reset the atom to '' while users
// assumed their KB was still selected — turns went out without the
// knowledge_base param and the gateway skipped retrieval entirely.
import { atom, map } from 'nanostores'

const STORAGE_KEY = 'okagent.selectedKb'

function readPersisted(): string {
  try {
    return window.localStorage.getItem(STORAGE_KEY) ?? ''
  } catch {
    return ''
  }
}

export const $selectedKb = atom<string>(readPersisted())

export function setSelectedKb(name: string): void {
  $selectedKb.set(name)

  try {
    if (name) {
      window.localStorage.setItem(STORAGE_KEY, name)
    } else {
      window.localStorage.removeItem(STORAGE_KEY)
    }
  } catch {
    // localStorage unavailable (e.g. partitioned context) — selection
    // still works for the current app run.
  }
}

// 引用卡片（#27）实时 MVP：提交"选库问答"时记下 {kb, query}，由该轮答案的首条
// assistant 消息"认领"后渲染引用卡片。in-memory：重启后历史消息不再显示卡片
// （实时答题体验，非存档；kb_name 未随消息持久化，故无法可靠还原历史轮的库）。
export interface PendingKbTurn {
  kb: string
  query: string
  at: number
}

// 按 sessionId 隔离——单个全局槽会被"后提问的会话"覆盖，导致多会话（不同库）
// 同时提问时引用卡片跨会话串库（实测：两 session 分别选两个不同库同时问，两边引用
// 都指向后问的那个库）。每个会话各持自己的待认领轮，互不干扰。
export const $pendingKbTurns = map<Record<string, PendingKbTurn | undefined>>({})

export function setPendingKbTurn(sessionId: string, kb: string, query: string): void {
  if (!sessionId) {
    return
  }
  // at = 提问时刻：认领时只接受"本次提问之后创建"的消息，避免恢复的历史消息抢认领。
  $pendingKbTurns.setKey(sessionId, kb && query ? { kb, query, at: Date.now() } : undefined)
}

// 由该会话首条完成的 assistant 消息认领并清空——保证只有最新一轮答案显示卡片。
export function consumePendingKbTurn(sessionId: string): PendingKbTurn | null {
  if (!sessionId) {
    return null
  }
  const turn = $pendingKbTurns.get()[sessionId]
  if (turn) {
    $pendingKbTurns.setKey(sessionId, undefined)
  }
  return turn ?? null
}

// Sessions that have had at least one KB-augmented turn render a clean
// Q&A transcript: generic tool-activity rows (Read file / Ran …) are hidden
// for the whole session so the answer reads like a document lookup, not an
// agent trace. In-memory only — after an app restart old transcripts show
// their tool rows again, which is acceptable (the marker is about the live
// answering experience, not transcript archaeology).
export const $kbCleanSessions = map<Record<string, true>>({})

export function markKbCleanSession(sessionId: string): void {
  if (sessionId) {
    $kbCleanSessions.setKey(sessionId, true)
  }
}
