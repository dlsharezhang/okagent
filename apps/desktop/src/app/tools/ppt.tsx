// Ok Agent: 工具 ·「PPT 生成」—— 一句话/大纲 → Deck IR → python-pptx 可编辑 .pptx。
// #106：内容来源可选「我来说 / 知识库 / 上传文档」，后两者让 PPT 基于真实材料、不靠模型编。后端 ppt.* RPC。
import type * as React from 'react'
import { useCallback, useEffect, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { type KbInfo, listKbs } from '@/lib/kb'
import { readFileBase64 } from '@/lib/office-tools'
import { createPpt, deletePpt, getPptPath, listPpt, type PptDeckMeta, type PptSource } from '@/lib/ppt'
import { notify, notifyError } from '@/store/notifications'

import { Segmented } from './segmented'

type SourceMode = 'none' | 'kb' | 'doc'

const SOURCES: { id: SourceMode; label: string }[] = [
  { id: 'none', label: '我来说' },
  { id: 'kb', label: '知识库' },
  { id: 'doc', label: '上传文档' }
]

export function PptView() {
  const [req, setReq] = useState('')
  const [pages, setPages] = useState('')
  const [generating, setGenerating] = useState(false)
  const [withImages, setWithImages] = useState(false)
  const [decks, setDecks] = useState<PptDeckMeta[]>([])

  const [mode, setMode] = useState<SourceMode>('none')
  const [kbs, setKbs] = useState<KbInfo[]>([])
  const [kb, setKb] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  const reload = useCallback(async () => {
    try {
      setDecks(await listPpt())
    } catch {
      // 列表失败不致命
    }
  }, [])

  useEffect(() => {
    void reload()
  }, [reload])

  // 切到「知识库」时懒加载库列表。
  useEffect(() => {
    if (mode === 'kb' && kbs.length === 0) {
      void listKbs()
        .then(list => {
          setKbs(list)
          if (list.length && !kb) {
            setKb(list[0].name)
          }
        })
        .catch(() => undefined)
    }
  }, [mode, kbs.length, kb])

  const openDeck = useCallback(async (id: string) => {
    try {
      await window.hermesDesktop?.openPath?.(await getPptPath(id))
    } catch (e) {
      notifyError(e, '打开 PPT 失败')
    }
  }, [])

  const onPickFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    e.target.value = ''

    if (f) {
      setFile(f)
    }
  }

  const generate = useCallback(async () => {
    const r = req.trim()

    if (!r) {
      notify({ kind: 'error', message: '请输入 PPT 主题或大纲' })

      return
    }

    if (mode === 'kb' && !kb) {
      notify({ kind: 'error', message: '请选择知识库' })

      return
    }

    if (mode === 'doc' && !file) {
      notify({ kind: 'error', message: '请上传作为素材的文档' })

      return
    }

    setGenerating(true)

    try {
      let source: PptSource | undefined

      if (mode === 'kb') {
        source = { kb }
      } else if (mode === 'doc' && file) {
        source = { filename: file.name, dataB64: await readFileBase64(file) }
      }

      const deck = await createPpt(r, pages ? Number(pages) : undefined, source, withImages)
      notify({ kind: 'success', message: `已生成《${deck.title}》${deck.slide_count} 页` })
      setReq('')
      setPages('')
      await reload()
      void openDeck(deck.id)
    } catch (e) {
      notifyError(e, 'PPT 生成失败')
    } finally {
      setGenerating(false)
    }
  }, [req, pages, mode, kb, file, withImages, reload, openDeck])

  const removeDeck = useCallback(
    async (id: string) => {
      try {
        await deletePpt(id)
        await reload()
      } catch (e) {
        notifyError(e, '删除失败')
      }
    },
    [reload]
  )

  return (
    <div className="min-h-0 flex-1 overflow-auto px-6 pb-6">
      <div className="mx-auto w-full max-w-3xl">
        <p className="mb-2 text-xs text-muted-foreground">
          一句话/大纲生成可编辑 .pptx。内容可基于你的**知识库**或**上传文档**（更可靠、不靠模型编）。
        </p>

        <div className="mb-2">
          <Segmented disabled={generating} label="内容来源" onChange={setMode} options={SOURCES} value={mode} />
        </div>

        {mode === 'kb' && (
          <div className="mb-2 flex items-center gap-2">
            <span className="text-xs text-muted-foreground">选库</span>
            {kbs.length === 0 ? (
              <span className="text-xs text-muted-foreground">没有知识库，先去「知识库」建一个</span>
            ) : (
              <select
                className="rounded-lg border border-(--ui-stroke-tertiary) bg-background px-2 py-1.5 text-sm text-foreground outline-none focus:border-(--theme-primary)"
                disabled={generating}
                onChange={e => setKb(e.target.value)}
                value={kb}
              >
                {kbs.map(k => (
                  <option key={k.name} value={k.name}>
                    {k.name}（{k.doc_count} 篇）
                  </option>
                ))}
              </select>
            )}
          </div>
        )}

        {mode === 'doc' && (
          <div className="mb-2 flex items-center gap-2">
            <input accept=".pdf,.doc,.docx,.txt,.md,.markdown" className="hidden" onChange={onPickFile} ref={fileRef} type="file" />
            <Button disabled={generating} onClick={() => fileRef.current?.click()} size="xs" type="button" variant="ghost">
              <Codicon className="mr-1" name="cloud-upload" size="0.75rem" />
              上传文档
            </Button>
            {file && (
              <span className="flex items-center gap-1 rounded bg-muted px-1.5 py-0.5 text-[0.7rem] text-foreground">
                <Codicon name="file" size="0.7rem" />
                <span className="max-w-48 truncate">{file.name}</span>
                <button aria-label="移除" onClick={() => setFile(null)} type="button">
                  <Codicon className="hover:text-red-500" name="close" size="0.7rem" />
                </button>
              </span>
            )}
          </div>
        )}

        <textarea
          className="h-28 w-full resize-none rounded-lg border border-(--ui-stroke-tertiary) bg-background p-3 text-sm leading-relaxed text-foreground outline-none focus:border-(--theme-primary)"
          disabled={generating}
          onChange={e => setReq(e.target.value)}
          placeholder={
            mode === 'none'
              ? '例：做一份 12 页《AI 如何提升企业办公效率》汇报，面向管理层，结论先行'
              : '说明主题/角度，例：把这份材料做成 10 页面向管理层的汇报，突出结论与数据'
          }
          value={req}
        />
        <div className="mt-2 flex items-center gap-2">
          <input
            className="w-28 rounded-lg border border-(--ui-stroke-tertiary) bg-background px-2 py-1.5 text-xs text-foreground outline-none focus:border-(--theme-primary)"
            disabled={generating}
            onChange={e => setPages(e.target.value.replace(/[^0-9]/g, ''))}
            placeholder="页数(可选)"
            value={pages}
          />
          <button
            className={`flex items-center rounded-lg border px-2.5 py-1.5 text-xs transition disabled:opacity-60 ${
              withImages
                ? 'border-(--theme-primary) bg-(--theme-primary)/10 text-foreground'
                : 'border-(--ui-stroke-tertiary) text-muted-foreground hover:border-(--theme-primary) hover:text-foreground'
            }`}
            disabled={generating}
            onClick={() => setWithImages(v => !v)}
            title="给封面和章节页自动配图（较慢）"
            type="button"
          >
            <Codicon className="mr-1" name="device-camera" size="0.7rem" />
            自动配图
          </button>
          <Button disabled={generating} onClick={() => void generate()} size="sm" type="button" variant="secondary">
            {generating ? (
              <>
                <Codicon className="mr-1" name="loading" size="0.85rem" spinning />
                生成中…（约 20-40 秒）
              </>
            ) : (
              <>
                <Codicon className="mr-1" name="sparkle" size="0.85rem" />
                生成 PPT
              </>
            )}
          </Button>
        </div>

        <div className="mt-6">
          <p className="mb-2 text-xs font-medium text-muted-foreground">最近生成（{decks.length}）</p>
          {decks.length === 0 ? (
            <p className="text-xs text-muted-foreground">还没有生成过 PPT。</p>
          ) : (
            <div className="space-y-1.5">
              {decks.map(d => (
                <div className="flex items-center gap-2 rounded-lg border border-(--ui-stroke-tertiary) px-3 py-2" key={d.id}>
                  <span className="text-base">📊</span>
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-sm text-foreground">{d.title}</div>
                    <div className="text-[0.65rem] text-muted-foreground">{d.slide_count} 页 · {d.created_at?.replace('T', ' ')}</div>
                  </div>
                  <Button onClick={() => void openDeck(d.id)} size="xs" type="button" variant="secondary">
                    <Codicon className="mr-1" name="link-external" size="0.75rem" />
                    打开
                  </Button>
                  <button
                    aria-label="删除"
                    className="rounded p-1 text-muted-foreground transition hover:text-red-500"
                    onClick={() => void removeDeck(d.id)}
                    type="button"
                  >
                    <Codicon name="trash" size="0.8rem" />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
