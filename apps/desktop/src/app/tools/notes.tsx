// Ok Agent: 工具 ·「待办 / 速记」—— 随手记，或把一段零散想法让 AI 整理成多条待办。落盘持久化。
// 后端 notes.*（HERMES_HOME/notes/notes.json）。
import { useCallback, useEffect, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { type Note, notesAdd, notesAiCapture, notesDelete, notesList, notesUpdate } from '@/lib/office-tools'
import { notify, notifyError } from '@/store/notifications'

export function NotesView() {
  const [items, setItems] = useState<Note[]>([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState<'' | 'add' | 'ai'>('')

  const reload = useCallback(async () => {
    try {
      setItems(await notesList())
    } catch {
      // 列表失败不致命
    }
  }, [])

  useEffect(() => {
    void reload()
  }, [reload])

  const add = useCallback(async () => {
    const t = input.trim()

    if (!t) {
      return
    }

    setBusy('add')

    try {
      const n = await notesAdd(t)
      setItems(prev => [n, ...prev])
      setInput('')
    } catch (e) {
      notifyError(e, '添加失败')
    } finally {
      setBusy('')
    }
  }, [input])

  const aiCapture = useCallback(async () => {
    const t = input.trim()

    if (!t) {
      notify({ kind: 'error', message: '请先输入要整理的内容' })

      return
    }

    setBusy('ai')

    try {
      const added = await notesAiCapture(t)
      setItems(prev => [...added, ...prev])
      setInput('')
      notify({ kind: 'success', message: `整理出 ${added.length} 条待办` })
    } catch (e) {
      notifyError(e, '整理失败')
    } finally {
      setBusy('')
    }
  }, [input])

  const toggle = async (n: Note) => {
    try {
      const u = await notesUpdate(n.id, { done: !n.done })
      setItems(prev => prev.map(x => (x.id === n.id ? u : x)))
    } catch (e) {
      notifyError(e, '更新失败')
    }
  }

  const remove = async (id: string) => {
    try {
      await notesDelete(id)
      setItems(prev => prev.filter(x => x.id !== id))
    } catch (e) {
      notifyError(e, '删除失败')
    }
  }

  const undone = items.filter(i => !i.done).length
  const loading = busy !== ''

  return (
    <div className="min-h-0 flex-1 overflow-auto px-6 pb-6">
      <div className="mx-auto w-full max-w-3xl">
        <p className="mb-3 text-xs text-muted-foreground">
          随手记一条，或把一段零散想法粘进来让 AI 拆成清晰待办。记录只存本机。
        </p>

        <textarea
          className="h-20 w-full resize-none rounded-lg border border-(--ui-stroke-tertiary) bg-background p-3 text-sm leading-relaxed text-foreground outline-none focus:border-(--theme-primary)"
          disabled={loading}
          onChange={e => setInput(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
              e.preventDefault()
              void add()
            }
          }}
          placeholder="随手记：例「下午3点对齐工具模块」；或粘一段想法：例「明天要给张总发周报，还要订下周三的会议室，记得跟进采购的合同…」"
          value={input}
        />
        <div className="mt-2 flex items-center gap-2">
          <Button disabled={loading} onClick={() => void add()} size="sm" type="button" variant="secondary">
            {busy === 'add' ? <Codicon className="mr-1" name="loading" size="0.85rem" spinning /> : <Codicon className="mr-1" name="add" size="0.85rem" />}
            添加
          </Button>
          <Button disabled={loading} onClick={() => void aiCapture()} size="sm" type="button" variant="ghost">
            {busy === 'ai' ? <Codicon className="mr-1" name="loading" size="0.85rem" spinning /> : <Codicon className="mr-1" name="sparkle" size="0.85rem" />}
            AI 整理成待办
          </Button>
          <span className="ml-auto text-xs text-muted-foreground">待办 {undone} / 共 {items.length}</span>
        </div>

        <div className="mt-4 space-y-1">
          {items.length === 0 ? (
            <p className="text-xs text-muted-foreground">还没有记录。</p>
          ) : (
            items.map(n => (
              <div
                className="group flex items-center gap-2 rounded-lg border border-(--ui-stroke-tertiary) px-3 py-2"
                key={n.id}
              >
                <button
                  aria-label={n.done ? '标记未完成' : '标记完成'}
                  className={`grid size-4 shrink-0 place-items-center rounded border ${n.done ? 'border-(--theme-primary) bg-(--theme-primary) text-white' : 'border-(--ui-stroke-tertiary)'}`}
                  onClick={() => void toggle(n)}
                  type="button"
                >
                  {n.done && <Codicon name="check" size="0.7rem" />}
                </button>
                <span className={`min-w-0 flex-1 text-sm ${n.done ? 'text-muted-foreground line-through' : 'text-foreground'}`}>
                  {n.text}
                </span>
                <span className="shrink-0 text-[0.65rem] text-muted-foreground">{n.created_at}</span>
                <button
                  aria-label="删除"
                  className="shrink-0 text-muted-foreground opacity-0 transition group-hover:opacity-100 hover:text-red-500"
                  onClick={() => void remove(n.id)}
                  type="button"
                >
                  <Codicon name="trash" size="0.8rem" />
                </button>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  )
}
