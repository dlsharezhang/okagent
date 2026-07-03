// Ok Agent: 工具技能 ·「论文写作」—— 上传源材料 + 方向 → 大纲 → 逐节起草 → 填要素 → 导出期刊格式 Word。
// 架构A：LLM 产论文 IR + 程序逐节起草(严格依源材料防编造) + python-docx 渲染。后端 paper.*。
import type * as React from 'react'
import { useCallback, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { readFileBase64 } from '@/lib/office-tools'
import { type PaperIR, paperDraftSection, paperExport, paperNaturalize, paperOutline } from '@/lib/paper'
import { notify, notifyError } from '@/store/notifications'

const AI_NOTE = '本文为 Ok Agent 论文写作工具辅助生成的草稿，需作者核对事实、数据与引用，并对原创性与学术诚信负责。'

const inputCls =
  'w-full rounded-md border border-(--ui-stroke-tertiary) bg-background px-2.5 py-1.5 text-sm text-foreground outline-none focus:border-(--theme-primary)'

export function PaperView() {
  const [file, setFile] = useState<File | null>(null)
  const [pasteText, setPasteText] = useState('')
  const [direction, setDirection] = useState('')
  const fileRef = useRef<HTMLInputElement>(null)

  const [paper, setPaper] = useState<PaperIR | null>(null)
  const [material, setMaterial] = useState('')
  const [outlining, setOutlining] = useState(false)
  const [draft, setDraft] = useState<{ done: number; total: number } | null>(null)
  const [exporting, setExporting] = useState(false)

  // 论文要素（用户后填）
  const [authors, setAuthors] = useState('')
  const [affCn, setAffCn] = useState('')
  const [affEn, setAffEn] = useState('')
  const [fund, setFund] = useState('')
  const [bio, setBio] = useState('')
  const [contact, setContact] = useState('')
  const [refsText, setRefsText] = useState('')

  const onPick = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    e.target.value = ''

    if (f) {
      setFile(f)
    }
  }

  const genOutline = useCallback(async () => {
    if (!direction.trim()) {
      notify({ kind: 'error', message: '请填写论文写作方向 / 主题' })

      return
    }

    if (!file && !pasteText.trim()) {
      notify({ kind: 'error', message: '请上传源材料或粘贴源材料文本' })

      return
    }

    setOutlining(true)

    try {
      const r = await paperOutline({
        text: pasteText.trim() || undefined,
        filename: file?.name,
        dataB64: file ? await readFileBase64(file) : undefined,
        direction: direction.trim()
      })
      setPaper(r.paper)
      setMaterial(r.material)
      notify({ kind: 'success', message: `已生成大纲，共 ${r.paper.sections.length} 节` })
    } catch (e) {
      notifyError(e, '生成大纲失败')
    } finally {
      setOutlining(false)
    }
  }, [direction, file, pasteText])

  // 逐节起草：顺序跑每一节，填 body，带进度。
  const draftAll = useCallback(async () => {
    if (!paper) {
      return
    }

    const secs = paper.sections
    setDraft({ done: 0, total: secs.length })
    const next = { ...paper, sections: secs.map(s => ({ ...s })) }

    try {
      for (let i = 0; i < secs.length; i++) {
        const s = secs[i]
        const words = s.level === 1 ? 220 : 520

        try {
          const r = await paperDraftSection({ paper: next, num: s.num, text: material, words })
          next.sections[i] = { ...next.sections[i], body: r.body }
          setPaper({ ...next, sections: next.sections.map(x => ({ ...x })) })
        } catch (e) {
          notifyError(e, `第 ${s.num} 节起草失败`)
        }

        setDraft({ done: i + 1, total: secs.length })
      }

      notify({ kind: 'success', message: '逐节起草完成，可在下方编辑后导出' })
    } finally {
      setDraft(null)
    }
  }, [paper, material])

  const setSectionBody = (num: string, body: string) => {
    setPaper(p => (p ? { ...p, sections: p.sections.map(s => (s.num === num ? { ...s, body } : s)) } : p))
  }

  // 去 AI 味：把某节正文自然化改写（不改事实、降机器腔）。
  const [naturalizing, setNaturalizing] = useState('')
  const naturalizeSection = useCallback(async (num: string, body: string) => {
    if (!body.trim()) {
      return
    }

    setNaturalizing(num)

    try {
      const r = await paperNaturalize(body)
      setSectionBody(num, r.text)
      notify({ kind: 'success', message: `已去 AI 味（${r.original_len}→${r.new_len} 字）` })
    } catch (e) {
      notifyError(e, '去 AI 味失败')
    } finally {
      setNaturalizing('')
    }
  }, [])

  const setMeta = (patch: Partial<PaperIR>) => setPaper(p => (p ? { ...p, ...patch } : p))

  const doExport = useCallback(async () => {
    if (!paper) {
      return
    }

    setExporting(true)

    try {
      const ir: PaperIR = {
        ...paper,
        authors: authors.trim(),
        affiliation_cn: affCn.trim(),
        affiliation_en: affEn.trim(),
        fund: fund.trim(),
        author_bio: bio.trim(),
        contact: contact.trim(),
        references: refsText.split('\n').map(s => s.trim()).filter(Boolean),
        note: AI_NOTE
      }
      const r = await paperExport(ir)
      // 下载
      const a = document.createElement('a')
      a.href = `data:application/vnd.openxmlformats-officedocument.wordprocessingml.document;base64,${r.docx_b64}`
      a.download = r.filename
      a.click()

      if (r.path) {
        void window.hermesDesktop?.openPath?.(r.path)
      }

      notify({ kind: 'success', message: '已导出 Word' })
    } catch (e) {
      notifyError(e, '导出失败')
    } finally {
      setExporting(false)
    }
  }, [paper, authors, affCn, affEn, fund, bio, contact, refsText])

  const totalWords = paper?.sections.reduce((n, s) => n + (s.body?.length ?? 0), 0) ?? 0

  return (
    <div className="min-h-0 flex-1 overflow-auto px-6 pb-6">
      <div className="mx-auto w-full max-w-4xl">
        <p className="mb-3 text-xs text-muted-foreground">
          上传源材料（交底书 / 报告 / 资料，支持 Word / PDF / txt 或直接粘贴）+ 写作方向 → AI 生成大纲 → 逐节起草（严格依源材料、不编造）→ 填作者要素与真实参考文献 → 导出期刊格式 Word。
        </p>

        {/* 1. 源材料 + 方向 */}
        <div className="mb-4 rounded-lg border border-(--ui-stroke-tertiary) bg-muted/30 p-3">
          <div className="mb-2 flex items-center gap-2">
            <input accept=".doc,.docx,.pdf,.txt,.md" className="hidden" onChange={onPick} ref={fileRef} type="file" />
            <Button onClick={() => fileRef.current?.click()} size="sm" type="button" variant="ghost">
              <Codicon className="mr-1" name="cloud-upload" size="0.8rem" />
              上传源材料
            </Button>
            {file && (
              <span className="flex items-center gap-1 rounded bg-muted px-1.5 py-0.5 text-[0.7rem] text-foreground">
                <Codicon name="file" size="0.7rem" />
                <span className="max-w-56 truncate">{file.name}</span>
                <button aria-label="移除" onClick={() => setFile(null)} type="button">
                  <Codicon className="hover:text-red-500" name="close" size="0.7rem" />
                </button>
              </span>
            )}
            <span className="text-[0.7rem] text-muted-foreground">或粘贴文本 ↓</span>
          </div>
          <textarea
            className="mb-2 h-16 w-full resize-none rounded-md border border-(--ui-stroke-tertiary) bg-background p-2 text-sm text-foreground outline-none focus:border-(--theme-primary)"
            onChange={e => setPasteText(e.target.value)}
            placeholder="（可选）直接粘贴源材料文本"
            value={pasteText}
          />
          <input
            className={inputCls}
            onChange={e => setDirection(e.target.value)}
            placeholder="论文写作方向 / 主题，如：企业专利档案标准化实践"
            value={direction}
          />
          <div className="mt-2">
            <Button disabled={outlining} onClick={() => void genOutline()} size="sm" type="button" variant="secondary">
              {outlining ? (
                <>
                  <Codicon className="mr-1" name="loading" size="0.85rem" spinning />
                  生成大纲中…
                </>
              ) : (
                <>
                  <Codicon className="mr-1" name="sparkle" size="0.85rem" />
                  生成大纲
                </>
              )}
            </Button>
          </div>
        </div>

        {paper && (
          <>
            {/* 2. 标题/摘要/关键词（可编辑） */}
            <div className="mb-4 space-y-2 rounded-lg border border-(--ui-stroke-tertiary) p-3">
              <div className="text-xs font-medium text-muted-foreground">标题与摘要（可编辑）</div>
              <input className={inputCls} onChange={e => setMeta({ title_cn: e.target.value })} placeholder="中文标题" value={paper.title_cn ?? ''} />
              <input className={inputCls} onChange={e => setMeta({ title_en: e.target.value })} placeholder="English Title" value={paper.title_en ?? ''} />
              <textarea className="h-20 w-full resize-none rounded-md border border-(--ui-stroke-tertiary) bg-background p-2 text-sm text-foreground outline-none focus:border-(--theme-primary)" onChange={e => setMeta({ abstract_cn: e.target.value })} placeholder="中文摘要" value={paper.abstract_cn ?? ''} />
              <input className={inputCls} onChange={e => setMeta({ keywords_cn: e.target.value.split(/[，,；;]/).map(s => s.trim()).filter(Boolean) })} placeholder="中文关键词（逗号分隔）" value={(paper.keywords_cn ?? []).join('，')} />
            </div>

            {/* 3. 章节 + 逐节起草 */}
            <div className="mb-4 rounded-lg border border-(--ui-stroke-tertiary) p-3">
              <div className="mb-2 flex items-center justify-between">
                <span className="text-xs font-medium text-muted-foreground">
                  章节（{paper.sections.length} 节{totalWords > 0 ? ` · 正文约 ${totalWords} 字` : ''}）
                </span>
                <Button disabled={!!draft} onClick={() => void draftAll()} size="xs" type="button" variant="secondary">
                  {draft ? (
                    <>
                      <Codicon className="mr-1" name="loading" size="0.8rem" spinning />
                      起草 {draft.done}/{draft.total}
                    </>
                  ) : (
                    <>
                      <Codicon className="mr-1" name="sparkle" size="0.8rem" />
                      {totalWords > 0 ? '重新逐节起草' : '逐节起草'}
                    </>
                  )}
                </Button>
              </div>
              <div className="space-y-2">
                {paper.sections.map(s => (
                  <div key={s.num} style={{ marginLeft: `${(s.level - 1) * 14}px` }}>
                    <div className="text-sm font-medium text-foreground">
                      {s.num} {s.heading}
                    </div>
                    {s.points && s.points.length > 0 && !s.body && (
                      <div className="text-[0.7rem] text-muted-foreground">要点：{s.points.join('、')}</div>
                    )}
                    {s.body !== undefined && (
                      <>
                        <div className="mt-1 flex justify-end">
                          <Button
                            disabled={naturalizing === s.num || !s.body?.trim()}
                            onClick={() => void naturalizeSection(s.num, s.body ?? '')}
                            size="xs"
                            type="button"
                            variant="ghost"
                          >
                            <Codicon className="mr-1" name={naturalizing === s.num ? 'loading' : 'sparkle'} size="0.7rem" spinning={naturalizing === s.num} />
                            去 AI 味
                          </Button>
                        </div>
                        <textarea
                          className="h-24 w-full resize-y rounded-md border border-(--ui-stroke-tertiary) bg-background p-2 text-xs leading-relaxed text-foreground outline-none focus:border-(--theme-primary)"
                          onChange={e => setSectionBody(s.num, e.target.value)}
                          value={s.body}
                        />
                      </>
                    )}
                  </div>
                ))}
              </div>
            </div>

            {/* 4. 论文要素 + 参考文献 */}
            <div className="mb-4 space-y-2 rounded-lg border border-(--ui-stroke-tertiary) p-3">
              <div className="text-xs font-medium text-muted-foreground">必备要素（缺一不可）</div>
              <input className={inputCls} onChange={e => setAuthors(e.target.value)} placeholder="作者姓名（多个用，分隔）" value={authors} />
              <input className={inputCls} onChange={e => setAffCn(e.target.value)} placeholder="作者单位（中文，如 （××公司，城市 邮编））" value={affCn} />
              <input className={inputCls} onChange={e => setAffEn(e.target.value)} placeholder="作者单位（英文）" value={affEn} />
              <input className={inputCls} onChange={e => setFund(e.target.value)} placeholder="基金项目（如有：来源/名称/编号，可空）" value={fund} />
              <input className={inputCls} onChange={e => setBio(e.target.value)} placeholder="作者简介（学历/职称/职务/研究方向）" value={bio} />
              <input className={inputCls} onChange={e => setContact(e.target.value)} placeholder="联系方式（邮编/地址/电话/手机/邮箱）" value={contact} />
              <div>
                <div className="mb-1 text-[0.7rem] text-amber-600">⚠ 参考文献需 ≥15 条真实文献（一行一条，GB/T 7714 格式）；AI 不会替你编造文献。</div>
                <textarea
                  className="h-28 w-full resize-y rounded-md border border-(--ui-stroke-tertiary) bg-background p-2 font-mono text-xs text-foreground outline-none focus:border-(--theme-primary)"
                  onChange={e => setRefsText(e.target.value)}
                  placeholder={'[1] 作者.题名[J].刊名,年,卷(期):页码.\n[2] ...'}
                  value={refsText}
                />
              </div>
            </div>

            {/* 5. 导出 */}
            <div className="mb-6 flex items-center gap-2">
              <Button disabled={exporting} onClick={() => void doExport()} size="sm" type="button" variant="secondary">
                {exporting ? (
                  <>
                    <Codicon className="mr-1" name="loading" size="0.85rem" spinning />
                    导出中…
                  </>
                ) : (
                  <>
                    <Codicon className="mr-1" name="cloud-download" size="0.85rem" />
                    导出 Word（.docx）
                  </>
                )}
              </Button>
              <span className="text-[0.7rem] text-muted-foreground">导出后自动下载并打开；正文为 AI 辅助草稿，请核对事实与引用。</span>
            </div>
          </>
        )}
      </div>
    </div>
  )
}
