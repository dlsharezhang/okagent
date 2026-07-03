// Ok Agent: 工具技能 ·「技能广场」RPC 客户端（skillhub.*）。
// 把国民级 App 的 Skill/MCP/CLI 策展成可发现/可接入的技能卡片（对标 WorkBuddy 内置 Skill 生态）。
// 后端 tui_gateway/skillhub_methods.py。
import { ensureActiveGatewayOpen } from '@/store/gateway'

export type SkillIntegration = 'skill' | 'mcp' | 'cli'
export type SkillNeeds = 'none' | 'account' | 'apikey' | 'login' | 'developer'

export interface HubSkill {
  id: string
  name: string
  category: string
  emoji: string
  tagline: string
  capabilities: string[]
  official_url: string
  integration: SkillIntegration
  needs: SkillNeeds
  needs_label: string
  color: string
  priority: number
  installed: boolean
}

export interface HubCatalog {
  categories: string[]
  skills: HubSkill[]
}

async function req<T>(method: string, params: Record<string, unknown> = {}, timeoutMs = 30_000): Promise<T> {
  const gateway = await ensureActiveGatewayOpen()

  if (!gateway) {
    throw new Error('Gateway 未连接')
  }

  return gateway.request<T>(method, params, timeoutMs)
}

export function skillhubCatalog(): Promise<HubCatalog> {
  return req<HubCatalog>('skillhub.catalog')
}

export function skillhubStatus(id: string): Promise<{ id: string; installed: boolean }> {
  return req('skillhub.status', { id })
}

export function skillhubEnable(id: string, config?: Record<string, string>): Promise<{ id: string; enabled: boolean; reloaded: boolean }> {
  return req('skillhub.enable', { id, config }, 60_000)
}

export function skillhubDisable(id: string): Promise<{ id: string; enabled: boolean }> {
  return req('skillhub.disable', { id }, 60_000)
}

export interface AmapPoi {
  name: string
  address: string
  type: string
  tel: string
  location: string
}

export interface AmapWeather {
  province: string
  city: string
  weather: string
  temperature: string
  winddirection: string
  windpower: string
  humidity: string
  reporttime: string
}

// 高德实时查询：action=poi（地点搜索）/ weather（天气）。key 可传入或用启用时存的。
export function skillhubAmapQuery(p: {
  action: 'poi' | 'weather'
  keywords?: string
  city?: string
  key?: string
}): Promise<{ action: string; count?: number; pois?: AmapPoi[]; lives?: AmapWeather[] }> {
  return req('skillhub.amap_query', p, 30_000)
}

// 微信读书官方网关查询：api_name 指定接口（/store/search、/shelf/sync…），body 平铺业务参数。
export function skillhubWereadQuery(p: {
  api_name: string
  body?: Record<string, unknown>
  key?: string
}): Promise<{ api_name: string; data: unknown }> {
  return req('skillhub.weread_query', p, 30_000)
}

export interface FeishuBot {
  app_name: string
  avatar_url: string
  open_id: string
  activate_status: number
}

export interface FeishuChat {
  chat_id: string
  name: string
  description: string
  is_dm?: boolean
}

// 飞书真接入（复用本机飞书 bot 凭据）：action=bot_info(验证机器人)/chats(机器人所在群)/send(发群消息)。
export function skillhubFeishuQuery(p: {
  action: 'bot_info' | 'chats' | 'send'
  chat_id?: string
  text?: string
}): Promise<{ action: string; bot?: FeishuBot; chats?: FeishuChat[]; message_id?: string }> {
  return req('skillhub.feishu_query', p, 30_000)
}
