// Ok Agent: 「研究」view — manage deep-research 研究制品 as topics with 历次 reports.
// 列表 + 继续研究（回关联会话）+ 查看研究报告（历次列表→只读 markdown）+ 删除（删整主题）。
import type * as React from 'react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { PageLoader } from '@/components/page-loader'
import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useI18n } from '@/i18n'
import {
  deleteResearchTopic,
  getResearchPdf,
  listResearchReports,
  listResearchTopics,
  type ResearchReportMeta,
  type ResearchTopic
} from '@/lib/research'
import { cn } from '@/lib/utils'
import { notify, notifyError } from '@/store/notifications'

import { PAGE_INSET_X } from '../layout-constants'
import { PageSearchShell } from '../page-search-shell'
import { NEW_CHAT_ROUTE, sessionRoute } from '../routes'
import type { SetStatusbarItemGroup } from '../shell/statusbar-controls'

interface ResearchViewProps extends React.ComponentProps<'section'> {
  setStatusbarItemGroup?: SetStatusbarItemGroup
}

function fmtTime(mtime: number): string {
  if (!mtime) {
    return ''
  }

  return new Date(mtime * 1000).toLocaleString()
}

export function ResearchView({ setStatusbarItemGroup: _unused, ...props }: ResearchViewProps) {
  const { t } = useI18n()
  const r = t.research
  const navigate = useNavigate()

  const [topics, setTopics] = useState<ResearchTopic[] | null>(null)
  const [query, setQuery] = useState('')
  const [refreshing, setRefreshing] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<ResearchTopic | null>(null)

  // 查看研究报告：viewTarget=主题；reports=历次列表；openReport=正在只读的单份
  const [viewTarget, setViewTarget] = useState<ResearchTopic | null>(null)
  const [reports, setReports] = useState<ResearchReportMeta[] | null>(null)
  // openReport.url = 后端渲染的 PDF blob URL（Electron 内置阅读器展示）。
  const [openReport, setOpenReport] = useState<{ meta: ResearchReportMeta; url: string } | null>(null)
  const [pdfLoading, setPdfLoading] = useState(false)

  const refresh = useCallback(async () => {
    setRefreshing(true)

    try {
      setTopics(await listResearchTopics())
    } catch (err) {
      notifyError(err, r.loadFailed)
    } finally {
      setRefreshing(false)
    }
  }, [r.loadFailed])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase()

    return (topics ?? []).filter(tp => !q || tp.title.toLowerCase().includes(q) || tp.topic.toLowerCase().includes(q))
  }, [topics, query])

  // 继续研究 / 跳到关联会话；无 session_id 退化为新开对话。
  const openSession = useCallback(
    (tp: ResearchTopic) => {
      navigate(tp.session_id ? sessionRoute(tp.session_id) : NEW_CHAT_ROUTE)
    },
    [navigate]
  )

  async function openReportsDialog(tp: ResearchTopic) {
    setViewTarget(tp)
    setReports(null)
    setOpenReport(null)

    try {
      const list = await listResearchReports(tp.slug)
      setReports(list)

      // 只有 1 份报告时直接打开它，免去选择列表这一步（需求一）。
      if (list.length === 1) {
        void openOneReport(tp, list[0])
      }
    } catch (err) {
      notifyError(err, r.reportLoadFailed)
    }
  }

  async function openOneReport(tp: ResearchTopic, meta: ResearchReportMeta) {
    setPdfLoading(true)

    try {
      const res = await getResearchPdf(tp.slug, meta.file)
      const bytes = Uint8Array.from(atob(res.pdf_base64), c => c.charCodeAt(0))
      const url = URL.createObjectURL(new Blob([bytes], { type: 'application/pdf' }))
      setOpenReport(prev => {
        if (prev) {
          URL.revokeObjectURL(prev.url)
        }

        return { meta, url }
      })
    } catch (err) {
      notifyError(err, r.reportLoadFailed)
    } finally {
      setPdfLoading(false)
    }
  }

  // 只删该主题的全部历次报告，聊天记录与知识库保留。
  async function handleDelete() {
    if (!deleteTarget) {
      return
    }

    await deleteResearchTopic(deleteTarget.slug)
    setDeleteTarget(null)
    notify({ kind: 'success', message: r.deleted })
    await refresh()
  }

  function discardOpenReport() {
    setOpenReport(prev => {
      if (prev) {
        URL.revokeObjectURL(prev.url)
      }

      return null
    })
  }

  function closeViewer() {
    discardOpenReport()
    setViewTarget(null)
    setReports(null)
  }

  return (
    <PageSearchShell
      {...props}
      onSearchChange={setQuery}
      searchHidden={(topics?.length ?? 0) === 0}
      searchPlaceholder={r.searchPlaceholder}
      searchTrailingAction={
        <Button
          aria-label={refreshing ? r.refreshing : r.refresh}
          className="text-(--ui-text-tertiary) hover:bg-transparent hover:text-foreground"
          disabled={refreshing}
          onClick={() => void refresh()}
          size="icon-xs"
          title={refreshing ? r.refreshing : r.refresh}
          type="button"
          variant="ghost"
        >
          <Codicon name="refresh" size="0.875rem" spinning={refreshing} />
        </Button>
      }
      searchValue={query}
    >
      {!topics ? (
        <PageLoader label={r.loading} />
      ) : (
        <div className={cn('h-full overflow-y-auto py-3', PAGE_INSET_X)}>
          {visible.length === 0 ? (
            <div className="grid min-h-52 place-items-center text-center">
              <div>
                <div className="text-sm font-medium">{r.emptyTitle}</div>
                <div className="mt-1 text-xs text-muted-foreground">{r.emptyHint}</div>
              </div>
            </div>
          ) : (
            <div>
              {visible.map(tp => (
                <div className="px-0 py-2.5" key={tp.slug}>
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-2">
                      <Codicon className="shrink-0 text-(--ui-text-tertiary)" name="search" size="0.95rem" />
                      <div className="min-w-0">
                        <div className="truncate text-sm font-medium">{tp.title}</div>
                        <div className="mt-0.5 flex items-center gap-2 text-xs text-muted-foreground">
                          <span className="shrink-0">{r.reportCount(tp.report_count)}</span>
                          {tp.latest_time ? <span className="truncate">{fmtTime(tp.latest_time)}</span> : null}
                        </div>
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      <Button onClick={() => openSession(tp)} size="sm" type="button" variant="ghost">
                        {r.continueResearch}
                      </Button>
                      <Button onClick={() => void openReportsDialog(tp)} size="sm" type="button" variant="ghost">
                        {r.viewReports}
                      </Button>
                      <Button
                        aria-label={r.delete}
                        className="text-(--ui-text-tertiary) hover:text-destructive"
                        onClick={() => setDeleteTarget(tp)}
                        size="icon-xs"
                        title={r.delete}
                        type="button"
                        variant="ghost"
                      >
                        <Codicon name="trash" size="0.875rem" />
                      </Button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      <ConfirmDialog
        confirmLabel={r.delete}
        description={r.deleteConfirmDesc}
        destructive
        onClose={() => setDeleteTarget(null)}
        onConfirm={handleDelete}
        open={deleteTarget !== null}
        title={deleteTarget ? r.deleteConfirmTitle(deleteTarget.title) : ''}
      />

      <Dialog onOpenChange={open => !open && closeViewer()} open={viewTarget !== null}>
        <DialogContent className="max-w-[860px]">
          <DialogHeader>
            <DialogTitle>{openReport ? openReport.meta.title : r.reportsTitle(viewTarget?.title ?? '')}</DialogTitle>
            {!openReport && <DialogDescription>{r.reportsHint}</DialogDescription>}
          </DialogHeader>

          {openReport ? (
            <div className="flex min-h-0 flex-col gap-2">
              <div>
                <Button onClick={discardOpenReport} size="xs" type="button" variant="ghost">
                  {r.backToList}
                </Button>
              </div>
              <iframe
                className="h-[68vh] w-full rounded-md border border-border/60 bg-white"
                src={openReport.url}
                title={openReport.meta.title}
              />
            </div>
          ) : pdfLoading ? (
            <div className="grid min-h-40 place-items-center text-xs text-muted-foreground">{r.reportRendering}</div>
          ) : reports === null ? (
            <div className="grid min-h-40 place-items-center text-xs text-muted-foreground">{r.reportsLoading}</div>
          ) : reports.length === 0 ? (
            <div className="grid min-h-40 place-items-center text-xs text-muted-foreground">{r.reportsEmpty}</div>
          ) : (
            <div className="max-h-[62vh] overflow-auto">
              {reports.map((meta, idx) => (
                <button
                  className="flex w-full items-center justify-between gap-2 rounded-md px-2 py-2 text-left hover:bg-(--ui-row-hover-background)"
                  key={meta.file}
                  onClick={() => viewTarget && void openOneReport(viewTarget, meta)}
                  type="button"
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="shrink-0 text-xs text-muted-foreground">#{reports.length - idx}</span>
                    <span className="truncate text-sm">{meta.title}</span>
                  </div>
                  <span className="shrink-0 text-xs text-muted-foreground">{meta.created || fmtTime(meta.mtime)}</span>
                </button>
              ))}
            </div>
          )}
        </DialogContent>
      </Dialog>
    </PageSearchShell>
  )
}
