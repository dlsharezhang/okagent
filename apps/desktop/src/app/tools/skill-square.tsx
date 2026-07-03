// Ok Agent: 工具技能 ·「技能广场」—— 把 16 个国民级 App 的 Skill/MCP/CLI 策展成技能卡片。
// 占位卡面(分类色+emoji) + 按分类分组 + 右键/点击弹能力列表与接入方式。对标 WorkBuddy 内置 Skill 生态。
// 我们只做策展 + 接入入口，不自研各家业务；启用复用底座技能安装/热重载（Phase B）。后端 skillhub.catalog。
import type * as React from 'react'
import { useEffect, useMemo, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import {
  type AmapPoi,
  type AmapWeather,
  type FeishuBot,
  type FeishuChat,
  type HubSkill,
  skillhubAmapQuery,
  skillhubCatalog,
  skillhubDisable,
  skillhubEnable,
  skillhubFeishuQuery,
  skillhubWereadQuery
} from '@/lib/skillhub'
import { notify, notifyError } from '@/store/notifications'

// 哪些技能用 API Key 接入（启用时填 key、启用后可「试一下」）。
const KEY_APPS: Record<string, { configKey: string; label: string; placeholder: string }> = {
  amap: { configKey: 'amap_key', label: '高德开放平台 API Key（Web 服务）', placeholder: '在 lbs.amap.com 申请「Web 服务」key，粘贴到这里' },
  weread: { configKey: 'weread_api_key', label: '微信读书 API Key（wrk-…）', placeholder: '在 weread.qq.com/r/weread-skills 登录后获取，粘贴到这里' }
}

const INTEGRATION_LABEL: Record<string, string> = { skill: 'Skill', mcp: 'MCP', cli: 'CLI' }

// 单张技能卡（占位卡面＝分类色背景 + 大 emoji；点击/右键看详情）。
function SkillCard({ skill, onOpen }: { skill: HubSkill; onOpen: (s: HubSkill) => void }) {
  const open = (e: React.MouseEvent) => {
    e.preventDefault()
    onOpen(skill)
  }

  return (
    <button
      className="group relative flex flex-col overflow-hidden rounded-xl border border-(--ui-stroke-tertiary) bg-background text-left transition hover:border-(--theme-primary) hover:shadow-sm"
      onClick={open}
      onContextMenu={open}
      title="点击 / 右键查看能力"
      type="button"
    >
      {/* 占位卡面 */}
      <div className="flex h-16 items-center justify-center" style={{ backgroundColor: `${skill.color}22` }}>
        <span className="text-3xl" style={{ filter: 'saturate(1.1)' }}>
          {skill.emoji}
        </span>
      </div>
      <div className="flex flex-1 flex-col gap-0.5 p-2.5">
        <div className="flex items-center gap-1">
          <span className="text-sm font-medium text-foreground">{skill.name}</span>
          {skill.priority > 0 && (
            <span className="rounded bg-(--theme-primary)/15 px-1 text-[0.6rem] text-(--theme-primary)">优先</span>
          )}
          {skill.installed && <Codicon className="text-emerald-500" name="pass-filled" size="0.7rem" />}
        </div>
        <span className="line-clamp-2 text-[0.7rem] text-muted-foreground">{skill.tagline}</span>
        <span className="mt-1 inline-flex w-fit items-center gap-1 rounded px-1 py-0.5 text-[0.6rem]" style={{ backgroundColor: `${skill.color}1a`, color: skill.color }}>
          {skill.category}
        </span>
      </div>
    </button>
  )
}

// 高德「试一下」：启用后用真实 key 查 POI / 天气（可端到端验证技能广场里的技能真能用）。
function AmapTry() {
  const [kw, setKw] = useState('杭州西湖')
  const [pois, setPois] = useState<AmapPoi[]>([])
  const [weather, setWeather] = useState<AmapWeather | null>(null)
  const [busy, setBusy] = useState(false)

  const run = async (action: 'poi' | 'weather') => {
    if (action === 'poi' && !kw.trim()) {
      return
    }

    setBusy(true)
    setWeather(null)
    setPois([])

    try {
      const r = await skillhubAmapQuery({ action, keywords: kw.trim(), city: kw.trim() })
      setPois(r.pois ?? [])
      setWeather(r.lives?.[0] ?? null)
    } catch (e) {
      notifyError(e, '高德查询失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mt-3 rounded-lg border border-(--ui-stroke-tertiary) p-2.5">
      <div className="mb-1.5 text-xs font-medium text-muted-foreground">试一下（用真实高德数据）</div>
      <div className="flex items-center gap-1.5">
        <input
          className="min-w-0 flex-1 rounded-md border border-(--ui-stroke-tertiary) bg-background px-2 py-1 text-sm text-foreground outline-none focus:border-(--theme-primary)"
          onChange={e => setKw(e.target.value)}
          placeholder="地点关键词 / 城市，如「杭州西湖」「余杭区酒店」"
          value={kw}
        />
        <Button disabled={busy} onClick={() => void run('poi')} size="xs" type="button" variant="secondary">
          搜地点
        </Button>
        <Button disabled={busy} onClick={() => void run('weather')} size="xs" type="button" variant="ghost">
          查天气
        </Button>
      </div>
      {weather && (
        <div className="mt-2 rounded bg-muted/40 p-2 text-xs text-foreground">
          {weather.province}
          {weather.city}：{weather.weather} {weather.temperature}℃，{weather.winddirection}风{weather.windpower}级，湿度 {weather.humidity}%
        </div>
      )}
      {pois.length > 0 && (
        <ul className="mt-2 max-h-40 space-y-1 overflow-auto">
          {pois.map((poi, i) => (
            <li className="text-xs text-foreground" key={i}>
              <span className="font-medium">{poi.name}</span>
              <span className="text-muted-foreground"> · {poi.address || poi.type}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

// 微信读书「试一下」：启用后用真实 key 走官方网关查搜书 / 书架（端到端验证）。
function WereadTry() {
  const [kw, setKw] = useState('三体')
  const [lines, setLines] = useState<string[]>([])
  const [raw, setRaw] = useState('')
  const [busy, setBusy] = useState(false)

  const pickBooks = (data: unknown): string[] => {
    const d = data as { books?: unknown[]; results?: { books?: unknown[] }[] }
    // 书架/笔记本是 data.books；搜书是 data.results[].books（结构不同，两种都兜住）。
    let books: unknown[] | null = Array.isArray(d?.books) ? d.books : null

    if (!books && Array.isArray(d?.results)) {
      books = d.results.flatMap(g => (Array.isArray(g?.books) ? g.books : []))
    }

    if (!Array.isArray(books)) {
      return []
    }

    return books.slice(0, 10).map(b => {
      const o = b as Record<string, any>
      const info = (o.bookInfo ?? o.book ?? o) as Record<string, any>
      const title = info.title ?? info.name ?? '（无题）'
      const author = info.author ? ` — ${info.author}` : ''

      return `${title}${author}`
    })
  }

  const run = async (api_name: string, body?: Record<string, unknown>) => {
    setBusy(true)
    setLines([])
    setRaw('')

    try {
      const r = await skillhubWereadQuery({ api_name, body })
      const ls = pickBooks(r.data)
      setLines(ls)

      if (ls.length === 0) {
        setRaw(JSON.stringify(r.data).slice(0, 600))
      }
    } catch (e) {
      notifyError(e, '微信读书查询失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mt-3 rounded-lg border border-(--ui-stroke-tertiary) p-2.5">
      <div className="mb-1.5 text-xs font-medium text-muted-foreground">试一下（用你的真实微信读书数据）</div>
      <div className="flex items-center gap-1.5">
        <input
          className="min-w-0 flex-1 rounded-md border border-(--ui-stroke-tertiary) bg-background px-2 py-1 text-sm text-foreground outline-none focus:border-(--theme-primary)"
          onChange={e => setKw(e.target.value)}
          placeholder="书名关键词，如「三体」"
          value={kw}
        />
        <Button disabled={busy || !kw.trim()} onClick={() => void run('/store/search', { keyword: kw.trim(), count: 10 })} size="xs" type="button" variant="secondary">
          搜书
        </Button>
        <Button disabled={busy} onClick={() => void run('/shelf/sync')} size="xs" type="button" variant="ghost">
          我的书架
        </Button>
      </div>
      {lines.length > 0 && (
        <ul className="mt-2 max-h-40 space-y-1 overflow-auto">
          {lines.map((l, i) => (
            <li className="text-xs text-foreground" key={i}>
              {i + 1}. {l}
            </li>
          ))}
        </ul>
      )}
      {raw && <pre className="mt-2 max-h-40 overflow-auto rounded bg-muted/40 p-2 text-[0.65rem] text-muted-foreground">{raw}</pre>}
    </div>
  )
}

// 飞书「试一下」：复用本机飞书机器人，验证 bot / 列机器人所在群 / 发一条测试群消息（端到端验证，不读密钥）。
function FeishuTry() {
  const [bot, setBot] = useState<FeishuBot | null>(null)
  const [chats, setChats] = useState<FeishuChat[]>([])
  const [chatsLoaded, setChatsLoaded] = useState(false)
  const [chatId, setChatId] = useState('')
  const [msg, setMsg] = useState('Ok Agent 技能广场测试消息 ✅')
  const [sent, setSent] = useState(false)
  const [busy, setBusy] = useState(false)

  const verify = async () => {
    setBusy(true)
    setSent(false)

    try {
      const r = await skillhubFeishuQuery({ action: 'bot_info' })
      setBot(r.bot ?? null)
    } catch (e) {
      notifyError(e, '飞书机器人验证失败')
    } finally {
      setBusy(false)
    }
  }

  const loadChats = async () => {
    setBusy(true)
    setSent(false)

    try {
      const r = await skillhubFeishuQuery({ action: 'chats' })
      const cs = r.chats ?? []
      setChats(cs)
      setChatsLoaded(true)

      if (cs.length > 0 && !chatId) {
        setChatId(cs[0].chat_id)
      }
    } catch (e) {
      notifyError(e, '获取群列表失败')
    } finally {
      setBusy(false)
    }
  }

  const send = async () => {
    if (!chatId || !msg.trim()) {
      return
    }

    setBusy(true)

    try {
      await skillhubFeishuQuery({ action: 'send', chat_id: chatId, text: msg.trim() })
      setSent(true)
      notify({ kind: 'success', message: '已发送到飞书群' })
    } catch (e) {
      notifyError(e, '飞书发送失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mt-3 rounded-lg border border-(--ui-stroke-tertiary) p-2.5">
      <div className="mb-1.5 text-xs font-medium text-muted-foreground">试一下（复用本机飞书机器人，无需填 Key）</div>
      <div className="flex items-center gap-1.5">
        <Button disabled={busy} onClick={() => void verify()} size="xs" type="button" variant="secondary">
          验证机器人
        </Button>
        <Button disabled={busy} onClick={() => void loadChats()} size="xs" type="button" variant="ghost">
          机器人所在群
        </Button>
      </div>
      {bot && (
        <div className="mt-2 flex items-center gap-2 rounded bg-muted/40 p-2 text-xs text-foreground">
          {bot.avatar_url && <img alt="" className="h-6 w-6 rounded" src={bot.avatar_url} />}
          <span className="font-medium">{bot.app_name || '飞书机器人'}</span>
          <span className="text-muted-foreground">{bot.activate_status === 2 ? '· 已启用' : `· 状态码 ${bot.activate_status}`}</span>
        </div>
      )}
      {chats.length > 0 && (
        <div className="mt-2 space-y-1.5">
          <select
            className="w-full rounded-md border border-(--ui-stroke-tertiary) bg-background px-2 py-1 text-sm text-foreground outline-none focus:border-(--theme-primary)"
            onChange={e => setChatId(e.target.value)}
            value={chatId}
          >
            {chats.map(c => (
              <option key={c.chat_id} value={c.chat_id}>
                {c.name}
              </option>
            ))}
          </select>
          <div className="flex items-center gap-1.5">
            <input
              className="min-w-0 flex-1 rounded-md border border-(--ui-stroke-tertiary) bg-background px-2 py-1 text-sm text-foreground outline-none focus:border-(--theme-primary)"
              onChange={e => setMsg(e.target.value)}
              placeholder="要发送到飞书群的文本"
              value={msg}
            />
            <Button disabled={busy || !chatId || !msg.trim()} onClick={() => void send()} size="xs" type="button" variant="secondary">
              发送测试消息
            </Button>
          </div>
        </div>
      )}
      {sent && <div className="mt-2 text-xs text-emerald-600">已发送到飞书群 ✅</div>}
      {chatsLoaded && chats.length === 0 && (
        <div className="mt-2 text-[0.7rem] text-muted-foreground">还没有可发送的目标。在飞书里与 Ok Agent 发起一次会话，或把机器人拉进飞书群，再点「机器人所在群」。</div>
      )}
    </div>
  )
}

// 能力详情浮层（右键/点击触发）：能力列表 + 接入方式 + 前置条件 + 启用 / 官网接入。
function SkillDetail({ skill, onClose, onChanged }: { skill: HubSkill; onClose: () => void; onChanged: (id: string, installed: boolean) => void }) {
  const [installed, setInstalled] = useState(skill.installed)
  const [busy, setBusy] = useState(false)
  const [keyInput, setKeyInput] = useState('')
  const [askKey, setAskKey] = useState(false)

  const keyApp = KEY_APPS[skill.id]
  const needsKey = !!keyApp

  const doEnable = async () => {
    if (needsKey && !keyInput.trim()) {
      setAskKey(true)

      return
    }

    setBusy(true)

    try {
      await skillhubEnable(skill.id, keyApp ? { [keyApp.configKey]: keyInput.trim() } : undefined)
      setInstalled(true)
      setAskKey(false)
      onChanged(skill.id, true)
      notify({ kind: 'success', message: `已启用「${skill.name}」` })
    } catch (e) {
      notifyError(e, '启用失败')
    } finally {
      setBusy(false)
    }
  }

  const doDisable = async () => {
    setBusy(true)

    try {
      await skillhubDisable(skill.id)
      setInstalled(false)
      onChanged(skill.id, false)
    } catch (e) {
      notifyError(e, '停用失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" onClick={onClose}>
      <div
        className="max-h-[80vh] w-full max-w-md overflow-auto rounded-xl border border-(--ui-stroke-tertiary) bg-background p-4 shadow-xl"
        onClick={e => e.stopPropagation()}
      >
        <div className="mb-3 flex items-start gap-3">
          <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-lg text-2xl" style={{ backgroundColor: `${skill.color}22` }}>
            {skill.emoji}
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <span className="text-base font-semibold text-foreground">{skill.name}</span>
              <span className="rounded px-1.5 py-0.5 text-[0.65rem]" style={{ backgroundColor: `${skill.color}1a`, color: skill.color }}>
                {skill.category}
              </span>
            </div>
            <div className="text-xs text-muted-foreground">{skill.tagline}</div>
          </div>
          <button aria-label="关闭" onClick={onClose} type="button">
            <Codicon className="text-muted-foreground hover:text-foreground" name="close" size="0.9rem" />
          </button>
        </div>

        {/* 能力列表 */}
        <div className="mb-3">
          <div className="mb-1 text-xs font-medium text-muted-foreground">支持的能力</div>
          <ul className="space-y-1">
            {skill.capabilities.map((c, i) => (
              <li className="flex items-start gap-1.5 text-sm text-foreground" key={i}>
                <Codicon className="mt-0.5 shrink-0 text-(--theme-primary)" name="check" size="0.75rem" />
                {c}
              </li>
            ))}
          </ul>
        </div>

        {/* 接入方式 + 前置 */}
        <div className="mb-3 flex flex-wrap gap-1.5">
          <span className="rounded bg-muted px-1.5 py-0.5 text-[0.65rem] text-foreground">
            接入：{INTEGRATION_LABEL[skill.integration] ?? skill.integration}
          </span>
          <span className="rounded bg-muted px-1.5 py-0.5 text-[0.65rem] text-foreground">{skill.needs_label}</span>
          {installed && <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[0.65rem] text-emerald-600">已启用</span>}
        </div>

        <div className="rounded-lg bg-muted/40 p-2.5 text-[0.7rem] leading-relaxed text-muted-foreground">
          这是 {skill.name} 官方开放的 {INTEGRATION_LABEL[skill.integration] ?? skill.integration}。启用后会作为技能装入
          Ok Agent（聊天里也能调）。支付等敏感环节由官方在其 App 内完成（Agent 不代付）。
        </div>

        {/* 需要 API Key 的技能（高德 / 微信读书）：启用时填 */}
        {needsKey && !installed && askKey && (
          <div className="mt-3">
            <label className="mb-1 block text-xs text-muted-foreground">{keyApp?.label}</label>
            <input
              className="w-full rounded-md border border-(--ui-stroke-tertiary) bg-background px-2.5 py-1.5 text-sm text-foreground outline-none focus:border-(--theme-primary)"
              onChange={e => setKeyInput(e.target.value)}
              placeholder={keyApp?.placeholder}
              value={keyInput}
            />
          </div>
        )}

        <div className="mt-3 flex flex-wrap items-center gap-2">
          {installed ? (
            <Button disabled={busy} onClick={() => void doDisable()} size="sm" type="button" variant="ghost">
              <Codicon className="mr-1" name="circle-slash" size="0.8rem" />
              停用
            </Button>
          ) : (
            <Button disabled={busy} onClick={() => void doEnable()} size="sm" type="button" variant="secondary">
              <Codicon className="mr-1" name={busy ? 'loading' : 'plug'} size="0.8rem" spinning={busy} />
              {needsKey && !askKey ? '启用（填 Key）' : '启用'}
            </Button>
          )}
          <Button onClick={() => void window.hermesDesktop?.openExternal?.(skill.official_url)} size="xs" type="button" variant="ghost">
            <Codicon className="mr-1" name="link-external" size="0.75rem" />
            官网
          </Button>
        </div>

        {/* 启用后：真实数据试一下 */}
        {installed && skill.id === 'amap' && <AmapTry />}
        {installed && skill.id === 'weread' && <WereadTry />}
        {installed && skill.id === 'feishu' && <FeishuTry />}
      </div>
    </div>
  )
}

export function SkillSquare() {
  const [skills, setSkills] = useState<HubSkill[]>([])
  const [categories, setCategories] = useState<string[]>([])
  const [detail, setDetail] = useState<HubSkill | null>(null)

  useEffect(() => {
    skillhubCatalog()
      .then(r => {
        setSkills(r.skills)
        setCategories(r.categories)
      })
      .catch(e => notifyError(e, '加载技能广场失败'))
  }, [])

  // 按分类分组（保留后端给的分类顺序；同组内优先项靠前）。
  const grouped = useMemo(() => {
    return categories
      .map(cat => ({
        cat,
        items: skills
          .filter(s => s.category === cat)
          .sort((a, b) => (b.priority || 0) - (a.priority || 0))
      }))
      .filter(g => g.items.length > 0)
  }, [skills, categories])

  if (skills.length === 0) {
    return null
  }

  return (
    <div className="mt-6">
      <div className="mb-1 flex items-center gap-2">
        <span className="text-sm font-semibold text-foreground">技能广场</span>
        <span className="text-xs text-muted-foreground">国民级 App 的 Skill / MCP / CLI，让 Agent 接入真实世界服务</span>
      </div>

      {grouped.map(({ cat, items }) => (
        <div className="mb-4" key={cat}>
          <div className="mb-1.5 text-xs font-medium text-muted-foreground">{cat}</div>
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 md:grid-cols-4">
            {items.map(s => (
              <SkillCard key={s.id} onOpen={setDetail} skill={s} />
            ))}
          </div>
        </div>
      ))}

      {detail && (
        <SkillDetail
          onChanged={(id, inst) => setSkills(prev => prev.map(s => (s.id === id ? { ...s, installed: inst } : s)))}
          onClose={() => setDetail(null)}
          skill={detail}
        />
      )}
    </div>
  )
}
