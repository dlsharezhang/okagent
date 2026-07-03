// Ok Agent: 工具 ·「我的技能」RPC 客户端（skill.*）。
// 一句话造专属技能（LLM 产技能内容→落标准 SKILL.md）+ 即时运行（call_llm，不依赖聊天 agent 缓存）。
// 后端 tui_gateway/skill_methods.py。
import { ensureActiveGatewayOpen } from '@/store/gateway'

export interface MySkill {
  slug: string
  name: string
  description: string
  instructions: string
  tags: string[]
  created_at: string
  sample_input?: string // 仅 create 返回，便于一键试运行
}

async function req<T>(method: string, params: Record<string, unknown> = {}, timeoutMs = 60_000): Promise<T> {
  const gateway = await ensureActiveGatewayOpen()

  if (!gateway) {
    throw new Error('Gateway 未连接')
  }

  return gateway.request<T>(method, params, timeoutMs)
}

// 一句话 → 设计并保存一个专属技能，返回该技能（即可运行/编辑）。
export function skillCreate(request: string): Promise<MySkill> {
  return req<{ skill: MySkill }>('skill.create', { request }, 120_000).then(r => r.skill)
}

export function skillList(): Promise<MySkill[]> {
  return req<{ skills: MySkill[] }>('skill.list').then(r => r.skills)
}

export function skillUpdate(
  slug: string,
  patch: { name?: string; description?: string; instructions?: string }
): Promise<MySkill> {
  return req<{ skill: MySkill }>('skill.update', { slug, ...patch }, 30_000).then(r => r.skill)
}

// 即时运行：把用户输入交给该技能处理，返回结果文本。
export function skillRun(slug: string, input: string): Promise<{ output: string; name: string }> {
  return req<{ output: string; name: string }>('skill.run', { slug, input }, 120_000)
}

export function skillDelete(slug: string): Promise<{ deleted: string }> {
  return req('skill.delete', { slug })
}
