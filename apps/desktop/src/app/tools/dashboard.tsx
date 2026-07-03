// Ok Agent: 工具 ·「数据看板」—— 上传表 + 一句话需求 → AI 产看板 IR → pandas 算数 → 内嵌 ECharts 的交互式面板。
// 架构A：LLM 只产结构化看板规格、不跑 JS；程序按规格确定性算数 + 渲染（可控、自包含 HTML）。后端 office.dashboard。
import type * as React from 'react'
import { useCallback, useEffect, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { type DashboardResult, generateDashboard } from '@/lib/dashboard'
import { readFileBase64 } from '@/lib/office-tools'
import { notify, notifyError } from '@/store/notifications'

export function DashboardView() {
  const [file, setFile] = useState<File | null>(null)
  const [request, setRequest] = useState('')
  const [result, setResult] = useState<DashboardResult | null>(null)
  const [loading, setLoading] = useState(false)
  const [previewUrl, setPreviewUrl] = useState('')
  const fileRef = useRef<HTMLInputElement>(null)

  // 把返回的自包含 HTML 包成 blob URL 喂 iframe（避免超长 srcDoc）；卸载/换结果时回收。
  useEffect(() => {
    if (!result?.html) {
      setPreviewUrl('')

      return
    }

    const url = URL.createObjectURL(new Blob([result.html], { type: 'text/html' }))
    setPreviewUrl(url)

    return () => URL.revokeObjectURL(url)
  }, [result?.html])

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

    setLoading(true)

    try {
      setResult(
        await generateDashboard({
          filename: file.name,
          dataB64: await readFileBase64(file),
          request: request.trim() || '根据数据做一个合适的可视化看板'
        })
      )
    } catch (e) {
      notifyError(e, '生成看板失败')
    } finally {
      setLoading(false)
    }
  }, [file, request])

  return (
    <div className="min-h-0 flex-1 overflow-auto px-6 pb-6">
      <div className="mx-auto w-full max-w-5xl">
        <p className="mb-3 text-xs text-muted-foreground">
          上传 Excel/CSV，用一句话说想看什么（按地区看销售额、各品类占比、月度趋势…），AI 自动产交互式可视化看板。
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
          placeholder="例：按「地区」看「销售额」总额，并展示各地区占比和明细；或：看每月销售趋势 + 总销售额指标卡。留空则由 AI 自动选图。"
          value={request}
        />

        <div className="mt-2">
          <Button disabled={loading} onClick={() => void run()} size="sm" type="button" variant="secondary">
            {loading ? (
              <>
                <Codicon className="mr-1" name="loading" size="0.85rem" spinning />
                生成中…
              </>
            ) : (
              <>
                <Codicon className="mr-1" name="sparkle" size="0.85rem" />
                生成看板
              </>
            )}
          </Button>
        </div>

        {result && (
          <div className="mt-4 space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-sm font-medium text-foreground">
                {result.title}
                <span className="ml-2 text-xs font-normal text-muted-foreground">{result.panel_count} 个面板</span>
              </span>
              {result.path && (
                <Button
                  onClick={() => void window.hermesDesktop?.openPath?.(result.path)}
                  size="xs"
                  type="button"
                  variant="ghost"
                >
                  <Codicon className="mr-1" name="link-external" size="0.75rem" />
                  在浏览器打开
                </Button>
              )}
            </div>

            {result.warnings.length > 0 && (
              <div className="text-xs text-amber-600">⚠ {result.warnings.join('；')}</div>
            )}

            {previewUrl && (
              <iframe
                className="h-[64vh] w-full rounded-lg border border-(--ui-stroke-tertiary) bg-[#0b1120]"
                sandbox="allow-scripts"
                src={previewUrl}
                title={result.title}
              />
            )}
          </div>
        )}
      </div>
    </div>
  )
}
