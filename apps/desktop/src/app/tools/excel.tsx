// Ok Agent: 工具 ·「Excel 助手」—— 上传表 + 一句话需求 → AI 产操作清单(IR) → 程序执行 → 预览/下载。
// 架构A：LLM 只产结构化步骤、不跑代码；程序按白名单确定性执行（可控、可展示）。后端 office.excel。
import type * as React from 'react'
import { useCallback, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { excelRun, type ExcelResult, type ExcelStep, readFileBase64 } from '@/lib/office-tools'
import { notify, notifyError } from '@/store/notifications'

// 把一步操作渲染成人话（透明展示 AI 做了什么）。
function stepLabel(s: ExcelStep): string {
  const arr = (k: string) => ((s[k] as string[]) ?? []).join('、')

  switch (s.op) {
    case 'dropna':
      return '删除空行/空列'
    case 'drop_duplicates':
      return '删除重复行'
    case 'filter':
      return `筛选：${((s.conditions as { column: string; compare: string; value: unknown }[]) ?? [])
        .map(c => `${c.column} ${c.compare} ${c.value}`)
        .join('，且 ')}`
    case 'derive':
      return `新增列「${s.column}」= ${s.left} ${s.operator} ${s.right}`
    case 'sort':
      return `按 ${arr('by')} ${s.ascending === false ? '降序' : '升序'}排序`
    case 'groupby':
      return `按 ${arr('by')} 汇总（${Object.entries((s.agg as Record<string, string>) ?? {})
        .map(([k, v]) => `${k}:${v}`)
        .join('，')}）`
    case 'pivot':
      return `透视：行=${arr('index')}，列=${arr('columns')}，值=${s.values}(${s.aggfunc})`
    default:
      return s.op
  }
}

function downloadXlsx(result: ExcelResult) {
  const a = document.createElement('a')
  a.href = `data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64,${result.xlsx_b64}`
  a.download = '处理结果.xlsx'
  a.click()
}

export function ExcelView() {
  const [file, setFile] = useState<File | null>(null)
  const [request, setRequest] = useState('')
  const [result, setResult] = useState<ExcelResult | null>(null)
  const [loading, setLoading] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)

  const onPick = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    e.target.value = ''

    if (f) {
      setFile(f)
      setResult(null)
    }
  }

  const run = useCallback(async () => {
    if (!file) {
      notify({ kind: 'error', message: '请先上传 Excel / CSV 文件' })

      return
    }

    if (!request.trim()) {
      notify({ kind: 'error', message: '请描述要对表格做什么' })

      return
    }

    setLoading(true)

    try {
      setResult(await excelRun({ filename: file.name, dataB64: await readFileBase64(file), request: request.trim() }))
    } catch (e) {
      notifyError(e, '处理失败')
    } finally {
      setLoading(false)
    }
  }, [file, request])

  return (
    <div className="min-h-0 flex-1 overflow-auto px-6 pb-6">
      <div className="mx-auto w-full max-w-5xl">
        <p className="mb-3 text-xs text-muted-foreground">
          上传 Excel/CSV，用一句话说要做什么（汇总 / 透视 / 筛选 / 公式 / 清洗），AI 自动处理并可下载。
        </p>

        <div className="mb-2 flex items-center gap-2">
          <input accept=".xlsx,.xls,.csv" className="hidden" onChange={onPick} ref={fileRef} type="file" />
          <Button disabled={loading} onClick={() => fileRef.current?.click()} size="sm" type="button" variant="ghost">
            <Codicon className="mr-1" name="cloud-upload" size="0.8rem" />
            上传表格
          </Button>
          {file && (
            <span className="flex items-center gap-1 rounded bg-muted px-1.5 py-0.5 text-[0.7rem] text-foreground">
              <Codicon name="table" size="0.7rem" />
              <span className="max-w-48 truncate">{file.name}</span>
              <button aria-label="移除" onClick={() => setFile(null)} type="button">
                <Codicon className="hover:text-red-500" name="close" size="0.7rem" />
              </button>
            </span>
          )}
        </div>

        <textarea
          className="h-20 w-full resize-none rounded-lg border border-(--ui-stroke-tertiary) bg-background p-3 text-sm leading-relaxed text-foreground outline-none focus:border-(--theme-primary)"
          disabled={loading}
          onChange={e => setRequest(e.target.value)}
          placeholder="例：按「部门」汇总「销售额」求和并降序；或：做一个「地区」×「月份」的销售额透视表；或：筛选销售额大于1000的行，并新增「利润率」=利润/销售额"
          value={request}
        />

        <div className="mt-2">
          <Button disabled={loading} onClick={() => void run()} size="sm" type="button" variant="secondary">
            {loading ? (
              <>
                <Codicon className="mr-1" name="loading" size="0.85rem" spinning />
                处理中…
              </>
            ) : (
              <>
                <Codicon className="mr-1" name="sparkle" size="0.85rem" />
                执行
              </>
            )}
          </Button>
        </div>

        {result && (
          <div className="mt-4 space-y-3">
            {/* AI 执行的操作（透明） */}
            <div className="rounded-lg border border-(--ui-stroke-tertiary) bg-muted/30 p-3">
              <div className="mb-1 text-xs font-medium text-muted-foreground">AI 执行的操作</div>
              {result.steps.length === 0 ? (
                <div className="text-xs text-muted-foreground">未识别出可执行操作，已原样返回。</div>
              ) : (
                <ol className="ml-4 list-decimal space-y-0.5 text-sm text-foreground">
                  {result.steps.map((s, i) => (
                    <li key={i}>{stepLabel(s)}</li>
                  ))}
                </ol>
              )}
              {result.warnings.length > 0 && (
                <div className="mt-2 text-xs text-amber-600">⚠ {result.warnings.join('；')}</div>
              )}
            </div>

            {/* 结果预览 + 下载 */}
            <div>
              <div className="mb-1 flex items-center justify-between">
                <span className="text-xs font-medium text-muted-foreground">
                  结果预览（共 {result.total_rows} 行，展示前 {Math.min(50, result.rows.length)} 行）
                </span>
                <Button onClick={() => downloadXlsx(result)} size="xs" type="button" variant="ghost">
                  <Codicon className="mr-1" name="cloud-download" size="0.75rem" />
                  下载 Excel
                </Button>
              </div>
              <div className="max-h-[50vh] overflow-auto rounded-lg border border-(--ui-stroke-tertiary)">
                <table className="w-full border-collapse text-xs">
                  <thead className="sticky top-0 bg-muted">
                    <tr>
                      {result.columns.map((c, i) => (
                        <th className="whitespace-nowrap border border-(--ui-stroke-tertiary) px-2 py-1 text-left font-medium text-foreground" key={i}>
                          {c}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {result.rows.map((row, ri) => (
                      <tr key={ri}>
                        {row.map((cell, ci) => (
                          <td className="whitespace-nowrap border border-(--ui-stroke-tertiary) px-2 py-1 text-foreground" key={ci}>
                            {cell === null || cell === undefined ? '' : String(cell)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
