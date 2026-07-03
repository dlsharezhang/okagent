// Ok Agent: knowledge-base management view (PRD-2.1 知识库管理).
import type * as React from 'react'
import { useCallback, useEffect, useMemo, useState } from 'react'

import { PageLoader } from '@/components/page-loader'
import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { useI18n } from '@/i18n'
import {
  addKbDocument,
  addKbText,
  addKbUrl,
  createKb,
  deleteKb,
  getKbDocContent,
  type KbDocument,
  type KbInfo,
  type KbProgress,
  kbProgress,
  listKbDocs,
  listKbs,
  reindexKb,
  removeKbDocument,
  reparseKb,
  setKbDocNote,
  updateKb
} from '@/lib/kb'
import { cn } from '@/lib/utils'
import { notify, notifyError } from '@/store/notifications'

import { useRefreshHotkey } from '../hooks/use-refresh-hotkey'
import { PAGE_INSET_X } from '../layout-constants'
import { PageSearchShell } from '../page-search-shell'
import type { SetStatusbarItemGroup } from '../shell/statusbar-controls'

import { RetrievalGraphDialog } from './retrieval-graph-dialog'

// 长操作进度（#36）→ 中文一行展示，如"解析文档 (3/23)：xxx.pdf"。
const KB_STAGE_LABELS: Record<string, string> = {
  parsing: '解析文档',
  chunking: '建立索引',
  embedding: '向量化',
  summarizing: '生成摘要'
}

function formatKbProgress(p: KbProgress): string {
  const label = KB_STAGE_LABELS[p.stage] ?? p.stage
  const count = p.total > 0 ? ` (${p.current}/${p.total})` : ''
  const detail = p.detail ? `：${p.detail}` : ''
  return `${label}${count}${detail}`
}

function formatSize(bytes: number): string {
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  }

  if (bytes >= 1024) {
    return `${(bytes / 1024).toFixed(0)} KB`
  }

  return `${bytes} B`
}

interface KnowledgeViewProps extends React.ComponentProps<'section'> {
  setStatusbarItemGroup?: SetStatusbarItemGroup
}

