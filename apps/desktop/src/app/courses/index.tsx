// Ok Agent: 「我的课程」view — manage domain-tutor 学习档案 as courses.
// 列表 + 继续学习（回到关联会话）+ 查看学习资料（完整对话）+ 删除（只删进度档案）。
import type * as React from 'react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { PageLoader } from '@/components/page-loader'
import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { useI18n } from '@/i18n'
import { type Course, deleteCourse, listCourses } from '@/lib/courses'
import { cn } from '@/lib/utils'
import { notify, notifyError } from '@/store/notifications'

import { PAGE_INSET_X } from '../layout-constants'
import { PageSearchShell } from '../page-search-shell'
import { NEW_CHAT_ROUTE, sessionRoute } from '../routes'
import type { SetStatusbarItemGroup } from '../shell/statusbar-controls'

interface CoursesViewProps extends React.ComponentProps<'section'> {
  setStatusbarItemGroup?: SetStatusbarItemGroup
}

export function CoursesView({ setStatusbarItemGroup: _unused, ...props }: CoursesViewProps) {
  const { t } = useI18n()
  const c = t.courses
  const navigate = useNavigate()

  const [courses, setCourses] = useState<Course[] | null>(null)
  const [query, setQuery] = useState('')
  const [refreshing, setRefreshing] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<Course | null>(null)

  const refresh = useCallback(async () => {
    setRefreshing(true)

    try {
      setCourses(await listCourses())
    } catch (err) {
      notifyError(err, c.loadFailed)
    } finally {
      setRefreshing(false)
    }
  }, [c.loadFailed])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase()

    return (courses ?? []).filter(
      course => !q || course.title.toLowerCase().includes(q) || course.current_module.toLowerCase().includes(q)
    )
  }, [courses, query])

  // 继续学习 / 查看学习资料 都落到该课程关联的聊天会话；无关联会话时退化为新开对话。
  const openSession = useCallback(
    (course: Course) => {
      navigate(course.session_id ? sessionRoute(course.session_id) : NEW_CHAT_ROUTE)
    },
    [navigate]
  )

  // 只删学习进度档案，聊天记录与知识库保留。
  async function handleDelete() {
    if (!deleteTarget) {
      return
    }

    await deleteCourse(deleteTarget.slug)
    setDeleteTarget(null)
    notify({ kind: 'success', message: c.deleted })
    await refresh()
  }

  return (
    <PageSearchShell
      {...props}
      onSearchChange={setQuery}
      searchHidden={(courses?.length ?? 0) === 0}
      searchPlaceholder={c.searchPlaceholder}
      searchTrailingAction={
        <Button
          aria-label={refreshing ? c.refreshing : c.refresh}
          className="text-(--ui-text-tertiary) hover:bg-transparent hover:text-foreground"
          disabled={refreshing}
          onClick={() => void refresh()}
          size="icon-xs"
          title={refreshing ? c.refreshing : c.refresh}
          type="button"
          variant="ghost"
        >
          <Codicon name="refresh" size="0.875rem" spinning={refreshing} />
        </Button>
      }
      searchValue={query}
    >
      {!courses ? (
        <PageLoader label={c.loading} />
      ) : (
        <div className={cn('h-full overflow-y-auto py-3', PAGE_INSET_X)}>
          {visible.length === 0 ? (
            <div className="grid min-h-52 place-items-center text-center">
              <div>
                <div className="text-sm font-medium">{c.emptyTitle}</div>
                <div className="mt-1 text-xs text-muted-foreground">{c.emptyHint}</div>
              </div>
            </div>
          ) : (
            <div>
              {visible.map(course => (
                <div className="px-0 py-2.5" key={course.slug}>
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-2">
                      <Codicon className="shrink-0 text-(--ui-text-tertiary)" name="mortar-board" size="0.95rem" />
                      <div className="min-w-0">
                        <div className="truncate text-sm font-medium">{course.title}</div>
                        <div className="mt-0.5 flex items-center gap-2 text-xs text-muted-foreground">
                          {course.current_module ? <span className="truncate">{course.current_module}</span> : null}
                          {course.mastery ? <span className="shrink-0">{c.mastery(course.mastery)}</span> : null}
                        </div>
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      <Button onClick={() => openSession(course)} size="sm" type="button" variant="ghost">
                        {c.continueLearning}
                      </Button>
                      <Button
                        disabled={!course.session_id}
                        onClick={() => course.session_id && navigate(sessionRoute(course.session_id))}
                        size="sm"
                        title={course.session_id ? undefined : c.noSession}
                        type="button"
                        variant="ghost"
                      >
                        {c.viewChat}
                      </Button>
                      <Button
                        aria-label={c.delete}
                        className="text-(--ui-text-tertiary) hover:text-destructive"
                        onClick={() => setDeleteTarget(course)}
                        size="icon-xs"
                        title={c.delete}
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
        confirmLabel={c.delete}
        description={c.deleteConfirmDesc}
        destructive
        onClose={() => setDeleteTarget(null)}
        onConfirm={handleDelete}
        open={deleteTarget !== null}
        title={deleteTarget ? c.deleteConfirmTitle(deleteTarget.title) : ''}
      />
    </PageSearchShell>
  )
}
