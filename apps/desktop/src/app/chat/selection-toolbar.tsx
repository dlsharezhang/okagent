// Ok Agent: 选中聊天正文后浮出的工具条 [复制][问AI]。
// 触发条件：非空选区且不在表单控件内（避开 composer/问AI 输入框）。
import { useEffect, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { useI18n } from '@/i18n'
import { openAskAi } from '@/store/ask-ai'
import { notify } from '@/store/notifications'

interface SelState {
  inAskAi: boolean
  text: string
  x: number
  y: number
}

function isEditable(node: Node | null): boolean {
  let el: Element | null = node instanceof Element ? node : (node?.parentElement ?? null)

  while (el) {
    if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || (el as HTMLElement).isContentEditable) {
      return true
    }

    el = el.parentElement
  }

  return false
}

export function ChatSelectionToolbar() {
  const { t } = useI18n()
  const s = t.selectionToolbar
  const [sel, setSel] = useState<SelState | null>(null)
  const barRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    function recompute() {
      const selection = window.getSelection()

      if (!selection || selection.isCollapsed || selection.rangeCount === 0) {
        setSel(null)

        return
      }

      const text = selection.toString().trim()

      if (!text || isEditable(selection.anchorNode)) {
        setSel(null)

        return
      }

      const rect = selection.getRangeAt(0).getBoundingClientRect()

      if (!rect.width && !rect.height) {
        setSel(null)

        return
      }

      // 选区落在「问AI」面板内时只给「复制」——不再给「问AI」（避免重开问AI清空当前对话）。
      const anchorEl =
        selection.anchorNode instanceof Element ? selection.anchorNode : (selection.anchorNode?.parentElement ?? null)

      const inAskAi = Boolean(anchorEl?.closest('[data-askai-panel]'))

      setSel({ inAskAi, text, x: rect.left + rect.width / 2, y: rect.top })
    }

    const onMouseUp = () => window.setTimeout(recompute, 0)

    const onSelChange = () => {
      const selection = window.getSelection()

      if (!selection || selection.isCollapsed) {
        setSel(null)
      }
    }

    const onHide = () => setSel(null)

    document.addEventListener('mouseup', onMouseUp)
    document.addEventListener('selectionchange', onSelChange)
    window.addEventListener('scroll', onHide, true)
    window.addEventListener('resize', onHide)

    return () => {
      document.removeEventListener('mouseup', onMouseUp)
      document.removeEventListener('selectionchange', onSelChange)
      window.removeEventListener('scroll', onHide, true)
      window.removeEventListener('resize', onHide)
    }
  }, [])

  if (!sel) {
    return null
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(sel!.text)
      notify({ kind: 'success', message: s.copied })
    } catch {
      // 剪贴板不可用时静默
    }

    setSel(null)
    window.getSelection()?.removeAllRanges()
  }

  function ask() {
    openAskAi(sel!.text)
    setSel(null)
    window.getSelection()?.removeAllRanges()
  }

  return (
    <div
      className="fixed z-50 flex -translate-x-1/2 -translate-y-full items-center gap-1 rounded-xl border border-(--ui-stroke-tertiary) bg-popover p-1 shadow-xl"
      onMouseDown={e => e.preventDefault()} // 别让点击工具条清掉选区
      ref={barRef}
      style={{ left: Math.min(Math.max(sel.x, 80), window.innerWidth - 80), top: sel.y - 10 }}
    >
      <Button onClick={() => void copy()} size="xs" type="button" variant="ghost">
        <Codicon className="mr-1" name="copy" size="0.8rem" />
        {s.copy}
      </Button>
      {!sel.inAskAi && (
        <Button onClick={ask} size="xs" type="button" variant="ghost">
          <Codicon className="mr-1" name="sparkle" size="0.8rem" />
          {s.ask}
        </Button>
      )}
    </div>
  )
}
