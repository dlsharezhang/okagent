// Ok Agent: 工具 ·「配图 / 抠图」—— 文生图配图（复用 image_gen provider）+ 一键去背景（u2netp 本地）。
// 后端 office.image_gen / office.image_matte。
import type * as React from 'react'
import { useCallback, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { imageGen, imageMatte, readFileBase64 } from '@/lib/office-tools'
import { notify, notifyError } from '@/store/notifications'

import { Segmented } from './segmented'

type Mode = 'gen' | 'matte'

const MODES: { id: Mode; label: string }[] = [
  { id: 'gen', label: '配图（文生图）' },
  { id: 'matte', label: '抠图（去背景）' }
]
const ASPECTS: { id: string; label: string }[] = [
  { id: '1:1', label: '1:1' },
  { id: '3:4', label: '3:4 竖' },
  { id: '4:3', label: '4:3 横' },
  { id: '16:9', label: '16:9' },
  { id: '9:16', label: '9:16' }
]

// 透明背景棋盘格，便于看抠图效果。
const CHECKER: React.CSSProperties = {
  backgroundImage:
    'linear-gradient(45deg,#bbb 25%,transparent 25%),linear-gradient(-45deg,#bbb 25%,transparent 25%),linear-gradient(45deg,transparent 75%,#bbb 75%),linear-gradient(-45deg,transparent 75%,#bbb 75%)',
  backgroundSize: '16px 16px',
  backgroundPosition: '0 0,0 8px,8px -8px,-8px 0'
}

function download(dataUrl: string, name: string) {
  const a = document.createElement('a')
  a.href = dataUrl
  a.download = name
  a.click()
}

export function ImageToolView() {
  const [mode, setMode] = useState<Mode>('gen')
  const [loading, setLoading] = useState(false)

  // 配图
  const [prompt, setPrompt] = useState('')
  const [aspect, setAspect] = useState('1:1')
  const [gen, setGen] = useState('') // data URL

  // 抠图
  const [srcPreview, setSrcPreview] = useState('')
  const [srcB64, setSrcB64] = useState('')
  const [matte, setMatte] = useState('') // data URL
  const fileRef = useRef<HTMLInputElement>(null)

  const onPick = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    e.target.value = ''

    if (!f) {
      return
    }

    try {
      const b64 = await readFileBase64(f)
      setSrcB64(b64)
      setSrcPreview(`data:${f.type || 'image/png'};base64,${b64}`)
      setMatte('')
    } catch (err) {
      notifyError(err, '读取图片失败')
    }
  }

  const runGen = useCallback(async () => {
    if (!prompt.trim()) {
      notify({ kind: 'error', message: '请输入配图描述' })

      return
    }

    setLoading(true)

    try {
      const r = await imageGen(prompt.trim(), aspect)
      setGen(`data:${r.mime};base64,${r.image_b64}`)
    } catch (e) {
      notifyError(e, '配图失败')
    } finally {
      setLoading(false)
    }
  }, [prompt, aspect])

  const runMatte = useCallback(async () => {
    if (!srcB64) {
      notify({ kind: 'error', message: '请先上传图片' })

      return
    }

    setLoading(true)

    try {
      const r = await imageMatte(srcB64)
      setMatte(`data:${r.mime};base64,${r.image_b64}`)
    } catch (e) {
      notifyError(e, '抠图失败')
    } finally {
      setLoading(false)
    }
  }, [srcB64])

  return (
    <div className="min-h-0 flex-1 overflow-auto px-6 pb-6">
      <div className="mx-auto w-full max-w-5xl">
        <div className="mb-3">
          <Segmented disabled={loading} label="功能" onChange={setMode} options={MODES} value={mode} />
        </div>

        {mode === 'gen' ? (
          <>
            <textarea
              className="h-24 w-full resize-none rounded-lg border border-(--ui-stroke-tertiary) bg-background p-3 text-sm leading-relaxed text-foreground outline-none focus:border-(--theme-primary)"
              disabled={loading}
              onChange={e => setPrompt(e.target.value)}
              placeholder="描述想要的配图，例：扁平插画风格的团队协作场景，蓝色主色调，简洁背景"
              value={prompt}
            />
            <div className="mt-2 flex flex-wrap items-center gap-3">
              <Segmented disabled={loading} label="比例" onChange={setAspect} options={ASPECTS} value={aspect} />
              <Button disabled={loading} onClick={() => void runGen()} size="sm" type="button" variant="secondary">
                {loading ? (
                  <>
                    <Codicon className="mr-1" name="loading" size="0.85rem" spinning />
                    生成中…
                  </>
                ) : (
                  <>
                    <Codicon className="mr-1" name="sparkle" size="0.85rem" />
                    生成配图
                  </>
                )}
              </Button>
            </div>

            {gen && (
              <div className="mt-4">
                <div className="mb-1 flex items-center justify-between">
                  <span className="text-xs font-medium text-muted-foreground">配图结果</span>
                  <Button onClick={() => download(gen, 'okagent-配图.png')} size="xs" type="button" variant="ghost">
                    <Codicon className="mr-1" name="cloud-download" size="0.75rem" />
                    下载
                  </Button>
                </div>
                <div className="grid place-items-center rounded-lg border border-(--ui-stroke-tertiary) bg-muted/30 p-3">
                  <img alt="配图" className="max-h-[60vh] max-w-full rounded" src={gen} />
                </div>
              </div>
            )}
          </>
        ) : (
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {/* 左：原图上传 */}
            <div className="flex min-h-0 flex-col">
              <div className="mb-1 flex items-center justify-between">
                <span className="text-xs font-medium text-muted-foreground">原图</span>
                <input accept="image/*" className="hidden" onChange={e => void onPick(e)} ref={fileRef} type="file" />
                <Button disabled={loading} onClick={() => fileRef.current?.click()} size="xs" type="button" variant="ghost">
                  <Codicon className="mr-1" name="cloud-upload" size="0.75rem" />
                  上传图片
                </Button>
              </div>
              {srcPreview ? (
                <div className="grid h-72 place-items-center overflow-auto rounded-lg border border-(--ui-stroke-tertiary) bg-muted/30 p-2">
                  <img alt="原图" className="max-h-full max-w-full object-contain" src={srcPreview} />
                </div>
              ) : (
                <button
                  className="grid h-72 place-items-center rounded-lg border border-dashed border-(--ui-stroke-tertiary) text-sm text-muted-foreground transition hover:border-(--theme-primary) hover:text-foreground"
                  onClick={() => fileRef.current?.click()}
                  type="button"
                >
                  点击上传图片
                </button>
              )}
              <div className="mt-2">
                <Button disabled={loading || !srcB64} onClick={() => void runMatte()} size="sm" type="button" variant="secondary">
                  {loading ? (
                    <>
                      <Codicon className="mr-1" name="loading" size="0.85rem" spinning />
                      抠图中…
                    </>
                  ) : (
                    <>
                      <Codicon className="mr-1" name="sparkle" size="0.85rem" />
                      一键抠图
                    </>
                  )}
                </Button>
              </div>
            </div>

            {/* 右：抠图结果（棋盘格底显透明） */}
            <div className="flex min-h-0 flex-col">
              <div className="mb-1 flex items-center justify-between">
                <span className="text-xs font-medium text-muted-foreground">去背景结果</span>
                {matte && (
                  <Button onClick={() => download(matte, 'okagent-抠图.png')} size="xs" type="button" variant="ghost">
                    <Codicon className="mr-1" name="cloud-download" size="0.75rem" />
                    下载 PNG
                  </Button>
                )}
              </div>
              <div className="grid h-72 place-items-center overflow-auto rounded-lg border border-(--ui-stroke-tertiary)" style={CHECKER}>
                {matte ? (
                  <img alt="抠图结果" className="max-h-full max-w-full object-contain" src={matte} />
                ) : (
                  <span className="rounded bg-background/70 px-2 py-1 text-xs text-muted-foreground">透明 PNG 结果会显示在这里</span>
                )}
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
