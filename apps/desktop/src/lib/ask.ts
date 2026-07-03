// Ok Agent: 「问AI」裸 LLM 调用（ask.complete on the gateway WS）。
// 后端只在 messages 前加一条教学 system，调 call_llm——不带 SOUL/技能/工具/主会话历史。
import { ensureActiveGatewayOpen } from '@/store/gateway'

export interface AskMessage {
  role: 'assistant' | 'user'
  content: string
}

export async function askComplete(messages: AskMessage[]): Promise<string> {
  const gateway = await ensureActiveGatewayOpen()

  if (!gateway) {
    throw new Error('Gateway 未连接')
  }

  const r = await gateway.request<{ content: string }>('ask.complete', { messages }, 90_000)

  return r.content
}
