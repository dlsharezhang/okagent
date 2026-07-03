// Ok Agent: 工具 ·「截图取字 (OCR) + 翻译」—— 上传/粘贴(Cmd+V)图片 → 提取文字 → 可选翻译。
// 后端 office.ocr（复用底座 kb/ocr.py：macOS 系统 Vision / RapidOCR）。
import type * as React from 'react'
import { useCallback, useEffect, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { ocrImage, type OcrResult, type OcrTranslate, readFileBase64 } from '@/lib/office-tools'
import { notify, notifyError } from '@/store/notifications'

import { Segmented } from './segmented'

const TRANSLATE: { id: OcrTranslate; label: string }[] = [
  { id: 'none', label: '不翻译' },
  { id: 'zh', label: '译中文' },
  { id: 'en', label: '译英文' }
]

export function OcrView() {
  const [b64, setB64] = useState('')
  const [name, setName] = useState('')
  const [preview, setPreview] = useState('') // data URL，直接展示，无需 revoke
  const [translate, setTranslate] = useState<OcrTranslate>('none')
  const [result, setResult] = useState<OcrResult | null>(null)
  const [loading, setLoading] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)

  const setImage = useCallback(async (f: Blob, fname: string) => {
    try {
      const data = await readFileBase64(f)
      setB64(data)
      setName(fname)
      setResult(null)
      setPreview(`data:${f.type || 'image/png'};base64,${data}`)
    } catch (e) {
      notifyError(e, '读取图片失败')
    }
  }, [])

  // 粘贴截图（Cmd/Ctrl+V）：工具最顺手的入口。
  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      const item = Array.from(e.clipboardData?.items ?? []).find(i => i.type.startsWith('image/'))
      const blob = item?.getAsFile()

      if (blob) {
        e.preventDefault()
        void setImage(blob, blob.name || 'pasted.png')
      }
    }

    window.addEventListener('paste', onPaste)

    return () => window.removeEventListener('paste', onPaste)
  }, [setImage])

  const onPick = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]

    if (f) {
      void setImage(f, f.name)
    }

    e.target.value = ''
  }

  const clearImg = () => {
    setB64('')
    setName('')
    setResult(null)
    setPreview('')
  }

  const run = useCallback(async () => {
    if (!b64) {
      notify({ kind: 'error', message: '请先上传或粘贴图片' })

      return
    }

    setLoading(true)

    try {
      setResult(await ocrImage({ filename: name, dataB64: b64, translate }))
    } catch (e) {
      notifyError(e, 'OCR 失败')
    } finally {
      setLoading(false)
    }
  }, [b64, name, translate])

  const copy = async (s: string) => {
    try {
      await navigator.clipboard.writeText(s)
      notify({ kind: 'success', message: '已复制' })
    } catch (e) {
      notifyError(e, '复制失败')
    }
  }

  return (
    <div className="min-h-0 flex-1 overflow-auto px-6 pb-6">
      <div className="mx-auto w-full max-w-5xl">
        <p className="mb-3 text-xs text-muted-foreground">
          上传图片或直接 <kbd className="rounded bg-muted px-1">⌘V</kbd> 粘贴截图，提取其中文字，可顺带翻译。
        </p>

        <div className="mb-3">
          <Segmented disabled={loading} label="翻译" onChange={setTranslate} options={TRANSLATE} value={translate} />
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {/* 左：图片（上传 / 粘贴 / 预览） */}
          <div className="flex min-h-0 flex-col">
            <div className="mb-1 flex items-center justify-between">
              <span className="text-xs font-medium text-muted-foreground">图片</span>
              {preview && (
                <Button onClick={clearImg} size="xs" type="button" variant="ghost">
                  <Codicon className="mr-1" name="close" size="0.75rem" />
                  清除
                </Button>
              )}
            </div>
            <input accept="image/*" className="hidden" onChange={onPick} ref={fileRef} type="file" />
            {preview ? (
              <div className="flex h-72 items-center justify-center overflow-auto rounded-lg border border-(--ui-stroke-tertiary) bg-muted/30 p-2">
                <img alt={name} className="max-h-full max-w-full object-contain" src={preview} />
              </div>
            ) : (
              <button
                className="flex h-72 flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-(--ui-stroke-tertiary) text-muted-foreground transition hover:border-(--theme-primary) hover:text-foreground"
                onClick={() => fileRef.current?.click()}
                type="button"
              >
                <Codicon name="device-camera" size="1.5rem" />
                <span className="text-sm">点击上传图片</span>
                <span className="text-xs">或 ⌘V 粘贴截图</span>
              </button>
            )}
          </div>

          {/* 右：识别文字 + 译文 */}
          <div className="flex min-h-0 flex-col gap-3">
            <div className="flex min-h-0 flex-1 flex-col">
              <div className="mb-1 flex items-center justify-between">
                <span className="text-xs font-medium text-muted-foreground">识别文字</span>
                {result?.text && (
                  <Button onClick={() => void copy(result.text)} size="xs" type="button" variant="ghost">
                    <Codicon className="mr-1" name="copy" size="0.75rem" />
                    复制
                  </Button>
                )}
              </div>
              <div className="h-32 w-full overflow-auto whitespace-pre-wrap rounded-lg border border-(--ui-stroke-tertiary) bg-muted/30 p-3 text-sm leading-relaxed text-foreground">
                {result?.text || <span className="text-muted-foreground">识别结果会显示在这里。</span>}
              </div>
            </div>

            {translate !== 'none' && (
              <div className="flex min-h-0 flex-1 flex-col">
                <div className="mb-1 flex items-center justify-between">
                  <span className="text-xs font-medium text-muted-foreground">译文</span>
                  {result?.translation && (
                    <Button onClick={() => void copy(result.translation ?? '')} size="xs" type="button" variant="ghost">
                      <Codicon className="mr-1" name="copy" size="0.75rem" />
                      复制
                    </Button>
                  )}
                </div>
                <div className="h-32 w-full overflow-auto whitespace-pre-wrap rounded-lg border border-(--ui-stroke-tertiary) bg-muted/30 p-3 text-sm leading-relaxed text-foreground">
                  {result?.translation || (
                    <span className="text-muted-foreground">{result?.translation_error || '译文会显示在这里。'}</span>
                  )}
                </div>
              </div>
            )}
          </div>
        </div>

        <div className="mt-3">
          <Button disabled={loading} onClick={() => void run()} size="sm" type="button" variant="secondary">
            {loading ? (
              <>
                <Codicon className="mr-1" name="loading" size="0.85rem" spinning />
                识别中…
              </>
            ) : (
              <>
                <Codicon className="mr-1" name="sparkle" size="0.85rem" />
                提取文字
              </>
            )}
          </Button>
        </div>
      </div>
    </div>
  )
}
