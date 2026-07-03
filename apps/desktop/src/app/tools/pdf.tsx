// Ok Agent: 工具 ·「文件小工具」—— PDF 合并 / 提取页 / 压缩 / 转 Word。纯本地处理（隐私）。
// 后端 office.pdf_tool。
import type * as React from 'react'
import { useCallback, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { type PdfOp, pdfTool, type PdfToolResult, readFileBase64 } from '@/lib/office-tools'
import { notify, notifyError } from '@/store/notifications'

import { Segmented } from './segmented'

const OPS: { id: PdfOp; label: string }[] = [
  { id: 'merge', label: '合并' },
  { id: 'extract', label: '提取页' },
  { id: 'compress', label: '压缩' },
  { id: 'to_word', label: '转 Word' }
]

interface PickedFile {
  name: string
  b64: string
}

function fmtSize(n: number): string {
  return n > 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`
}

function download(result: PdfToolResult) {
  const a = document.createElement('a')
  a.href = `data:${result.mime};base64,${result.data_b64}`
  a.download = result.filename
  a.click()
}

export function PdfToolView() {
  const [op, setOp] = useState<PdfOp>('merge')
  const [files, setFiles] = useState<PickedFile[]>([])
  const [fromPage, setFromPage] = useState('')
  const [toPage, setToPage] = useState('')
  const [result, setResult] = useState<PdfToolResult | null>(null)
  const [loading, setLoading] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)

  const multi = op === 'merge'

  const onPick = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(e.target.files ?? [])
    e.target.value = ''

    if (!picked.length) {
      return
    }

    try {
      const read = await Promise.all(picked.map(async f => ({ name: f.name, b64: await readFileBase64(f) })))
      setFiles(prev => (multi ? [...prev, ...read] : read.slice(0, 1)))
      setResult(null)
    } catch (err) {
      notifyError(err, '读取文件失败')
    }
  }

  const changeOp = (next: PdfOp) => {
    setOp(next)
    setResult(null)
    // 合并→单文件操作时只保留第一个
    setFiles(prev => (next === 'merge' ? prev : prev.slice(0, 1)))
  }

  const run = useCallback(async () => {
    if (!files.length) {
      notify({ kind: 'error', message: '请先上传 PDF' })

      return
    }

    if (op === 'merge' && files.length < 2) {
      notify({ kind: 'error', message: '合并至少需要 2 个 PDF' })

      return
    }

    setLoading(true)

    try {
      const params =
        op === 'extract'
          ? { from_page: fromPage ? Number(fromPage) : undefined, to_page: toPage ? Number(toPage) : undefined }
          : undefined
      const r = await pdfTool(op, files.map(f => ({ filename: f.name, dataB64: f.b64 })), params)
      setResult(r)
      download(r)
    } catch (e) {
      notifyError(e, '处理失败')
    } finally {
      setLoading(false)
    }
  }, [op, files, fromPage, toPage])

  return (
    <div className="min-h-0 flex-1 overflow-auto px-6 pb-6">
      <div className="mx-auto w-full max-w-3xl">
        <p className="mb-3 text-xs text-muted-foreground">
          PDF 合并 / 提取页 / 压缩 / 转 Word。文件只在本机处理，不上传云端。
        </p>

        <div className="mb-3">
          <Segmented disabled={loading} label="操作" onChange={changeOp} options={OPS} value={op} />
        </div>

        <div className="mb-3 flex items-center gap-2">
          <input accept=".pdf" className="hidden" multiple={multi} onChange={e => void onPick(e)} ref={fileRef} type="file" />
          <Button disabled={loading} onClick={() => fileRef.current?.click()} size="sm" type="button" variant="ghost">
            <Codicon className="mr-1" name="cloud-upload" size="0.8rem" />
            {multi ? '添加 PDF' : '选择 PDF'}
          </Button>
          {op === 'merge' && <span className="text-xs text-muted-foreground">按添加顺序合并</span>}
        </div>

        {files.length > 0 && (
          <div className="mb-3 space-y-1">
            {files.map((f, i) => (
              <div
                className="flex items-center gap-2 rounded-md border border-(--ui-stroke-tertiary) px-2 py-1.5 text-sm"
                key={`${f.name}-${i}`}
              >
                <Codicon className="text-muted-foreground" name="file-pdf" size="0.85rem" />
                <span className="min-w-0 flex-1 truncate text-foreground">{f.name}</span>
                <button
                  aria-label="移除"
                  className="text-muted-foreground hover:text-red-500"
                  onClick={() => setFiles(prev => prev.filter((_, idx) => idx !== i))}
                  type="button"
                >
                  <Codicon name="close" size="0.8rem" />
                </button>
              </div>
            ))}
          </div>
        )}

        {op === 'extract' && (
          <div className="mb-3 flex items-center gap-2 text-sm">
            <span className="text-xs text-muted-foreground">页码</span>
            <input
              className="w-20 rounded-md border border-(--ui-stroke-tertiary) bg-background px-2 py-1 text-sm outline-none focus:border-(--theme-primary)"
              onChange={e => setFromPage(e.target.value.replace(/[^0-9]/g, ''))}
              placeholder="起始"
              value={fromPage}
            />
            <span className="text-muted-foreground">—</span>
            <input
              className="w-20 rounded-md border border-(--ui-stroke-tertiary) bg-background px-2 py-1 text-sm outline-none focus:border-(--theme-primary)"
              onChange={e => setToPage(e.target.value.replace(/[^0-9]/g, ''))}
              placeholder="结束"
              value={toPage}
            />
            <span className="text-xs text-muted-foreground">（留空=到末页）</span>
          </div>
        )}

        <Button disabled={loading} onClick={() => void run()} size="sm" type="button" variant="secondary">
          {loading ? (
            <>
              <Codicon className="mr-1" name="loading" size="0.85rem" spinning />
              处理中…
            </>
          ) : (
            <>
              <Codicon className="mr-1" name="sparkle" size="0.85rem" />
              {op === 'to_word' ? '转换并下载' : '处理并下载'}
            </>
          )}
        </Button>

        {result && (
          <div className="mt-4 flex items-center gap-3 rounded-lg border border-(--ui-stroke-tertiary) bg-muted/30 px-3 py-2 text-sm">
            <Codicon className="text-(--theme-primary)" name="check" size="0.9rem" />
            <div className="min-w-0 flex-1">
              <div className="truncate text-foreground">{result.filename}</div>
              <div className="text-xs text-muted-foreground">
                {fmtSize(result.size)}
                {result.orig_size != null && result.new_size != null
                  ? ` · 原 ${fmtSize(result.orig_size)} → ${fmtSize(result.new_size)}（省 ${Math.max(0, Math.round((1 - result.new_size / result.orig_size) * 100))}%）`
                  : ''}
              </div>
            </div>
            <Button onClick={() => download(result)} size="xs" type="button" variant="ghost">
              <Codicon className="mr-1" name="cloud-download" size="0.75rem" />
              再次下载
            </Button>
          </div>
        )}
      </div>
    </div>
  )
}
