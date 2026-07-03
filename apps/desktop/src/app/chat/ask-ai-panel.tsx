// Ok Agent: 「问AI」面板——临时多轮"裸 LLM"速记对话（每开即新、不持久化、不进会话列表）。
// 上下文只有后端的轻量教学 system + 本面板对话，不带 SOUL/技能/工具/主会话历史。
// 停靠在右侧栏「右坞」（与终端互斥、状态栏开关切换），UI/交互对齐终端面板。
import { useStore } from '@nanostores/react'
import { useEffect, useRef, useState } from 'react'

import { CompactMarkdown } from '@/components/chat/compact-markdown'
import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { useI18n } from '@/i18n'
import { askComplete, type AskMessage } from '@/lib/ask'
import { cn } from '@/lib/utils'
import { $askAiNonce, $askAiSeed, closeAskAi } from '@/store/ask-ai'
import { notifyError } from '@/store/notifications'

import { SidebarPanelLabel } from '../shell/sidebar-label'

// 只在右坞切到「问AI」时由 desktop-controller 渲染本组件。key=nonce → 每次打开重挂载 = 全新临时会话。
export function AskAiPanel() {
  const nonce = useStore($askAiNonce)
  const seed = useStore($askAiSeed)

  return <AskAiDrawer key={nonce} seed={seed} />
}

interface DisplayMsg {
  role: 'assistant' | 'user'
  content: string
}

function AskAiDrawer({ seed }: { seed: string }) {
  const { t } = useI18n()
  const a = t.ask
  const [messages, setMessages] = useState<DisplayMsg[]>([])
  const [input, setInput] = useState(seed)
  const [sending, setSending] = useState(false)
  const scrollRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight })
  }, [messages, sending])

  async function send() {
    const text = input.trim()

    if (!text || sending) {
      return
    }

    const history: AskMessage[] = [...messages, { content: text, role: 'user' }]
    setMessages(history)
    setInput('')
    setSending(true)

    try {
      const reply = await askComplete(history)
      setMessages(prev => [...prev, { content: reply, role: 'assistant' }])
    } catch (err) {
      notifyError(err, a.failed)
      setMessages(prev => prev.slice(0, -1)) // 退回失败的用户消息，便于重发
      setInput(text)
    } finally {
      setSending(false)
    }
  }

  return (
    // data-askai-panel: 选区工具条据此在面板内只给「复制」、隐藏「问AI」（避免在问AI里再开问AI清空当前对话）。
    <div className="flex h-full min-h-0 flex-col" data-askai-panel>
      <div className="flex h-8 shrink-0 items-center gap-2 px-2.5">
        <SidebarPanelLabel className="text-(--ui-text-secondary)!">{a.title}</SidebarPanelLabel>
        <Button
          aria-label={a.newChat}
          className="ml-auto size-6 rounded-md text-(--ui-text-secondary)!"
          onClick={() => {
            setMessages([])
            setInput('')
          }}
          size="icon"
          title={a.newChat}
          type="button"
          variant="ghost"
        >
          <Codicon name="add" size="0.875rem" />
        </Button>
        <Button
          aria-label={a.close}
          className="size-6 rounded-md text-(--ui-text-secondary)!"
          onClick={closeAskAi}
          size="icon"
          title={a.close}
          type="button"
          variant="ghost"
        >
          <Codicon name="close" size="0.875rem" />
        </Button>
      </div>

      <div className="min-h-0 flex-1 select-text overflow-y-auto px-3 py-3" ref={scrollRef}>
        {messages.length === 0 ? (
          <div className="grid h-full select-none place-items-center px-2 text-center text-xs text-muted-foreground">
            {a.empty}
          </div>
        ) : (
          <div className="flex flex-col gap-3">
            {messages.map((m, i) => (
              <div className={cn('max-w-full', m.role === 'user' ? 'self-end' : 'self-start')} key={i}>
                {m.role === 'user' ? (
                  <div className="whitespace-pre-wrap rounded-md bg-(--ui-chat-bubble-background) px-2.5 py-1.5 text-[0.8rem] text-foreground">
                    {m.content}
                  </div>
                ) : (
                  <div className="px-1 text-[0.8rem] leading-relaxed">
                    <CompactMarkdown text={m.content} />
                  </div>
                )}
              </div>
            ))}
            {sending && <div className="self-start px-1 text-xs text-muted-foreground">{a.thinking}</div>}
          </div>
        )}
      </div>

      <div className="shrink-0 border-t border-(--ui-stroke-tertiary) p-2">
        <textarea
          className="max-h-32 min-h-[2.5rem] w-full resize-none rounded-md border border-(--ui-stroke-tertiary) bg-transparent px-2.5 py-1.5 text-[0.8rem] outline-none focus-visible:ring-2 focus-visible:ring-ring/40"
          onChange={e => setInput(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              void send()
            }
          }}
          placeholder={a.placeholder}
          rows={2}
          value={input}
        />
        <div className="mt-1 flex items-center justify-between">
          <span className="text-[0.66rem] text-muted-foreground/70">{a.hint}</span>
          <Button disabled={!input.trim() || sending} onClick={() => void send()} size="sm" type="button">
            {a.send}
          </Button>
        </div>
      </div>
    </div>
  )
}
