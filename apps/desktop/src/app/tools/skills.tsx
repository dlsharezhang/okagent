// Ok Agent: 工具 ·「我的技能」—— 一句话造专属技能（AI 设计→落标准 SKILL.md）+ 即时运行 + 编辑/删除。
// 对标豆包「自定义指令」。即时运行走 skill.run(call_llm)，所见即所得；技能同时落成标准 SKILL.md，聊天 agent 重启后也能用。
import { useCallback, useEffect, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { type MySkill, skillCreate, skillDelete, skillList, skillRun, skillUpdate } from '@/lib/my-skills'
import { notify, notifyError } from '@/store/notifications'

type Active = { slug: string; mode: 'run' | 'edit' } | null

export function MySkillsView() {
  const [skills, setSkills] = useState<MySkill[]>([])
  const [request, setRequest] = useState('')
  const [creating, setCreating] = useState(false)
  const [active, setActive] = useState<Active>(null)

  // 运行态
  const [runInput, setRunInput] = useState('')
  const [runOutput, setRunOutput] = useState('')
  const [running, setRunning] = useState(false)
  // 编辑态
  const [editName, setEditName] = useState('')
  const [editDesc, setEditDesc] = useState('')
  const [editInstr, setEditInstr] = useState('')
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    skillList()
      .then(setSkills)
      .catch(() => {})
  }, [])

  const create = useCallback(async () => {
    if (!request.trim()) {
      notify({ kind: 'error', message: '用一句话描述你想要的技能' })

      return
    }

    setCreating(true)

    try {
      const s = await skillCreate(request.trim())
      setSkills(prev => [s, ...prev.filter(x => x.slug !== s.slug)])
      setRequest('')
      setRunInput(s.sample_input ?? '')
      setRunOutput('')
      setActive({ slug: s.slug, mode: 'run' })
      notify({ kind: 'success', message: `已创建技能「${s.name}」，可直接试运行` })
    } catch (e) {
      notifyError(e, '创建技能失败')
    } finally {
      setCreating(false)
    }
  }, [request])

  const openRun = (s: MySkill) => {
    setActive({ slug: s.slug, mode: 'run' })
    setRunInput('')
    setRunOutput('')
  }

  const openEdit = (s: MySkill) => {
    setActive({ slug: s.slug, mode: 'edit' })
    setEditName(s.name)
    setEditDesc(s.description)
    setEditInstr(s.instructions)
  }

  const run = useCallback(
    async (slug: string) => {
      if (!runInput.trim()) {
        notify({ kind: 'error', message: '请输入要交给技能处理的内容' })

        return
      }

      setRunning(true)
      setRunOutput('')

      try {
        const r = await skillRun(slug, runInput.trim())
        setRunOutput(r.output)
      } catch (e) {
        notifyError(e, '运行失败')
      } finally {
        setRunning(false)
      }
    },
    [runInput]
  )

  const save = useCallback(
    async (slug: string) => {
      if (!editInstr.trim()) {
        notify({ kind: 'error', message: '技能内容不能为空' })

        return
      }

      setSaving(true)

      try {
        const s = await skillUpdate(slug, { name: editName.trim(), description: editDesc.trim(), instructions: editInstr.trim() })
        setSkills(prev => prev.map(x => (x.slug === slug ? s : x)))
        setActive({ slug, mode: 'run' })
        notify({ kind: 'success', message: '已保存' })
      } catch (e) {
        notifyError(e, '保存失败')
      } finally {
        setSaving(false)
      }
    },
    [editName, editDesc, editInstr]
  )

  const remove = useCallback(async (s: MySkill) => {
    if (!window.confirm(`删除技能「${s.name}」？此操作不可恢复。`)) {
      return
    }

    try {
      await skillDelete(s.slug)
      setSkills(prev => prev.filter(x => x.slug !== s.slug))
      setActive(cur => (cur?.slug === s.slug ? null : cur))
      notify({ kind: 'success', message: '已删除' })
    } catch (e) {
      notifyError(e, '删除失败')
    }
  }, [])

  return (
    <div className="min-h-0 flex-1 overflow-auto px-6 pb-6">
      <div className="mx-auto w-full max-w-5xl">
        <p className="mb-3 text-xs text-muted-foreground">
          用一句话描述你想要的专属技能（如「把口语草稿整理成三段式周报」「中译英并润色成商务邮件语气」），AI 帮你造好，随时调用。
        </p>

        {/* 一句话新建 */}
        <div className="mb-4 rounded-lg border border-(--ui-stroke-tertiary) bg-muted/30 p-3">
          <textarea
            className="h-16 w-full resize-none rounded-md border border-(--ui-stroke-tertiary) bg-background p-2.5 text-sm leading-relaxed text-foreground outline-none focus:border-(--theme-primary)"
            disabled={creating}
            onChange={e => setRequest(e.target.value)}
            placeholder="例：做一个把我给的产品卖点列表，改写成小红书种草文案的技能（带 emoji 和话题标签）"
            value={request}
          />
          <div className="mt-2">
            <Button disabled={creating} onClick={() => void create()} size="sm" type="button" variant="secondary">
              {creating ? (
                <>
                  <Codicon className="mr-1" name="loading" size="0.85rem" spinning />
                  设计中…
                </>
              ) : (
                <>
                  <Codicon className="mr-1" name="sparkle" size="0.85rem" />
                  造一个技能
                </>
              )}
            </Button>
          </div>
        </div>

        {/* 技能列表 */}
        {skills.length === 0 ? (
          <div className="rounded-lg border border-dashed border-(--ui-stroke-tertiary) p-8 text-center text-sm text-muted-foreground">
            还没有自建技能。用上面的输入框，一句话造第一个吧。
          </div>
        ) : (
          <div className="space-y-2">
            {skills.map(s => (
              <div className="rounded-lg border border-(--ui-stroke-tertiary) bg-background" key={s.slug}>
                <div className="flex items-start gap-2 p-3">
                  <span className="mt-0.5 text-lg">🧩</span>
                  <div className="min-w-0 flex-1">
                    <div className="text-sm font-medium text-foreground">{s.name}</div>
                    <div className="line-clamp-2 text-xs text-muted-foreground">{s.description}</div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    <Button onClick={() => openRun(s)} size="xs" type="button" variant={active?.slug === s.slug && active.mode === 'run' ? 'secondary' : 'ghost'}>
                      <Codicon className="mr-1" name="play" size="0.75rem" />
                      运行
                    </Button>
                    <Button onClick={() => openEdit(s)} size="xs" type="button" variant="ghost">
                      <Codicon name="edit" size="0.75rem" />
                    </Button>
                    <Button onClick={() => void remove(s)} size="xs" type="button" variant="ghost">
                      <Codicon className="hover:text-red-500" name="trash" size="0.75rem" />
                    </Button>
                  </div>
                </div>

                {/* 运行面板 */}
                {active?.slug === s.slug && active.mode === 'run' && (
                  <div className="border-t border-(--ui-stroke-tertiary) p-3">
                    <textarea
                      className="h-24 w-full resize-none rounded-md border border-(--ui-stroke-tertiary) bg-background p-2.5 text-sm leading-relaxed text-foreground outline-none focus:border-(--theme-primary)"
                      disabled={running}
                      onChange={e => setRunInput(e.target.value)}
                      placeholder="把要处理的内容粘贴到这里…"
                      value={runInput}
                    />
                    <div className="mt-2 flex items-center gap-2">
                      <Button disabled={running} onClick={() => void run(s.slug)} size="sm" type="button" variant="secondary">
                        {running ? (
                          <>
                            <Codicon className="mr-1" name="loading" size="0.85rem" spinning />
                            运行中…
                          </>
                        ) : (
                          <>
                            <Codicon className="mr-1" name="play" size="0.85rem" />
                            运行
                          </>
                        )}
                      </Button>
                      {runOutput && (
                        <Button onClick={() => void navigator.clipboard?.writeText(runOutput)} size="xs" type="button" variant="ghost">
                          <Codicon className="mr-1" name="copy" size="0.75rem" />
                          复制结果
                        </Button>
                      )}
                    </div>
                    {runOutput && (
                      <div className="mt-2 whitespace-pre-wrap rounded-md border border-(--ui-stroke-tertiary) bg-muted/30 p-3 text-sm leading-relaxed text-foreground">
                        {runOutput}
                      </div>
                    )}
                  </div>
                )}

                {/* 编辑面板 */}
                {active?.slug === s.slug && active.mode === 'edit' && (
                  <div className="space-y-2 border-t border-(--ui-stroke-tertiary) p-3">
                    <div>
                      <label className="mb-1 block text-xs text-muted-foreground">技能名称</label>
                      <input
                        className="w-full rounded-md border border-(--ui-stroke-tertiary) bg-background px-2.5 py-1.5 text-sm text-foreground outline-none focus:border-(--theme-primary)"
                        onChange={e => setEditName(e.target.value)}
                        value={editName}
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-xs text-muted-foreground">用途说明</label>
                      <input
                        className="w-full rounded-md border border-(--ui-stroke-tertiary) bg-background px-2.5 py-1.5 text-sm text-foreground outline-none focus:border-(--theme-primary)"
                        onChange={e => setEditDesc(e.target.value)}
                        value={editDesc}
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-xs text-muted-foreground">技能内容（运行时的指令）</label>
                      <textarea
                        className="h-48 w-full resize-none rounded-md border border-(--ui-stroke-tertiary) bg-background p-2.5 font-mono text-xs leading-relaxed text-foreground outline-none focus:border-(--theme-primary)"
                        onChange={e => setEditInstr(e.target.value)}
                        value={editInstr}
                      />
                    </div>
                    <div className="flex items-center gap-2">
                      <Button disabled={saving} onClick={() => void save(s.slug)} size="sm" type="button" variant="secondary">
                        {saving ? '保存中…' : '保存'}
                      </Button>
                      <Button onClick={() => setActive({ slug: s.slug, mode: 'run' })} size="sm" type="button" variant="ghost">
                        取消
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