export function KnowledgeView({ setStatusbarItemGroup: _unused, ...props }: KnowledgeViewProps) {
  const { t } = useI18n()
  const k = t.knowledge
  const [query, setQuery] = useState('')
  const [kbs, setKbs] = useState<KbInfo[] | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const [expanded, setExpanded] = useState<string | null>(null)
  const [docsByKb, setDocsByKb] = useState<Record<string, KbDocument[]>>({})
  const [busyKb, setBusyKb] = useState<string | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<KbInfo | null>(null)
  const [editTarget, setEditTarget] = useState<KbInfo | null>(null)
  const [editDescription, setEditDescription] = useState('')
  const [noteTarget, setNoteTarget] = useState<{ kb: KbInfo; doc: KbDocument } | null>(null)
  const [noteValue, setNoteValue] = useState('')
  const [importProgress, setImportProgress] = useState<string | null>(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [createName, setCreateName] = useState('')
  const [createDescription, setCreateDescription] = useState('')
  const [graphTarget, setGraphTarget] = useState<KbInfo | null>(null)
  const [reparseTarget, setReparseTarget] = useState<KbInfo | null>(null)
  const [docPreviewTarget, setDocPreviewTarget] = useState<{ kb: KbInfo; doc: KbDocument } | null>(null)
  const [docPreviewContent, setDocPreviewContent] = useState<string | null>(null)
  // #32 摄入扩展：网址翻译入库 / 文字笔记（TODO: 文案后续随汉化体系入 i18n）
  const [urlTarget, setUrlTarget] = useState<KbInfo | null>(null)
  const [urlValue, setUrlValue] = useState('')
  const [textTarget, setTextTarget] = useState<KbInfo | null>(null)
  const [textTitle, setTextTitle] = useState('')
  const [textValue, setTextValue] = useState('')
  const [removeDocTarget, setRemoveDocTarget] = useState<{ kb: KbInfo; doc: KbDocument } | null>(null)

  const refresh = useCallback(async () => {
    setRefreshing(true)

    try {
      setKbs(await listKbs())
    } catch (err) {
      notifyError(err, k.loadListFailed)
    } finally {
      setRefreshing(false)
    }
  }, [k])

  useRefreshHotkey(refresh)

  useEffect(() => {
    void refresh()
  }, [refresh])

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase()

    return (kbs ?? [])
      .filter(kb => !q || kb.name.toLowerCase().includes(q) || kb.description.toLowerCase().includes(q))
      .sort((a, b) => a.name.localeCompare(b.name))
  }, [kbs, query])

  const loadDocs = useCallback(async (name: string) => {
    try {
      const documents = await listKbDocs(name)
      setDocsByKb(current => ({ ...current, [name]: documents }))
    } catch (err) {
      notifyError(err, k.loadDocsFailed(name))
    }
  }, [k])

  async function handleToggleExpand(kb: KbInfo) {
    const next = expanded === kb.name ? null : kb.name
    setExpanded(next)

    if (next && !docsByKb[next]) {
      await loadDocs(next)
    }
  }

  async function handleCreate() {
    const name = createName.trim()

    if (!name) {
      return
    }

    setBusyKb(name)

    try {
      await createKb(name, createDescription.trim())
      setCreateOpen(false)
      setCreateName('')
      setCreateDescription('')
      notify({ kind: 'success', title: k.created, message: name })
      await refresh()
    } catch (err) {
      notifyError(err, k.createFailed)
    } finally {
      setBusyKb(null)
    }
  }

  async function handleSaveDescription() {
    if (!editTarget) {
      return
    }

    setBusyKb(editTarget.name)

    try {
      await updateKb(editTarget.name, editDescription.trim())
      setEditTarget(null)
      await refresh()
    } catch (err) {
      notifyError(err, k.saveFailed)
    } finally {
      setBusyKb(null)
    }
  }

  // ConfirmDialog owns the pending/error beat: throwing keeps it open with an
  // inline error, so no try/catch here.
  async function handleDelete() {
    if (!deleteTarget) {
      return
    }

    const name = deleteTarget.name
    await deleteKb(name)
    setExpanded(current => (current === name ? null : current))
    notify({ kind: 'success', title: k.kbDeleted, message: name })
    await refresh()
  }

  async function handleAddDocuments(kb: KbInfo) {
    let paths: string[] = []

    try {
      paths = await window.hermesDesktop.selectPaths({
        title: k.importDocTo(kb.name),
        filters: [
          {
            name: k.importFilterName,
            extensions: ['md', 'pdf', 'docx', 'txt', 'csv', 'xlsx', 'pptx', 'jpg', 'jpeg', 'png', 'webp', 'bmp', 'tif', 'tiff']
          }
        ],
        multiple: true
      })
    } catch {
      return
    }

    if (!paths || paths.length === 0) {
      return
    }

    setBusyKb(kb.name)

    // 逐文件独立导入：单个失败不中断整批，最后汇总成败。
    const baseName = (p: string) => p.replace(/\\/g, '/').split('/').pop() || p
    const failures: string[] = []
    let okCount = 0

    for (let i = 0; i < paths.length; i++) {
      const path = paths[i]
      setImportProgress(k.importProgress(i + 1, paths.length, baseName(path)))

      try {
        const r = await addKbDocument(kb.name, path)

        if (r.status === 'ok') {
          okCount += 1
        } else {
          failures.push(`${baseName(path)}：${r.message}`)
        }
      } catch (err) {
        // RPC/网关层异常（非业务失败）
        failures.push(`${baseName(path)}：${err instanceof Error ? err.message : String(err)}`)
      }
    }

    setImportProgress(null)
    setBusyKb(null)
    await Promise.all([loadDocs(kb.name), refresh()])

    if (failures.length === 0) {
      notify({ kind: 'success', title: k.imported, message: k.importedCount(okCount) })
    } else if (okCount === 0) {
      notify({ kind: 'error', title: k.importAllFailed, message: failures.join('\n') })
    } else {
      notify({ kind: 'error', title: k.importPartial(okCount, failures.length), message: failures.join('\n') })
    }
  }

  async function handleAddUrl() {
    if (!urlTarget) {
      return
    }
    const kb = urlTarget
    const url = urlValue.trim()
    if (!url) {
      return
    }
    // 摄入耗时（抓取+翻译十几秒）：先关对话框 + 进度提示，不卡着对话框等
    setUrlTarget(null)
    setUrlValue('')
    setBusyKb(kb.name)
    setImportProgress(`正在抓取并翻译网页（十几秒）…`)
    try {
      const r = await addKbUrl(kb.name, url)
      if (r.status === 'ok') {
        notify({ kind: 'success', title: '已摄入网页', message: r.title || url })
        await Promise.all([loadDocs(kb.name), refresh()])
      } else {
        notify({ kind: 'error', title: '网页摄入失败', message: r.message })
      }
    } catch (err) {
      notify({ kind: 'error', title: '网页摄入失败', message: err instanceof Error ? err.message : String(err) })
    } finally {
      setImportProgress(null)
      setBusyKb(null)
    }
  }

  async function handleAddText() {
    if (!textTarget) {
      return
    }
    const kb = textTarget
    const title = textTitle.trim()
    const text = textValue
    if (!text.trim()) {
      return
    }
    setTextTarget(null)
    setTextTitle('')
    setTextValue('')
    setBusyKb(kb.name)
    try {
      const r = await addKbText(kb.name, title, text)
      if (r.status === 'ok') {
        notify({ kind: 'success', title: '已入库笔记', message: title || '笔记' })
        await Promise.all([loadDocs(kb.name), refresh()])
      } else {
        notify({ kind: 'error', title: '笔记入库失败', message: r.message })
      }
    } catch (err) {
      notify({ kind: 'error', title: '笔记入库失败', message: err instanceof Error ? err.message : String(err) })
    } finally {
      setBusyKb(null)
    }
  }

  async function handleSaveNote() {
    if (!noteTarget) {
      return
    }

    const { kb, doc } = noteTarget
    setBusyKb(kb.name)

    try {
      await setKbDocNote(kb.name, doc.name, noteValue.trim())
      setNoteTarget(null)
      notify({ kind: 'success', title: k.docNoteSaved, message: doc.name })
      await loadDocs(kb.name)
    } catch (err) {
      notifyError(err, k.docNoteSaveFailed)
    } finally {
      setBusyKb(null)
    }
  }

  async function handleReindex(kb: KbInfo) {
    setBusyKb(kb.name)
    setImportProgress(k.reindexing)

    try {
      const r = await reindexKb(kb.name)
      notify({ kind: 'success', title: k.reindexed, message: k.stats(r.doc_count, r.indexed_chunks) })
      await Promise.all([loadDocs(kb.name), refresh()])
    } catch (err) {
      notifyError(err, k.reindexFailed)
    } finally {
      setImportProgress(null)
      setBusyKb(null)
    }
  }

  async function handleReparse(kb: KbInfo) {
    setReparseTarget(null)
    setBusyKb(kb.name)
    setImportProgress(k.reparsing)

    // RPC 与进度轮询并发：reparse 在网关线程池跑（不阻塞），同时轮询 kb.progress 显示
    // 具体进展（解析/分块/嵌入/后台摘要）。轮询到 RPC 完成且无进行中进度即收尾（#36）。
    let rpcResult: Awaited<ReturnType<typeof reparseKb>> | null = null
    let rpcErr: unknown = null
    let rpcDone = false
    const rpc = reparseKb(kb.name)
      .then(r => {
        rpcResult = r
      })
      .catch(e => {
        rpcErr = e
      })
      .finally(() => {
        rpcDone = true
      })

    for (let i = 0; i < 3000; i++) {
      try {
        const { progress } = await kbProgress(kb.name)
        if (progress) {
          setImportProgress(formatKbProgress(progress))
        } else if (rpcDone) {
          break
        }
      } catch {
        if (rpcDone) {
          break
        }
      }
      await new Promise(resolve => setTimeout(resolve, 600))
    }
    await rpc

    setImportProgress(null)
    setBusyKb(null)
    if (rpcErr) {
      notifyError(rpcErr, k.reparseFailed)
      return
    }
    const r = rpcResult!
    const msg =
      r.failed > 0 ? k.reparsePartial(r.reparsed, r.failed) : k.reparseDone(r.reparsed, r.indexed_chunks)
    notify({
      kind: r.failed > 0 ? 'error' : 'success',
      title: k.reparsed,
      message: r.failed > 0 ? `${msg}\n${r.details.join('\n')}` : msg
    })
    await Promise.all([loadDocs(kb.name), refresh()])
  }

  async function handleViewDoc(kb: KbInfo, doc: KbDocument) {
    setDocPreviewTarget({ kb, doc })
    setDocPreviewContent(null)

    try {
      const r = await getKbDocContent(kb.name, doc.name)
      setDocPreviewContent(r.content)
    } catch (err) {
      notifyError(err, k.docPreviewFailed)
      setDocPreviewTarget(null)
    }
  }

  function handleOpenDoc(doc: KbDocument) {
    // 网页摄入 → 打开原文链接；其他 → 用系统默认软件打开原始文件（pdf/word/md…）。
    // openExternal 只认 URL：本地裸路径要转成 file:// URL（main 进程再 shell.openPath）。
    if (doc.source_url) {
      void window.hermesDesktop?.openExternal?.(doc.source_url)
    } else if (doc.path) {
      void window.hermesDesktop?.openExternal?.(`file://${encodeURI(doc.path)}`)
    }
  }

  async function handleConfirmRemoveDoc() {
    if (!removeDocTarget) {
      return
    }
    const { kb, doc } = removeDocTarget
    setBusyKb(kb.name)

    try {
      await removeKbDocument(kb.name, doc.name)
      notify({ kind: 'success', title: k.docDeleted, message: doc.name })
      setRemoveDocTarget(null)
      await Promise.all([loadDocs(kb.name), refresh()])
    } catch (err) {
      notifyError(err, k.docDeleteFailed)
      throw err // 让 ConfirmDialog 保持打开、显示错误
    } finally {
      setBusyKb(null)
    }
  }

  return (
    <PageSearchShell
      {...props}
      onSearchChange={setQuery}
      searchHidden={(kbs?.length ?? 0) === 0}
      searchPlaceholder={k.searchPlaceholder}
      searchTrailingAction={
        <div className="flex items-center gap-1">
          <Button
            aria-label={k.newKb}
            onClick={() => setCreateOpen(true)}
            size="icon-xs"
            title={k.newKb}
            type="button"
            variant="ghost"
          >
            <Codicon name="add" size="0.875rem" />
          </Button>
          <Button
            aria-label={refreshing ? k.refreshing : k.refresh}
            className="text-(--ui-text-tertiary) hover:bg-transparent hover:text-foreground"
            disabled={refreshing}
            onClick={() => void refresh()}
            size="icon-xs"
            title={refreshing ? k.refreshing : k.refresh}
            type="button"
            variant="ghost"
          >
            <Codicon name="refresh" size="0.875rem" spinning={refreshing} />
          </Button>
        </div>
      }
      searchValue={query}
    >
      {!kbs ? (
        <PageLoader label={k.loading} />
      ) : (
        <div className={cn('h-full overflow-y-auto py-3', PAGE_INSET_X)}>
          {visible.length === 0 ? (
            <div className="grid min-h-52 place-items-center text-center">
              <div>
                <div className="text-sm font-medium">{k.emptyTitle}</div>
                <div className="mt-1 text-xs text-muted-foreground">{k.emptyHint}</div>
                <Button className="mt-3" onClick={() => setCreateOpen(true)} size="sm" type="button">
                  {k.newKb}
                </Button>
              </div>
            </div>
          ) : (
            <div>
              {visible.map(kb => {
                const isExpanded = expanded === kb.name
                const docs = docsByKb[kb.name]
                const busy = busyKb === kb.name

                return (
                  <div className="px-0 py-2.5" key={kb.name}>
                    <div className="flex items-center justify-between gap-2">
                      <button
                        aria-expanded={isExpanded}
                        className="flex min-w-0 cursor-pointer items-center gap-2 text-left outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
                        onClick={() => void handleToggleExpand(kb)}
                        type="button"
                      >
                        <Codicon
                          className="shrink-0 text-(--ui-text-tertiary)"
                          name={isExpanded ? 'chevron-down' : 'chevron-right'}
                          size="0.8rem"
                        />
                        <Codicon className="shrink-0" name="library" size="0.9rem" />
                        <span className="truncate text-sm font-medium">{kb.name}</span>
                        <span className="shrink-0 text-xs text-muted-foreground">
                          {k.stats(kb.doc_count, kb.indexed_chunks)}
                          {kb.unindexed ? k.unindexed : ''}
                        </span>
                      </button>
                      <div className="flex shrink-0 items-center gap-1">
                        <Button
                          aria-label={k.importDocTo(kb.name)}
                          disabled={busy}
                          onClick={() => void handleAddDocuments(kb)}
                          size="icon-xs"
                          title={k.importDoc}
                          type="button"
                          variant="ghost"
                        >
                          <Codicon name="cloud-upload" size="0.875rem" spinning={busy} />
                        </Button>
                        <Button
                          aria-label={`网址摄入: ${kb.name}`}
                          disabled={busy}
                          onClick={() => {
                            setUrlTarget(kb)
                            setUrlValue('')
                          }}
                          size="icon-xs"
                          title="网址摄入（抓取+翻译入库）"
                          type="button"
                          variant="ghost"
                        >
                          <Codicon name="link" size="0.875rem" />
                        </Button>
                        <Button
                          aria-label={`文字笔记: ${kb.name}`}
                          disabled={busy}
                          onClick={() => {
                            setTextTarget(kb)
                            setTextTitle('')
                            setTextValue('')
                          }}
                          size="icon-xs"
                          title="粘贴文字入库"
                          type="button"
                          variant="ghost"
                        >
                          <Codicon name="note" size="0.875rem" />
                        </Button>
                        <Button
                          aria-label={`${k.retrievalGraph}: ${kb.name}`}
                          disabled={busy}
                          onClick={() => setGraphTarget(kb)}
                          size="icon-xs"
                          title={k.retrievalGraph}
                          type="button"
                          variant="ghost"
                        >
                          <Codicon name="type-hierarchy-sub" size="0.875rem" />
                        </Button>
                        <Button
                          aria-label={`${k.reindex2}: ${kb.name}`}
                          disabled={busy}
                          onClick={() => void handleReindex(kb)}
                          size="icon-xs"
                          title={k.reindex2}
                          type="button"
                          variant="ghost"
                        >
                          <Codicon name="sync" size="0.875rem" />
                        </Button>
                        <Button
                          aria-label={`${k.reparse}: ${kb.name}`}
                          disabled={busy}
                          onClick={() => setReparseTarget(kb)}
                          size="icon-xs"
                          title={k.reparse}
                          type="button"
                          variant="ghost"
                        >
                          <Codicon name="run-all" size="0.875rem" />
                        </Button>
                        <Button
                          aria-label={k.editTitle(kb.name)}
                          disabled={busy}
                          onClick={() => {
                            setEditTarget(kb)
                            setEditDescription(kb.description)
                          }}
                          size="icon-xs"
                          title={k.editDesc}
                          type="button"
                          variant="ghost"
                        >
                          <Codicon name="edit" size="0.875rem" />
                        </Button>
                        <Button
                          aria-label={`${k.deleteKb}: ${kb.name}`}
                          className="hover:text-destructive"
                          disabled={busy}
                          onClick={() => setDeleteTarget(kb)}
                          size="icon-xs"
                          title={k.deleteKb}
                          type="button"
                          variant="ghost"
                        >
                          <Codicon name="trash" size="0.875rem" />
                        </Button>
                      </div>
                    </div>
                    {kb.description && <p className="mt-1 pl-9 text-xs text-muted-foreground">{kb.description}</p>}
                    {busy && importProgress && (
                      <p className="mt-1 pl-9 text-xs text-(--ui-accent)">{importProgress}</p>
                    )}
                    {isExpanded && (
                      <div className="mt-2 pl-9">
                        {!docs ? (
                          <div className="text-xs text-muted-foreground">{k.docsLoading}</div>
                        ) : docs.length === 0 ? (
                          <div className="text-xs text-muted-foreground">{k.docsEmpty}</div>
                        ) : (
                          <div className="space-y-1">
                            {docs.map(doc => (
                              <div className="text-xs" key={doc.path}>
                                <div className="flex items-center justify-between gap-2">
                                  <div className="flex min-w-0 items-center gap-1.5">
                                    <Codicon
                                      className="shrink-0 text-(--ui-text-tertiary)"
                                      name="file"
                                      size="0.75rem"
                                    />
                                    <span className="truncate">{doc.name}</span>
                                    <span className="shrink-0 text-(--ui-text-tertiary)">{formatSize(doc.size)}</span>
                                  </div>
                                  <div className="flex shrink-0 items-center gap-1">
                                    <Button
                                      aria-label={k.docNoteTitle(doc.name)}
                                      className={cn(
                                        'h-5 gap-1 px-1.5 text-[0.7rem]',
                                        doc.note
                                          ? 'text-(--ui-accent)'
                                          : 'text-(--ui-text-tertiary) hover:text-foreground'
                                      )}
                                      disabled={busy}
                                      onClick={() => {
                                        setNoteValue(doc.note ?? '')
                                        setNoteTarget({ kb, doc })
                                      }}
                                      size="sm"
                                      title={doc.note ? k.docNoteEdit : k.docNoteAdd}
                                      type="button"
                                      variant="ghost"
                                    >
                                      <Codicon name="note" size="0.7rem" />
                                      {doc.note ? k.docNoteEdit : k.docNoteAdd}
                                    </Button>
                                    <Button
                                      aria-label={`打开: ${doc.name}`}
                                      disabled={busy}
                                      onClick={() => handleOpenDoc(doc)}
                                      size="icon-xs"
                                      title={doc.source_url ? '打开原文链接' : '用系统软件打开原文件'}
                                      type="button"
                                      variant="ghost"
                                    >
                                      <Codicon name={doc.source_url ? 'link-external' : 'go-to-file'} size="0.7rem" />
                                    </Button>
                                    <Button
                                      aria-label={`${k.docPreview}: ${doc.name}`}
                                      disabled={busy}
                                      onClick={() => void handleViewDoc(kb, doc)}
                                      size="icon-xs"
                                      title={k.docPreview}
                                      type="button"
                                      variant="ghost"
                                    >
                                      <Codicon name="file-code" size="0.7rem" />
                                    </Button>
                                    <Button
                                      aria-label={`${k.deleteDoc}: ${doc.name}`}
                                      className="hover:text-destructive"
                                      disabled={busy}
                                      onClick={() => setRemoveDocTarget({ kb, doc })}
                                      size="icon-xs"
                                      title={k.deleteDoc}
                                      type="button"
                                      variant="ghost"
                                    >
                                      <Codicon name="close" size="0.7rem" />
                                    </Button>
                                  </div>
                                </div>
                                {doc.note && (
                                  <p className="mt-0.5 pl-5 text-[0.7rem] leading-snug text-(--ui-text-tertiary)">
                                    <span className="text-(--ui-accent)">{k.docNote}：</span>
                                    {doc.note}
                                  </p>
                                )}
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </div>
      )}

      <Dialog onOpenChange={setCreateOpen} open={createOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{k.newKb}</DialogTitle>
            <DialogDescription>{k.createIntro}</DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <Input
              autoFocus
              onChange={e => setCreateName(e.target.value)}
              placeholder={k.namePlaceholder}
              value={createName}
            />
            <Input
              onChange={e => setCreateDescription(e.target.value)}
              placeholder={k.descOptionalPlaceholder}
              value={createDescription}
            />
          </div>
          <DialogFooter>
            <Button onClick={() => setCreateOpen(false)} type="button" variant="ghost">
              {t.common.cancel}
            </Button>
            <Button disabled={!createName.trim() || busyKb !== null} onClick={() => void handleCreate()} type="button">
              {k.createAction}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog onOpenChange={open => !open && setEditTarget(null)} open={editTarget !== null}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{k.editTitle(editTarget?.name ?? '')}</DialogTitle>
          </DialogHeader>
          <Input
            autoFocus
            onChange={e => setEditDescription(e.target.value)}
            placeholder={k.descPlaceholder}
            value={editDescription}
          />
          <DialogFooter>
            <Button onClick={() => setEditTarget(null)} type="button" variant="ghost">
              {t.common.cancel}
            </Button>
            <Button disabled={busyKb !== null} onClick={() => void handleSaveDescription()} type="button">
              {t.common.save}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog onOpenChange={open => !open && setNoteTarget(null)} open={noteTarget !== null}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{k.docNoteTitle(noteTarget?.doc.name ?? '')}</DialogTitle>
            <DialogDescription>{k.docNoteHint}</DialogDescription>
          </DialogHeader>
          <textarea
            autoFocus
            className="min-h-24 w-full resize-y rounded-md border border-input bg-transparent px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
            onChange={e => setNoteValue(e.target.value)}
            placeholder={k.docNotePlaceholder}
            value={noteValue}
          />
          <DialogFooter>
            <Button onClick={() => setNoteTarget(null)} type="button" variant="ghost">
              {t.common.cancel}
            </Button>
            <Button disabled={busyKb !== null} onClick={() => void handleSaveNote()} type="button">
              {t.common.save}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog onOpenChange={open => !open && setUrlTarget(null)} open={urlTarget !== null}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{`从网址摄入到「${urlTarget?.name ?? ''}」`}</DialogTitle>
            <DialogDescription>抓取网页正文、翻译成中文入库并保留原文链接（含 LLM 翻译，可能耗时十几秒）。</DialogDescription>
          </DialogHeader>
          <Input
            autoFocus
            onChange={e => setUrlValue(e.target.value)}
            placeholder="https://…"
            value={urlValue}
          />
          <DialogFooter>
            <Button onClick={() => setUrlTarget(null)} type="button" variant="ghost">
              {t.common.cancel}
            </Button>
            <Button disabled={busyKb !== null || !urlValue.trim()} onClick={() => void handleAddUrl()} type="button">
              摄入
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog onOpenChange={open => !open && setTextTarget(null)} open={textTarget !== null}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{`粘贴文字到「${textTarget?.name ?? ''}」`}</DialogTitle>
            <DialogDescription>把一段文字（想法 / 经验 / 摘录）直接入库，原样保存。</DialogDescription>
          </DialogHeader>
          <Input
            className="mb-2"
            onChange={e => setTextTitle(e.target.value)}
            placeholder="标题（可选）"
            value={textTitle}
          />
          <textarea
            className="min-h-32 w-full resize-y rounded-md border border-input bg-transparent px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
            onChange={e => setTextValue(e.target.value)}
            placeholder="正文…"
            value={textValue}
          />
          <DialogFooter>
            <Button onClick={() => setTextTarget(null)} type="button" variant="ghost">
              {t.common.cancel}
            </Button>
            <Button disabled={busyKb !== null || !textValue.trim()} onClick={() => void handleAddText()} type="button">
              入库
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        confirmLabel={t.common.delete}
        description={`确定删除文档「${removeDocTarget?.doc.name ?? ''}」？删除后会从索引中移除，不可撤销。`}
        destructive
        onClose={() => setRemoveDocTarget(null)}
        onConfirm={handleConfirmRemoveDoc}
        open={removeDocTarget !== null}
        title="删除文档"
      />

      <ConfirmDialog
        confirmLabel={t.common.delete}
        description={k.deleteDialogDescription(deleteTarget?.name ?? '')}
        destructive
        onClose={() => setDeleteTarget(null)}
        onConfirm={handleDelete}
        open={deleteTarget !== null}
        title={k.deleteDialogTitle}
      />

      <RetrievalGraphDialog kb={graphTarget} onClose={() => setGraphTarget(null)} open={graphTarget !== null} />

      <Dialog onOpenChange={open => !open && setDocPreviewTarget(null)} open={docPreviewTarget !== null}>
        <DialogContent className="max-w-[820px]">
          <DialogHeader>
            <DialogTitle>{k.docPreviewTitle(docPreviewTarget?.doc.name ?? '')}</DialogTitle>
            <DialogDescription>{k.docPreviewHint}</DialogDescription>
          </DialogHeader>
          {docPreviewContent === null ? (
            <div className="grid min-h-40 place-items-center text-xs text-muted-foreground">{k.docPreviewLoading}</div>
          ) : (
            <pre className="max-h-[60vh] overflow-auto whitespace-pre-wrap rounded-md bg-(--ui-chat-bubble-background) p-3 text-[0.72rem] leading-relaxed text-foreground">
              {docPreviewContent || k.docPreviewEmpty}
            </pre>
          )}
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        confirmLabel={k.reparse}
        description={k.reparseConfirmDesc}
        onClose={() => setReparseTarget(null)}
        onConfirm={async () => {
          if (reparseTarget) {
            await handleReparse(reparseTarget)
          }
        }}
        open={reparseTarget !== null}
        title={k.reparseConfirmTitle(reparseTarget?.name ?? '')}
      />
    </PageSearchShell>
  )
}
