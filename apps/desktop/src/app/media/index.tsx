// Ok Agent: 「创作」view — 对标 SuperGrok 的图/视频创作工作台。
// 统一区域命名：作品库(Task 列表) | 工作区 = 预览区 + 素材区 + 输入区 + 操作区。
// 一个任务 = 一条可迭代画布；每次生成/编辑追加一条 step。后端 media.* RPC。
import { useStore } from '@nanostores/react'
import type * as React from 'react'
import { useCallback, useEffect, useRef, useState } from 'react'

import { PageLoader } from '@/components/page-loader'
import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { Loader } from '@/components/ui/loader'
import {
  addTemplate,
  characterUpload,
  composeWork,
  createMediaTask,
  deleteMediaTask,
  deleteTemplate,
  editImage,
  exportTask,
  fetchAssetUrl,
  fetchTemplateThumb,
  fetchTemplateVideo,
  generateImage,
  generateVideo,
  getAssetPath,
  getMediaTask,
  hideMediaAsset,
  listMediaTasks,
  listTemplates,
  type MediaAssetRef,
  type MediaTask,
  type MediaTaskSummary,
  type MediaTemplate,
  publishTask,
  renameMediaTask,
  type ParsedScript,
  type ParsedStyling,
  scriptParse,
  setMediaAssetAdopted,
  setMediaAssetNote,
  setTaskCaption,
  setTaskSource,
  stylingParse,
  uploadMediaAsset
} from '@/lib/media-studio'
import { cn } from '@/lib/utils'
import { $mediaJobs, startMediaJob } from '@/store/media-jobs'
import { $scriptRun, pauseScriptRun, resumeScriptPipeline, runScriptPipeline } from '@/store/media-script'
import { resumeStylingPipeline, runStylingPipeline } from '@/store/media-styling'
import { notify, notifyError } from '@/store/notifications'

import { PAGE_INSET_X } from '../layout-constants'
import type { SetStatusbarItemGroup } from '../shell/statusbar-controls'

interface MediaViewProps extends React.ComponentProps<'section'> {
  setStatusbarItemGroup?: SetStatusbarItemGroup
}

const VIDEO_MAX_INPUTS = 7
const IMAGE_MAX_INPUTS = 3

function fileToB64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).split(',', 2)[1] ?? '')
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(file)
  })
}

// 取 asset 的 object URL；挂载拉取、卸载 revoke。
function useAssetUrl(taskId: string, assetId: null | string, thumb = false): null | string {
  const [url, setUrl] = useState<null | string>(null)

  useEffect(() => {
    if (!assetId) {
      setUrl(null)

      return
    }

    let alive = true
    let made = ''
    fetchAssetUrl(taskId, assetId, thumb)
      .then(u => {
        if (alive) {
          made = u
          setUrl(u)
        } else {
          URL.revokeObjectURL(u)
        }
      })
      .catch(() => undefined)

    return () => {
      alive = false

      if (made) {
        URL.revokeObjectURL(made)
      }
    }
  }, [taskId, assetId, thumb])

  return url
}

function AssetMedia({
  assetId,
  autoPlay,
  className,
  kind,
  loop,
  taskId,
  thumb,
  video
}: {
  assetId: null | string
  autoPlay?: boolean
  className?: string
  kind: 'image' | 'video'
  loop?: boolean
  taskId: string
  thumb?: boolean // 取缩略图（小 webp）；视频也渲染成首帧 <img>，不加载整段视频
  video?: boolean
}) {
  const url = useAssetUrl(taskId, assetId, thumb)

  if (!url) {
    return (
      <div className={cn('grid place-items-center', className)}>
        <Loader className="size-6 text-(--ui-text-tertiary)" type="spiral-search" />
      </div>
    )
  }

  if (kind === 'video' && !thumb) {
    // autoPlay 必须静音浏览器才允许（瀑布流封面用）
    return <video autoPlay={autoPlay} className={className} controls={video} loop={loop} muted={!video || autoPlay} playsInline src={url} />
  }

  return <img alt="" className={className} src={url} />
}

export function MediaView({ setStatusbarItemGroup, ...sectionProps }: MediaViewProps) {
  const [tasks, setTasks] = useState<MediaTaskSummary[]>([])
  const [task, setTask] = useState<MediaTask | null>(null)
  const [previewAssetId, setPreviewAssetId] = useState<null | string>(null)
  const [mode, setMode] = useState<'image' | 'video'>('image')
  const [prompt, setPrompt] = useState('')
  const [inputs, setInputs] = useState<{ id: string; type: 'image' | 'video' }[]>([])
  const [resolution, setResolution] = useState('480p')
  const [duration, setDuration] = useState(6)
  const [loading, setLoading] = useState(true)
  const jobs = useStore($mediaJobs)
  const scriptRun = useStore($scriptRun) // 脚本/造型流水线运行态：判断作品"正在跑"vs"已中断"
  const [confirmDelete, setConfirmDelete] = useState<null | string>(null)
  // 两态：viewing=展示态（看素材如何生成，只读）；否则编辑态（可改可生成）。
  const [viewing, setViewing] = useState(false)
  const [viewAsset, setViewAsset] = useState<MediaAssetRef | null>(null)
  const [renamingId, setRenamingId] = useState<null | string>(null)
  const [renameValue, setRenameValue] = useState('')
  const fileRef = useRef<HTMLInputElement>(null)
  const characterFileRef = useRef<HTMLInputElement>(null) // 上传角色（图片，进角色库）
  const scriptFileRef = useRef<HTMLInputElement>(null) // 脚本创作（.md 开拍清单）
  const stylingFileRef = useRef<HTMLInputElement>(null) // 造型创作（.md 服装/造型定妆照清单）
  // 「新建」三选项菜单：自由创作 / 脚本创作 / 上传角色
  const [newMenu, setNewMenu] = useState(false)
  // 素材右键菜单：打开文件位置 / 用默认应用打开 / 拷贝路径（覆盖对 blob 失效的默认菜单）
  const [menu, setMenu] = useState<{ asset: MediaAssetRef; x: number; y: number } | null>(null)
  // 素材备注编辑弹层（Electron 不支持 window.prompt，故自建输入层）
  const [noteEdit, setNoteEdit] = useState<{ assetId: string; value: string } | null>(null)
  // 发布文案查看/编辑弹层（默认脚本「## 发布文案」段，可多次改）
  const [captionEdit, setCaptionEdit] = useState<{ taskId: string; value: string } | null>(null)
  // 作品卡片右键菜单：重命名 / 删除
  const [taskMenu, setTaskMenu] = useState<{ task: MediaTaskSummary; x: number; y: number } | null>(null)
  // 「从模板创建」（需求5）：内置20+自定义模板；「试一试?」弹窗（选中模板+上传图）；「添加模板」弹窗
  const [templates, setTemplates] = useState<MediaTemplate[]>([])
  const [tryTpl, setTryTpl] = useState<{ tpl: MediaTemplate; file: File | null; url: null | string } | null>(null)
  const [addTpl, setAddTpl] = useState<{ name: string; prompt: string; mode: 'image' | 'video'; desc: string } | null>(null)

  const cap = mode === 'video' ? VIDEO_MAX_INPUTS : IMAGE_MAX_INPUTS
  // 后台生成：当前作品是否有进行中的生成任务（来自全局 $mediaJobs，跨页面）
  const generating = task ? jobs.some(j => j.taskId === task.id && j.status === 'running') : false

  useEffect(() => setStatusbarItemGroup?.('media', []), [setStatusbarItemGroup])

  const reloadTasks = useCallback(async () => {
    try {
      setTasks(await listMediaTasks())
    } catch (e) {
      notifyError(e, '加载作品库失败')
    }
  }, [])

  // 「继续创作」：拉完整 task 拿原始脚本，从已完成镜头/套数之后续跑（脚本走出图+视频+合成，造型走出图）。
  const resumeTask = useCallback(async (t: MediaTaskSummary) => {
    try {
      const full = await getMediaTask(t.id)
      if (!full.script) {
        notify({ kind: 'error', message: '该作品缺少原始脚本（旧版本生成），无法继续创作' })

        return
      }
      const steps = full.steps || []
      const videoDone = steps.filter(s => s.kind === 'video_gen' && s.status === 'done').length
      const imgDone = steps.filter(s => s.kind === 'image_edit' && s.status === 'done')
      if (t.source === 'styling') {
        void resumeStylingPipeline(t.id, full.script as ParsedStyling, imgDone.length) // 造型每套出图，按已出图套数续
      } else {
        // 起始镜若已有首帧图（image_edit 多于 video_gen=上次断在视频前），复用、不重生成。
        const resumeFrame = imgDone.length > videoDone ? (imgDone[imgDone.length - 1].output_asset ?? undefined) : undefined
        void resumeScriptPipeline(t.id, full.script as ParsedScript, videoDone, resumeFrame)
      }
    } catch (e) {
      notifyError(e, '继续创作失败')
    }
  }, [])

  // 打开发布文案弹层：拉完整 task 拿 caption（默认=脚本「## 发布文案」段）。
  const openCaption = useCallback(async (t: MediaTaskSummary) => {
    try {
      const full = await getMediaTask(t.id)
      setCaptionEdit({ taskId: t.id, value: full.caption || '' })
    } catch (e) {
      notifyError(e, '打开发布文案失败')
    }
  }, [])

  const commitCaption = useCallback(async () => {
    if (!captionEdit) {
      return
    }
    const { taskId, value } = captionEdit
    setCaptionEdit(null)
    try {
      await setTaskCaption(taskId, value)
      notify({ kind: 'success', message: '发布文案已保存' })
    } catch (e) {
      notifyError(e, '保存发布文案失败')
    }
  }, [captionEdit])

  useEffect(() => {
    void reloadTasks().finally(() => setLoading(false))
  }, [reloadTasks])

  // 右键菜单（素材 + 作品）：Esc / 滚动 / 改窗即关（点击空白由遮罩层处理）
  useEffect(() => {
    if (!menu && !taskMenu) {
      return
    }

    const close = () => {
      setMenu(null)
      setTaskMenu(null)
    }

    const onKey = (ev: KeyboardEvent) => ev.key === 'Escape' && close()
    window.addEventListener('keydown', onKey)
    window.addEventListener('resize', close)
    window.addEventListener('scroll', close, true)

    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('resize', close)
      window.removeEventListener('scroll', close, true)
    }
  }, [menu, taskMenu])

  const openTask = useCallback(async (id: string) => {
    try {
      const t = await getMediaTask(id)
      setTask(t)
      const last = t.assets?.at(-1) ?? null
      setPreviewAssetId(last?.id ?? null)
      // 默认选中素材区最后一个：生成结果 → 展示态(看配方)；上传素材 → 编辑态(作基底)；空作品 → 文生图编辑态。
      const step = last ? t.steps.find(s => s.output_asset === last.id) : undefined

      if (last && step) {
        setViewing(true)
        setViewAsset(last)
        setMode(step.kind === 'video_gen' ? 'video' : 'image')
        setPrompt(step.prompt || '')
        setInputs(step.input_assets.map(aid => ({ id: aid, type: t.assets?.find(x => x.id === aid)?.type ?? 'image' })))
      } else if (last) {
        setViewing(false)
        setViewAsset(null)
        setMode(last.type === 'video' ? 'video' : 'image')
        setInputs([{ id: last.id, type: last.type }])
        setPrompt('')
      } else {
        setViewing(false)
        setViewAsset(null)
        setInputs([])
        setPrompt('')
      }
    } catch (e) {
      notifyError(e, '打开作品失败')
    }
  }, [])

  const newTask = useCallback(async () => {
    try {
      const t = await createMediaTask()
      await reloadTasks()
      void openTask(t.id)
    } catch (e) {
      notifyError(e, '新建作品失败')
    }
  }, [openTask, reloadTasks])

  // 「从模板创建」：加载模板列表（内置20+自定义），增删后刷新
  const reloadTemplates = useCallback(async () => {
    try {
      setTemplates(await listTemplates())
    } catch {
      // 模板非关键路径，失败静默
    }
  }, [])

  useEffect(() => {
    void reloadTemplates()
  }, [reloadTemplates])

  // 「试一试?」：用模板预置提示词 + 用户上传图，直接发起一次创作
  // （图生图走 editImage / 图生视频走 generateVideo，复用 startMediaJob 后台非阻塞机制）
  const runTemplate = useCallback(
    async (tpl: MediaTemplate, file: File) => {
      try {
        const t = await createMediaTask(tpl.name, { source: 'template' })
        const asset = await uploadMediaAsset(t.id, file.name, await fileToB64(file))
        await reloadTasks()
        void openTask(t.id)
        startMediaJob({
          kind: tpl.mode === 'video' ? 'video' : 'image',
          run: () =>
            tpl.mode === 'video'
              ? generateVideo(t.id, tpl.prompt, [asset.id], '480p')
              : editImage(t.id, tpl.prompt, [asset.id]),
          taskId: t.id,
          taskTitle: tpl.name
        })
      } catch (e) {
        notifyError(e, '模板创作失败')
      }
    },
    [openTask, reloadTasks]
  )

  // 关闭「试一试」弹窗：revoke 预览 objectURL 防泄漏
  const closeTry = useCallback(() => {
    setTryTpl(s => {
      if (s?.url) {
        URL.revokeObjectURL(s.url)
      }

      return null
    })
  }, [])

  const commitAddTemplate = useCallback(async () => {
    const d = addTpl

    if (!d) {
      return
    }

    const name = d.name.trim()
    const tplPrompt = d.prompt.trim()

    if (!name || !tplPrompt) {
      notify({ kind: 'error', message: '请填写模板名称和提示词' })

      return
    }

    try {
      await addTemplate(name, tplPrompt, d.mode, d.desc.trim())
      await reloadTemplates()
      setAddTpl(null)
      notify({ kind: 'success', message: `已添加模板「${name}」` })
    } catch (e) {
      notifyError(e, '添加模板失败')
    }
  }, [addTpl, reloadTemplates])

  const removeTemplate = useCallback(
    async (tpl: MediaTemplate) => {
      try {
        await deleteTemplate(tpl.id)
        await reloadTemplates()
      } catch (e) {
        notifyError(e, '删除模板失败')
      }
    },
    [reloadTemplates]
  )

  // 上传角色：图片进角色库（保持文件名，脚本按文件名精确匹配）
  const onCharacterFiles = useCallback(async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? [])
    e.target.value = ''
    let n = 0

    for (const f of files) {
      try {
        await characterUpload(f.name, await fileToB64(f))
        n += 1
      } catch (err) {
        notifyError(err, '角色上传失败')
      }
    }

    if (n > 0) {
      notify({ kind: 'success', message: `已上传 ${n} 个角色到角色库` })
    }
  }, [])

  // 脚本创作：上传 .md 开拍清单 → 解析 → 全自动流水线（建作品后即返回，后台逐镜头跑）
  const onScriptFile = useCallback(
    async (e: React.ChangeEvent<HTMLInputElement>) => {
      const file = e.target.files?.[0]
      e.target.value = ''

      if (!file) {
        return
      }

      try {
        const md = await file.text()
        const parsed = await scriptParse(md)
        const taskId = await runScriptPipeline(parsed, md)
        await reloadTasks()
        void openTask(taskId)
      } catch (err) {
        notifyError(err, '脚本解析/创作失败')
      }
    },
    [openTask, reloadTasks]
  )

  // 造型创作：上传 .md 服装/造型定妆照清单 → 解析 → 全自动流水线（逐套换装出图，不出视频/不合成）
  const onStylingFile = useCallback(
    async (e: React.ChangeEvent<HTMLInputElement>) => {
      const file = e.target.files?.[0]
      e.target.value = ''

      if (!file) {
        return
      }

      try {
        const md = await file.text()
        const parsed = await stylingParse(md)
        const taskId = await runStylingPipeline(parsed, md)
        await reloadTasks()
        void openTask(taskId)
      } catch (err) {
        notifyError(err, '造型解析/创作失败')
      }
    },
    [openTask, reloadTasks]
  )

  const commitRename = useCallback(async () => {
    const id = renamingId

    if (!id) {
      return
    }

    setRenamingId(null)

    try {
      await renameMediaTask(id, renameValue.trim())
      await reloadTasks()
    } catch (e) {
      notifyError(e, '重命名失败')
    }
  }, [renameValue, renamingId, reloadTasks])

  const removeTask = useCallback(
    async (id: string) => {
      try {
        await deleteMediaTask(id)

        if (task?.id === id) {
          setTask(null)
          setPreviewAssetId(null)
        }

        await reloadTasks()
      } catch (e) {
        notifyError(e, '删除失败')
      }
    },
    [reloadTasks, task]
  )

  const onFiles = useCallback(
    async (e: React.ChangeEvent<HTMLInputElement>) => {
      const files = Array.from(e.target.files ?? [])
      e.target.value = ''

      if (!task || files.length === 0) {
        return
      }

      const uploaded: string[] = []

      for (const f of files) {
        try {
          const b64 = await fileToB64(f)
          const asset = await uploadMediaAsset(task.id, f.name, b64)
          uploaded.push(asset.id)
        } catch (err) {
          notifyError(err, '上传失败')
        }
      }

      if (uploaded.length === 0) {
        return
      }

      const fresh = await getMediaTask(task.id) // 让上传素材进入素材区
      setTask(fresh)
      setPreviewAssetId(uploaded[uploaded.length - 1])
      setInputs(prev => {
        const next = [...prev]

        for (const id of uploaded) {
          if (!next.some(x => x.id === id)) {
            next.push({ id, type: 'image' })
          }
        }

        return next.slice(0, cap)
      })
    },
    [cap, task]
  )

  // 点击「素材区」一个素材 = 回看它「如何生成」：把产出它的那一步的
  // 输入图（文生图为空）+ 提示词 + 模式还原到输入区，可改后重新生成。
  // 上传的原始素材没有生成步骤 → 直接作为输入基底。
  const onClickAsset = useCallback(
    (asset: MediaAssetRef) => {
      setPreviewAssetId(asset.id)
      const step = task?.steps.find(s => s.output_asset === asset.id)

      if (step) {
        // 展示态：看它如何生成（源图 + 提示词，只读）
        setViewing(true)
        setViewAsset(asset)
        const all = task?.assets ?? []
        setMode(step.kind === 'video_gen' ? 'video' : 'image')
        setPrompt(step.prompt || '')
        setInputs(step.input_assets.map(id => ({ id, type: all.find(a => a.id === id)?.type ?? 'image' })))
      } else {
        // 上传的原图无生成步骤 → 直接进编辑态、以它为基底
        setViewing(false)
        setViewAsset(null)
        setMode(asset.type === 'video' ? 'video' : 'image')
        setInputs([{ id: asset.id, type: asset.type }])
        setPrompt('')
      }
    },
    [task]
  )

  // 从展示态点「编辑图像/编辑视频」进入编辑态：以选中作品为基底、清空提示词。
  const enterEdit = useCallback(
    (targetMode: 'image' | 'video') => {
      setViewing(false)
      setMode(targetMode)
      setPrompt('')

      if (!viewAsset) {
        setInputs([])

        return
      }

      if (viewAsset.type === 'image') {
        setInputs([{ id: viewAsset.id, type: 'image' }])
      } else {
        // 视频作品没法当输入图 → 用它的源图作基底
        const step = task?.steps.find(s => s.output_asset === viewAsset.id)
        const all = task?.assets ?? []
        setInputs((step?.input_assets ?? []).map(id => ({ id, type: all.find(a => a.id === id)?.type ?? 'image' })))
      }
    },
    [task, viewAsset]
  )

  // 素材区「+」：开始一次全新生成——清空选中/输入/提示词，回到空白编辑态
  // （随后在操作区可直接文生图，或上传/选图做图生图、切视频模式做图生视频）
  const startNewCreation = useCallback(() => {
    setViewing(false)
    setViewAsset(null)
    setInputs([])
    setPrompt('')
  }, [])

  // 合成作品（交互式有序多选）：点「合成」进选择态 → 按点击顺序选视频段（再点同一个取消）
  // → ≥2 段「确认合成」→ 后台按所选顺序拼成一个完整作品（产物自动标「作品」）。
  const [composing, setComposing] = useState(false)
  const [composeOrder, setComposeOrder] = useState<string[]>([])

  // 切换作品时退出合成态，避免把上一个作品的选择带过去。
  useEffect(() => {
    setComposing(false)
    setComposeOrder([])
  }, [task?.id])

  const startComposing = useCallback(() => {
    setComposeOrder([])
    setComposing(true)
  }, [])

  const cancelComposing = useCallback(() => {
    setComposing(false)
    setComposeOrder([])
  }, [])

  // 点一段视频：未选则按点击顺序追加；已选则取消（用户决定哪几段、什么顺序、几段）。
  const toggleComposePick = useCallback((id: string) => {
    setComposeOrder(prev => (prev.includes(id) ? prev.filter(x => x !== id) : [...prev, id]))
  }, [])

  const confirmCompose = useCallback(() => {
    if (!task || generating || composeOrder.length < 2) {
      return
    }

    const title = tasks.find(t => t.id === task.id)?.title || '未命名作品'
    const ids = composeOrder

    setComposing(false)
    setComposeOrder([])
    startMediaJob({
      kind: 'video',
      taskId: task.id,
      taskTitle: `${title} · 合成作品`,
      run: () => composeWork(task.id, ids)
    })
  }, [composeOrder, generating, task, tasks])

  // 假删除：从素材区移除某素材（隐藏，不删文件）。
  const hideAsset = useCallback(
    async (assetId: string) => {
      if (!task) {
        return
      }

      try {
        await hideMediaAsset(task.id, assetId)
        const fresh = await getMediaTask(task.id)
        setTask(fresh)

        if (previewAssetId === assetId) {
          setPreviewAssetId(fresh.assets?.at(-1)?.id ?? null)
        }

        setInputs(prev => prev.filter(x => x.id !== assetId))
        void reloadTasks()
      } catch (e) {
        notifyError(e, '删除失败')
      }
    },
    [previewAssetId, reloadTasks, task]
  )

  const generate = useCallback(() => {
    if (!task || generating) {
      return
    }

    const text = prompt.trim()

    if (!text && inputs.length === 0) {
      return
    }

    const inputIds = inputs.map(i => i.id)
    const jobKind: 'image' | 'video' = mode === 'video' ? 'video' : 'image'
    const title = tasks.find(t => t.id === task.id)?.title || '未命名作品'

    // 提到全局后台跑：立即返回、不阻塞；可切走/去别的模块。完成/失败由 $mediaJobs + 桌面通知反馈。
    startMediaJob({
      kind: jobKind,
      taskId: task.id,
      taskTitle: title,
      run: () => {
        if (mode === 'video') {
          return generateVideo(task.id, text, inputIds, resolution, duration)
        }

        if (inputIds.length > 0) {
          return editImage(task.id, text, inputIds)
        }

        return generateImage(task.id, text)
      }
    })

    // 乐观清空输入态；预览区进入「生成中」（generating 派生自全局任务）
    setPrompt('')
    setViewing(false)
    setViewAsset(null)
    setInputs([])
  }, [duration, generating, inputs, mode, prompt, resolution, task, tasks])

  // 后台任务完成 → 刷新作品库；若完成的正是当前打开的作品，实时刷新预览/输入
  const handledJobsRef = useRef<Set<string>>(new Set())

  useEffect(() => {
    for (const job of jobs) {
      if (job.status === 'running' || handledJobsRef.current.has(job.id)) {
        continue
      }

      handledJobsRef.current.add(job.id)

      if (job.status === 'done' && job.step) {
        const step = job.step
        void reloadTasks()

        if (task?.id === job.taskId) {
          void getMediaTask(job.taskId)
            .then(fresh => {
              setTask(fresh)
              setPreviewAssetId(step.output_asset)

              // 图片结果自动选为下一步输入（迭代）；视频不自动选
              if (step.output_type === 'image' && step.output_asset) {
                setInputs([{ id: step.output_asset, type: 'image' }])
              }
            })
            .catch(() => undefined)
        }
      }
    }
  }, [jobs, reloadTasks, task])

  const openAssetMenu = useCallback((e: React.MouseEvent, asset: MediaAssetRef) => {
    e.preventDefault()
    e.stopPropagation()
    setMenu({ asset, x: Math.min(e.clientX, window.innerWidth - 188), y: e.clientY })
  }, [])

  const openTaskMenu = useCallback((e: React.MouseEvent, t: MediaTaskSummary) => {
    e.preventDefault()
    e.stopPropagation()
    setTaskMenu({ task: t, x: Math.min(e.clientX, window.innerWidth - 160), y: e.clientY })
  }, [])

  // 「打开文件位置」：在访达/资源管理器里定位高亮该素材文件
  const revealAsset = useCallback(
    async (asset: MediaAssetRef) => {
      setMenu(null)

      if (!task) {
        return
      }

      try {
        await window.hermesDesktop.revealPath?.(await getAssetPath(task.id, asset.id))
      } catch (e) {
        notifyError(e, '打开文件位置失败')
      }
    },
    [task]
  )

  // 「用默认应用打开」：交系统默认看图/播放器打开
  const openAssetExternal = useCallback(
    async (asset: MediaAssetRef) => {
      setMenu(null)

      if (!task) {
        return
      }

      try {
        await window.hermesDesktop.openPath?.(await getAssetPath(task.id, asset.id))
      } catch (e) {
        notifyError(e, '打开失败')
      }
    },
    [task]
  )

  // 「拷贝文件路径」：拷真实磁盘路径（替代失效的「拷贝图片地址」=blob 串）
  const copyAssetPath = useCallback(
    async (asset: MediaAssetRef) => {
      setMenu(null)

      if (!task) {
        return
      }

      try {
        await window.hermesDesktop.writeClipboard(await getAssetPath(task.id, asset.id))
      } catch (e) {
        notifyError(e, '拷贝路径失败')
      }
    },
    [task]
  )

  // 「添加/编辑备注」：打开备注编辑弹层（Electron 不支持 window.prompt，故自建）。
  const noteAsset = useCallback(
    (asset: MediaAssetRef) => {
      setMenu(null)

      if (!task) {
        return
      }

      const current = task.assets?.find(x => x.id === asset.id)?.note ?? asset.note ?? ''
      setNoteEdit({ assetId: asset.id, value: current })
    },
    [task]
  )

  // 保存备注：留空=删除。写后刷新 task（task.get 会把 note 挂回素材，驱动角标/hover）。
  const commitNote = useCallback(async () => {
    if (!task || !noteEdit) {
      return
    }

    const { assetId, value } = noteEdit
    setNoteEdit(null)

    try {
      await setMediaAssetNote(task.id, assetId, value.trim())
      setTask(await getMediaTask(task.id))
    } catch (e) {
      notifyError(e, '保存备注失败')
    }
  }, [noteEdit, task])

  // 「采用 / 取消采用」：toggle 标记该素材可用（绿✓），写后刷新 task（task.get 把 adopted 挂回素材）。
  const adoptAsset = useCallback(
    async (asset: MediaAssetRef) => {
      setMenu(null)

      if (!task) {
        return
      }

      try {
        await setMediaAssetAdopted(task.id, asset.id, !asset.adopted)
        setTask(await getMediaTask(task.id))
      } catch (e) {
        notifyError(e, '采用标记失败')
      }
    },
    [task]
  )

  if (loading) {
    return <PageLoader />
  }

  const assets = task?.assets ?? []
  const previewAsset = assets.find(a => a.id === previewAssetId) ?? assets.at(-1) ?? null
  // 可合成的视频段数（含已合成的「作品」，用户可显式再选用）；≥2 段才出「合成」按钮
  const composableVideoCount = assets.filter(a => a.type === 'video').length
  const videoBase = inputs[0]?.type === 'video' // 视频基底：直接编辑、不能再加
  const canAddInput = !videoBase && inputs.length < cap
  const canGenerate = !generating && Boolean(task) && (prompt.trim().length > 0 || inputs.length > 0)

  return (
    <section className="flex h-full min-h-0 w-full flex-col bg-background" {...sectionProps}>
      <header className={cn('flex h-(--titlebar-height) shrink-0 items-center gap-2', PAGE_INSET_X)}>
        <Codicon className="text-(--theme-primary)" name="sparkle" size="1rem" />
        <h1 className="text-sm font-semibold text-foreground">创作</h1>
        <span className="text-xs text-muted-foreground">图片 / 视频生成 · 每个作品是一条可迭代画布</span>
      </header>

      <div className="flex min-h-0 flex-1">
        {/* 作品库：两列瀑布流，封面=最后一个素材（视频自动播放），右键出重命名/删除 */}
        <aside className="flex w-64 shrink-0 flex-col border-r border-(--ui-stroke-tertiary)">
          <div className="relative flex items-center justify-between px-3 py-2">
            <span className="text-sm font-semibold text-foreground">作品库</span>
            <div className="flex items-center gap-1">
              <Button
                onClick={() => setTask(null)} // 一键回空画布 → 展示「从模板创建」区（少一次点击）
                size="xs"
                title="从模板创建"
                type="button"
                variant="secondary"
              >
                <Codicon className="mr-1" name="layout" size="0.8rem" />
                模板
              </Button>
              <Button onClick={() => setNewMenu(o => !o)} size="xs" type="button" variant="secondary">
                <Codicon className="mr-1" name="add" size="0.8rem" />
                新建
              </Button>
            </div>
            {newMenu && (
              <>
                <button
                  aria-label="关闭菜单"
                  className="fixed inset-0 z-40 cursor-default"
                  onClick={() => setNewMenu(false)}
                  type="button"
                />
                <div className="absolute right-2 top-9 z-50 w-32 overflow-hidden rounded-xl border border-(--ui-stroke-tertiary) bg-background py-1 text-xs shadow-lg">
                  <button
                    className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-muted/60"
                    onClick={() => {
                      setNewMenu(false)
                      void newTask()
                    }}
                    type="button"
                  >
                    <Codicon name="sparkle" size="0.85rem" />
                    自由创作
                  </button>
                  <button
                    className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-muted/60"
                    onClick={() => {
                      setNewMenu(false)
                      scriptFileRef.current?.click()
                    }}
                    type="button"
                  >
                    <Codicon name="checklist" size="0.85rem" />
                    脚本创作
                  </button>
                  <button
                    className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-muted/60"
                    onClick={() => {
                      setNewMenu(false)
                      stylingFileRef.current?.click()
                    }}
                    type="button"
                  >
                    <Codicon name="paintcan" size="0.85rem" />
                    造型创作
                  </button>
                  <button
                    className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-muted/60"
                    onClick={() => {
                      setNewMenu(false)
                      characterFileRef.current?.click()
                    }}
                    type="button"
                  >
                    <Codicon name="account" size="0.85rem" />
                    上传角色
                  </button>
                </div>
              </>
            )}
            <input
              accept="image/*"
              className="hidden"
              multiple
              onChange={e => void onCharacterFiles(e)}
              ref={characterFileRef}
              type="file"
            />
            <input
              accept=".md,text/markdown"
              className="hidden"
              onChange={e => void onScriptFile(e)}
              ref={scriptFileRef}
              type="file"
            />
            <input
              accept=".md,text/markdown"
              className="hidden"
              onChange={e => void onStylingFile(e)}
              ref={stylingFileRef}
              type="file"
            />
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
            {loading ? (
              <div className="flex gap-2">
                {[0, 1].map(col => (
                  <div className="flex w-1/2 flex-col gap-2" key={col}>
                    {Array.from({ length: 3 }).map((_, i) => (
                      <div className="aspect-[3/4] animate-pulse rounded-2xl bg-muted/50" key={i} />
                    ))}
                  </div>
                ))}
              </div>
            ) : tasks.length === 0 ? (
              <p className="px-2 py-6 text-center text-xs text-muted-foreground">还没有作品，点「新建」开始。</p>
            ) : (
              // 行优先瀑布流：两列 col0=偶数序、col1=奇数序 → 阅读序 1 2 / 3 4；卡片按真实宽高、不裁切等高
              <div className="flex items-start gap-2">
                {[0, 1].map(col => (
                  <div className="flex w-1/2 min-w-0 flex-col gap-2" key={col}>
                    {tasks
                      .filter((_, i) => i % 2 === col)
                      .map(t => (
                        <div
                          className={cn(
                            'group/card relative block w-full cursor-pointer overflow-hidden rounded-2xl border-2 transition',
                            t.id === task?.id
                              ? 'border-(--theme-primary)'
                              : 'border-transparent hover:border-(--ui-stroke-tertiary)'
                          )}
                          key={t.id}
                          onClick={() => renamingId !== t.id && void openTask(t.id)}
                          onContextMenu={e => openTaskMenu(e, t)}
                        >
                          {t.last_asset ? (
                            <AssetMedia
                              assetId={t.last_asset.id}
                              className="block w-full"
                              kind={t.last_asset.type}
                              taskId={t.id}
                              thumb
                            />
                          ) : (
                            <div className="grid aspect-square place-items-center bg-(--ui-editor-surface-background) text-(--ui-text-tertiary)">
                              <Codicon name="sparkle" size="1.5rem" />
                            </div>
                          )}
                          {t.last_asset?.type === 'video' && (
                            <Codicon
                              className="absolute right-1.5 top-1.5 text-white drop-shadow"
                              name="device-camera-video"
                              size="0.85rem"
                            />
                          )}
                          {(t.source === 'script' || t.source === 'styling') && (
                            <span
                              className="absolute left-1.5 top-1.5 z-10 flex items-center gap-0.5 rounded bg-(--theme-primary) px-1 py-0.5 text-[0.55rem] font-medium leading-none text-white"
                              title={t.source === 'styling' ? '造型创作（自动按清单跑）' : '脚本创作（自动按清单跑）'}
                            >
                              <Codicon name="play-circle" size="0.6rem" />
                              {t.source === 'styling' ? '造型' : '脚本'}
                            </span>
                          )}
                          {t.source === 'template' && (
                            <span
                              className="absolute left-1.5 top-1.5 z-10 flex items-center gap-0.5 rounded bg-violet-600 px-1 py-0.5 text-[0.55rem] font-medium leading-none text-white"
                              title="从模板创建"
                            >
                              <Codicon name="layout" size="0.6rem" />
                              模版
                            </span>
                          )}
                          {(t.source === 'script' || t.source === 'styling') && !t.script_complete && (scriptRun?.taskId !== t.id || scriptRun?.step === 'error') && (
                            <span
                              className="absolute left-1.5 top-7 z-10 flex items-center gap-0.5 rounded bg-amber-500 px-1 py-0.5 text-[0.55rem] font-medium leading-none text-white"
                              title="创作中断（如开发重启）——右键可「继续创作」"
                            >
                              <Codicon name="warning" size="0.6rem" />
                              中断
                            </span>
                          )}
                          {/* 运行中：暂停按钮（完成当前镜头后停下，可继续） */}
                          {(t.source === 'script' || t.source === 'styling') && scriptRun?.taskId === t.id && scriptRun.step !== 'done' && scriptRun.step !== 'error' && scriptRun.step !== 'paused' && (
                            <button
                              className="absolute left-1.5 top-7 z-10 flex items-center gap-0.5 rounded bg-black/60 px-1 py-0.5 text-[0.55rem] font-medium leading-none text-white transition hover:bg-black/80"
                              onClick={e => {
                                e.stopPropagation()
                                pauseScriptRun()
                              }}
                              title={scriptRun.paused ? '正在暂停（完成当前镜头后停下）…' : '暂停创作（完成当前镜头后停下，可继续）'}
                              type="button"
                            >
                              <Codicon name={scriptRun.paused ? 'loading' : 'debug-pause'} size="0.6rem" spinning={scriptRun.paused} />
                              {scriptRun.paused ? '暂停中' : '暂停'}
                            </button>
                          )}
                          {/* 已暂停：继续按钮 */}
                          {(t.source === 'script' || t.source === 'styling') && scriptRun?.taskId === t.id && scriptRun.step === 'paused' && (
                            <button
                              className="absolute left-1.5 top-7 z-10 flex items-center gap-0.5 rounded bg-(--theme-primary) px-1 py-0.5 text-[0.55rem] font-medium leading-none text-white"
                              onClick={e => {
                                e.stopPropagation()
                                void resumeTask(t)
                              }}
                              title="已暂停——点击继续创作"
                              type="button"
                            >
                              <Codicon name="play" size="0.6rem" />
                              继续
                            </button>
                          )}
                          {t.published && (
                            <span
                              className={`absolute left-1.5 rounded bg-emerald-600 px-1 py-0.5 text-[0.55rem] font-medium leading-none text-white ${t.source === 'script' || t.source === 'styling' || t.source === 'template' ? 'top-7' : 'top-1.5'}`}
                            >
                              已发布
                            </span>
                          )}
                          {renamingId === t.id ? (
                            <input
                              autoFocus
                              className="absolute inset-x-0 bottom-0 w-full border-t border-(--theme-primary) bg-black/70 px-1.5 py-1 text-xs text-white outline-none"
                              onBlur={() => void commitRename()}
                              onChange={e => setRenameValue(e.target.value)}
                              onClick={e => e.stopPropagation()}
                              onKeyDown={e => {
                                if (e.key === 'Enter') {
                                  void commitRename()
                                } else if (e.key === 'Escape') {
                                  setRenamingId(null)
                                }
                              }}
                              value={renameValue}
                            />
                          ) : (
                            <div className="absolute inset-x-0 bottom-0 flex items-center gap-1 bg-gradient-to-t from-black/70 to-transparent px-1.5 pb-1 pt-5 text-[0.65rem] text-white">
                              <span className="flex-1 truncate">{t.title || '未命名作品'}</span>
                              <span className="opacity-70">{t.step_count}</span>
                            </div>
                          )}
                        </div>
                      ))}
                  </div>
                ))}
              </div>
            )}
          </div>
        </aside>

        {/* 工作区：预览区 + 素材区 + 输入区 + 操作区 */}
        <div className="flex min-h-0 min-w-0 flex-1 flex-col">
          {!task ? (
            <EmptyCanvas
              onAddTemplate={() => setAddTpl({ desc: '', mode: 'image', name: '', prompt: '' })}
              onDeleteTemplate={removeTemplate}
              onPickTemplate={tpl => setTryTpl({ file: null, tpl, url: null })}
              templates={templates}
            />
          ) : (
            <>
              <div className="relative min-h-0 flex-1 overflow-hidden bg-(--ui-editor-surface-background)">
                {previewAsset ? (
                  // absolute inset-0 给一个确定尺寸的盒子；图 h-full w-full object-contain → 按高宽内缩、绝不裁切。
                  <div
                    className="absolute inset-0 p-4"
                    onContextMenu={e => {
                      if (previewAsset) {
                        openAssetMenu(e, previewAsset)
                      }
                    }}
                  >
                    <AssetMedia
                      assetId={previewAsset.id}
                      className="h-full w-full rounded-xl object-contain"
                      kind={previewAsset.type}
                      taskId={task.id}
                      video
                    />
                  </div>
                ) : (
                  <div className="grid h-full place-items-center">
                    <p className="text-xs text-muted-foreground">输入提示词，开始生成第一张图 / 视频。</p>
                  </div>
                )}
                {generating && (
                  <div className="absolute inset-0 grid place-items-center bg-black/45 backdrop-blur-sm">
                    <div className="flex flex-col items-center gap-2 text-white">
                      <Loader className="size-8" type="spiral-search" />
                      <span className="text-xs">生成中…可切到其它模块，完成会通知你</span>
                    </div>
                  </div>
                )}
              </div>

              {/* 素材区：执行过至少一次生成后才出现（当前作品全部素材 = 原图 + 生成图 + 生成/编辑视频）。点击一个 = 选为输入基底 */}
              {task.steps.length > 0 && assets.length > 0 && (
                <div className="flex shrink-0 items-center gap-2 overflow-x-auto border-t border-(--ui-stroke-tertiary) px-3 py-2">
                  {composing && (
                    <span className="shrink-0 whitespace-nowrap pr-1 text-[0.62rem] leading-tight text-muted-foreground">
                      按顺序点视频选择
                      <br />
                      再点同一个取消
                    </span>
                  )}
                  {assets.map(a => (
                    <div className="group/asset relative size-12 shrink-0" key={a.id}>
                      <button
                        className={cn(
                          'relative size-full overflow-hidden rounded-xl border-2',
                          composing
                            ? a.type === 'video'
                              ? composeOrder.includes(a.id)
                                ? 'border-(--theme-primary)'
                                : 'border-(--ui-stroke-tertiary) hover:border-(--theme-primary)/60'
                              : 'cursor-default border-(--ui-stroke-tertiary) opacity-35'
                            : a.id === previewAsset?.id
                              ? 'border-(--theme-primary)'
                              : 'border-(--ui-stroke-tertiary)'
                        )}
                        draggable={!composing && Boolean(a.path)}
                        onClick={() => (composing ? a.type === 'video' && toggleComposePick(a.id) : onClickAsset(a))}
                        onContextMenu={e => openAssetMenu(e, a)}
                        onDragStart={e => {
                          // 把真实素材文件原生拖出到外部 app（如 CapCut）。采用绿✓只是帮挑拖哪段。
                          if (composing || !a.path) {
                            return
                          }
                          e.preventDefault() // 取消默认 HTML5 拖（拖的是渲染数据），改走主进程 startDrag 拖真文件
                          window.hermesDesktop?.startDragFile?.(a.path)
                        }}
                        title={
                          composing
                            ? a.type === 'video'
                              ? '点击按顺序选入合成；再点取消'
                              : '合成只用视频段'
                            : a.note
                              ? `📝 备注：${a.note}`
                              : a.adopted
                                ? '✓ 已采用（标记为可用）'
                                : '点击：查看它如何生成（输入图 + 提示词），可改后重新生成'
                        }
                        type="button"
                      >
                        <AssetMedia assetId={a.id} className="size-full object-cover" kind={a.type} taskId={task.id} thumb />
                        {a.type === 'video' && (
                          <Codicon
                            className="absolute bottom-0.5 left-0.5 text-white drop-shadow"
                            name="device-camera-video"
                            size="0.7rem"
                          />
                        )}
                        {a.role === 'work' && !composing && (
                          <span className="absolute left-0.5 top-0.5 rounded bg-(--theme-primary) px-1 text-[0.5rem] font-medium leading-tight text-white">
                            作品
                          </span>
                        )}
                        {composing && composeOrder.includes(a.id) && (
                          <span className="absolute inset-0 grid place-items-center bg-(--theme-primary)/45 text-sm font-bold text-white">
                            {composeOrder.indexOf(a.id) + 1}
                          </span>
                        )}
                      </button>
                      {!composing && (
                        <button
                          aria-label="删除"
                          className="absolute right-0 top-0 bg-black/60 px-1 text-[0.6rem] leading-tight text-white opacity-0 transition group-hover/asset:opacity-100"
                          onClick={() => void hideAsset(a.id)}
                          title="从素材区移除（假删除，不删文件）"
                          type="button"
                        >
                          ✕
                        </button>
                      )}
                      {/* 有备注的素材：常驻琥珀色角标（一眼区分有问题的）；pointer-events-none 让 hover 落到按钮显示备注 title */}
                      {a.note && !composing && (
                        <span
                          aria-hidden
                          className="pointer-events-none absolute bottom-0 right-0 grid size-4 place-items-center rounded-tl-md bg-amber-500 text-white shadow"
                        >
                          <Codicon name="note" size="0.6rem" />
                        </span>
                      )}
                      {/* 「采用」的素材：常驻翠绿 ✓ 角标（标记可用，一眼可辨）；左上角，pointer-events-none 不挡点击 */}
                      {a.adopted && !composing && (
                        <span
                          aria-hidden
                          className="pointer-events-none absolute left-0 top-0 grid size-4 place-items-center rounded-br-md bg-emerald-500 text-white shadow"
                        >
                          <Codicon name="check" size="0.62rem" />
                        </span>
                      )}
                    </div>
                  ))}
                  {!composing && (
                    <button
                      aria-label="新建生成"
                      className="grid size-12 shrink-0 place-items-center rounded-xl border border-dashed border-(--ui-stroke-tertiary) text-muted-foreground transition hover:border-(--theme-primary) hover:text-(--theme-primary)"
                      onClick={startNewCreation}
                      title="新建一次生成（文生图 / 图生图 / 图生视频）"
                      type="button"
                    >
                      <Codicon name="add" size="1.1rem" />
                    </button>
                  )}
                  {!composing && composableVideoCount >= 2 && (
                    <button
                      aria-label="合成作品"
                      className="grid size-12 shrink-0 place-items-center rounded-xl border border-(--theme-primary) text-(--theme-primary) transition hover:bg-(--theme-primary)/10"
                      onClick={startComposing}
                      title="选择要合成的视频段（按点击顺序），≥2 段可生成"
                      type="button"
                    >
                      <Codicon name="combine" size="1.1rem" />
                    </button>
                  )}
                  {composing && (
                    <>
                      <button
                        aria-label="确认合成"
                        className="grid h-12 shrink-0 place-items-center rounded-xl border border-(--theme-primary) bg-(--theme-primary)/10 px-3 text-xs font-medium text-(--theme-primary) transition hover:bg-(--theme-primary)/20 disabled:cursor-not-allowed disabled:opacity-40"
                        disabled={composeOrder.length < 2}
                        onClick={confirmCompose}
                        title={composeOrder.length < 2 ? '至少选 2 段视频' : `按所选顺序合成 ${composeOrder.length} 段为作品`}
                        type="button"
                      >
                        确认合成{composeOrder.length > 0 ? ` (${composeOrder.length})` : ''}
                      </button>
                      <button
                        aria-label="取消合成"
                        className="grid h-12 shrink-0 place-items-center rounded-xl border border-(--ui-stroke-tertiary) px-3 text-xs text-muted-foreground transition hover:border-(--ui-stroke-secondary) hover:text-foreground"
                        onClick={cancelComposing}
                        title="退出合成选择"
                        type="button"
                      >
                        取消
                      </button>
                    </>
                  )}
                </div>
              )}

              {/* 输入区 + 操作区 */}
              <div className="shrink-0 border-t border-(--ui-stroke-tertiary) p-3">
                <input accept="image/*" className="hidden" multiple onChange={e => void onFiles(e)} ref={fileRef} type="file" />

                {/* 输入区·基底/输入素材（基底 + 追加）；固定最小高度，使两态高度一致 */}
                <div className="mb-2 flex min-h-14 flex-wrap items-center gap-2">
                    {inputs.map((input, idx) => (
                      <div
                        className="relative size-14 overflow-hidden rounded-xl border border-(--ui-stroke-tertiary)"
                        key={input.id}
                        onContextMenu={e => openAssetMenu(e, input)}
                      >
                        <AssetMedia assetId={input.id} className="size-full object-cover" kind={input.type} taskId={task.id} />
                        {input.type === 'video' && (
                          <Codicon
                            className="absolute bottom-0.5 left-0.5 text-white drop-shadow"
                            name="device-camera-video"
                            size="0.75rem"
                          />
                        )}
                        {/* 基底（正在编辑的那张/段）不可删除；展示态全部只读 */}
                        {!viewing && idx > 0 && (
                          <button
                            aria-label="移除"
                            className="absolute right-0 top-0 bg-black/50 px-1 text-[0.6rem] text-white"
                            onClick={() => setInputs(prev => prev.filter(x => x.id !== input.id))}
                            type="button"
                          >
                            ✕
                          </button>
                        )}
                      </div>
                    ))}
                    {!viewing && canAddInput && (
                      <button
                        aria-label="添加图片"
                        className="grid size-14 place-items-center rounded-xl border border-dashed border-(--ui-stroke-tertiary) text-muted-foreground transition hover:border-(--theme-primary) hover:text-(--theme-primary)"
                        onClick={() => fileRef.current?.click()}
                        title={`再加图片（最多 ${cap} 张）`}
                        type="button"
                      >
                        <Codicon name="add" size="1.2rem" />
                      </button>
                    )}
                  </div>

                {/* 输入区·提示词框；模式/参数/上传/发送在下方操作区 */}
                <textarea
                  className={cn(
                    'max-h-28 min-h-[2.5rem] w-full resize-none rounded-xl border border-(--ui-stroke-tertiary) bg-transparent px-2.5 py-1.5 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/40',
                    viewing && 'cursor-default text-muted-foreground'
                  )}
                  onChange={e => setPrompt(e.target.value)}
                  onKeyDown={e => {
                    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                      e.preventDefault()
                      void generate()
                    }
                  }}
                  placeholder={
                    mode === 'video'
                      ? '描述想要的视频（可加图：图生视频）…'
                      : inputs.length > 0
                        ? '描述如何编辑这些图…'
                        : '描述想要的图片…'
                  }
                  readOnly={viewing}
                  rows={2}
                  value={prompt}
                />

                {/* 操作区：展示态=编辑图像/编辑视频入口；编辑态=上传/模式/参数/生成 */}
                <div className="mt-2 flex min-h-8 flex-wrap items-center gap-3 text-xs">
                  {viewing ? (
                    <div className="flex overflow-hidden rounded-xl border border-(--ui-stroke-tertiary)">
                      <button
                        className="flex items-center gap-1 px-2.5 py-1 text-muted-foreground transition hover:bg-muted/50 hover:text-foreground"
                        onClick={() => enterEdit('image')}
                        type="button"
                      >
                        <Codicon name="file-media" size="0.8rem" />
                        编辑图像
                      </button>
                      <button
                        className="flex items-center gap-1 border-l border-(--ui-stroke-tertiary) px-2.5 py-1 text-muted-foreground transition hover:bg-muted/50 hover:text-foreground"
                        onClick={() => enterEdit('video')}
                        type="button"
                      >
                        <Codicon name="device-camera-video" size="0.8rem" />
                        编辑视频
                      </button>
                    </div>
                  ) : (
                    <>
                  {/* 上传入口统一走输入区的「+」（空时也显示）；此处不再放重复的上传圆按钮 */}
                  <div className="flex overflow-hidden rounded-xl border border-(--ui-stroke-tertiary)">
                    {(['image', 'video'] as const).map(m => (
                      <button
                        className={cn(
                          'flex items-center gap-1 px-2.5 py-1',
                          mode === m ? 'bg-(--theme-primary) text-white' : 'text-muted-foreground'
                        )}
                        key={m}
                        onClick={() => {
                          setMode(m)
                          setInputs(prev => prev.slice(0, m === 'video' ? VIDEO_MAX_INPUTS : IMAGE_MAX_INPUTS))
                        }}
                        type="button"
                      >
                        <Codicon name={m === 'image' ? 'file-media' : 'device-camera-video'} size="0.8rem" />
                        {m === 'image' ? '图像' : '视频'}
                      </button>
                    ))}
                  </div>

                  {mode === 'video' && (
                    <>
                      <select
                        className="rounded-xl border border-(--ui-stroke-tertiary) bg-transparent px-2 py-1"
                        onChange={e => setResolution(e.target.value)}
                        value={resolution}
                      >
                        <option value="480p">480p</option>
                        <option value="720p">720p</option>
                      </select>
                      <select
                        className="rounded-xl border border-(--ui-stroke-tertiary) bg-transparent px-2 py-1"
                        onChange={e => setDuration(Number(e.target.value))}
                        value={duration}
                      >
                        <option value={6}>6 秒</option>
                        <option value={10}>10 秒</option>
                      </select>
                    </>
                  )}
                  <span className="text-muted-foreground">
                    {videoBase
                      ? '视频基底 · 直接编辑'
                      : inputs.length > 0
                        ? `已选 ${inputs.length}/${cap} 张`
                        : mode === 'video'
                          ? '文生视频 · 或上传/选图做图生视频'
                          : '文生图 · 或上传/选图做编辑'}
                  </span>
                  <Button
                    aria-label="生成"
                    className="ml-auto size-8 shrink-0 rounded-full"
                    disabled={!canGenerate}
                    onClick={() => void generate()}
                    size="icon"
                    type="button"
                  >
                    {generating ? <Loader className="size-4" type="spiral-search" /> : <Codicon name="arrow-up" size="1rem" />}
                  </Button>
                    </>
                  )}
                </div>
              </div>
            </>
          )}
        </div>
      </div>

      <ConfirmDialog
        confirmLabel="删除"
        description="将删除该作品及其所有生成结果，不可恢复。"
        destructive
        onClose={() => setConfirmDelete(null)}
        onConfirm={() => {
          const id = confirmDelete
          setConfirmDelete(null)

          if (id) {
            void removeTask(id)
          }
        }}
        open={confirmDelete !== null}
        title="删除作品？"
      />

      {menu && (
        <>
          <button
            aria-label="关闭菜单"
            className="fixed inset-0 z-40 cursor-default"
            onClick={() => setMenu(null)}
            onContextMenu={e => {
              e.preventDefault()
              setMenu(null)
            }}
            type="button"
          />
          <div
            className="fixed z-50 min-w-44 overflow-hidden rounded-xl border border-(--ui-stroke-tertiary) bg-background py-1 text-sm shadow-lg"
            style={{ left: menu.x, top: menu.y }}
          >
            <button
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-muted/60"
              onClick={() => void revealAsset(menu.asset)}
              type="button"
            >
              <Codicon name="folder-opened" size="0.85rem" />
              打开文件位置
            </button>
            <button
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-muted/60"
              onClick={() => void openAssetExternal(menu.asset)}
              type="button"
            >
              <Codicon name="link-external" size="0.85rem" />
              用默认应用打开
            </button>
            <button
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-muted/60"
              onClick={() => void copyAssetPath(menu.asset)}
              type="button"
            >
              <Codicon name="copy" size="0.85rem" />
              拷贝文件路径
            </button>
            <button
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-muted/60"
              onClick={() => void noteAsset(menu.asset)}
              type="button"
            >
              <Codicon name="note" size="0.85rem" />
              {menu.asset.note ? '编辑备注' : '添加备注'}
            </button>
            <button
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-muted/60"
              onClick={() => void adoptAsset(menu.asset)}
              type="button"
            >
              <Codicon name="check" size="0.85rem" />
              {menu.asset.adopted ? '取消采用' : '采用（标记可用）'}
            </button>
          </div>
        </>
      )}

      {/* 素材备注编辑弹层（替代 Electron 不支持的 window.prompt） */}
      {captionEdit && (
        <>
          <button
            aria-label="关闭发布文案"
            className="fixed inset-0 z-[120] cursor-default bg-black/30"
            onClick={() => setCaptionEdit(null)}
            type="button"
          />
          <div className="fixed left-1/2 top-1/2 z-[130] flex h-[82vh] w-[34rem] max-w-[92vw] -translate-x-1/2 -translate-y-1/2 flex-col rounded-xl border border-(--ui-stroke-tertiary) bg-background p-4 shadow-lg">
            <div className="mb-1 flex items-center gap-2 text-sm font-medium text-foreground">
              <Codicon name="megaphone" size="0.9rem" />
              发布文案
            </div>
            <p className="mb-2 text-xs text-muted-foreground">默认取脚本「发布文案」整段（标题/正文/话题）。发布前查看、按需调整后保存，可多次改。</p>
            <textarea
              autoFocus
              className="min-h-0 flex-1 resize-none rounded-lg border border-(--ui-stroke-tertiary) bg-background p-2 font-mono text-xs leading-relaxed text-foreground outline-none focus:border-(--theme-primary)"
              onChange={e => setCaptionEdit(s => (s ? { ...s, value: e.target.value } : s))}
              onKeyDown={e => {
                if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                  e.preventDefault()
                  void commitCaption()
                } else if (e.key === 'Escape') {
                  setCaptionEdit(null)
                }
              }}
              placeholder="（这条作品没有脚本发布文案，可手动填写标题 / 正文 / 话题）"
              value={captionEdit.value}
            />
            <div className="mt-3 flex items-center justify-between">
              <span className="text-[0.65rem] text-muted-foreground">⌘/Ctrl+Enter 保存 · Esc 取消</span>
              <div className="flex gap-2">
                <button
                  className="rounded-lg border border-(--ui-stroke-tertiary) px-3 py-1.5 text-xs text-muted-foreground transition hover:text-foreground"
                  onClick={() => {
                    void window.hermesDesktop?.writeClipboard(captionEdit.value)
                    notify({ kind: 'success', message: '已复制发布文案' })
                  }}
                  type="button"
                >
                  复制
                </button>
                <button
                  className="rounded-lg border border-(--ui-stroke-tertiary) px-3 py-1.5 text-xs text-muted-foreground transition hover:text-foreground"
                  onClick={() => setCaptionEdit(null)}
                  type="button"
                >
                  取消
                </button>
                <button
                  className="rounded-lg border border-(--theme-primary) bg-(--theme-primary)/10 px-3 py-1.5 text-xs font-medium text-(--theme-primary) transition hover:bg-(--theme-primary)/20"
                  onClick={() => void commitCaption()}
                  type="button"
                >
                  保存
                </button>
              </div>
            </div>
          </div>
        </>
      )}
      {/* 「试一试?」弹窗：选中模板 → 上传一张图 → 直接生成（图生图/图生视频） */}
      {tryTpl && (
        <>
          <button aria-label="关闭" className="fixed inset-0 z-[120] cursor-default bg-black/30" onClick={closeTry} type="button" />
          <div className="fixed left-1/2 top-1/2 z-[130] w-[26rem] max-w-[92vw] -translate-x-1/2 -translate-y-1/2 rounded-xl border border-(--ui-stroke-tertiary) bg-background p-4 shadow-lg">
            <div className="mb-1 flex items-center gap-2 text-sm font-medium text-foreground">
              <Codicon name="sparkle" size="0.9rem" />
              {tryTpl.tpl.name}
              <span className="rounded-md bg-(--theme-primary)/10 px-1.5 py-0.5 text-[0.65rem] text-(--theme-primary)">
                {tryTpl.tpl.mode === 'video' ? '🎬 图生视频' : '🖼️ 图生图'}
              </span>
            </div>
            {tryTpl.tpl.desc ? <p className="mb-3 text-xs text-muted-foreground">{tryTpl.tpl.desc}</p> : <div className="mb-3" />}
            <label className="grid aspect-video cursor-pointer place-items-center overflow-hidden rounded-lg border border-dashed border-(--ui-stroke-tertiary) text-xs text-muted-foreground transition hover:border-(--theme-primary)">
              {tryTpl.url ? (
                <img alt="预览" className="h-full w-full object-contain" src={tryTpl.url} />
              ) : (
                <span className="flex flex-col items-center gap-1 p-4">
                  <Codicon name="cloud-upload" size="1.2rem" />
                  点击上传一张图片
                </span>
              )}
              <input
                accept="image/*"
                className="hidden"
                onChange={e => {
                  const f = e.target.files?.[0]
                  e.target.value = ''

                  if (!f) {
                    return
                  }

                  setTryTpl(s => {
                    if (s?.url) {
                      URL.revokeObjectURL(s.url)
                    }

                    return s ? { ...s, file: f, url: URL.createObjectURL(f) } : s
                  })
                }}
                type="file"
              />
            </label>
            <div className="mt-3 flex items-center justify-end gap-2">
              <button className="rounded-lg border border-(--ui-stroke-tertiary) px-3 py-1.5 text-xs text-muted-foreground transition hover:text-foreground" onClick={closeTry} type="button">
                取消
              </button>
              <button
                className="rounded-lg border border-(--theme-primary) bg-(--theme-primary)/10 px-3 py-1.5 text-xs font-medium text-(--theme-primary) transition hover:bg-(--theme-primary)/20 disabled:opacity-40"
                disabled={!tryTpl.file}
                onClick={() => {
                  if (tryTpl.file) {
                    void runTemplate(tryTpl.tpl, tryTpl.file)
                    closeTry()
                  }
                }}
                type="button"
              >
                生成
              </button>
            </div>
          </div>
        </>
      )}
      {/* 「添加模板」弹窗：名称 + 选生成图/视频 + 预置提示词 + 说明 → 持久化 */}
      {addTpl && (
        <>
          <button aria-label="关闭" className="fixed inset-0 z-[120] cursor-default bg-black/30" onClick={() => setAddTpl(null)} type="button" />
          <div className="fixed left-1/2 top-1/2 z-[130] w-[28rem] max-w-[92vw] -translate-x-1/2 -translate-y-1/2 rounded-xl border border-(--ui-stroke-tertiary) bg-background p-4 shadow-lg">
            <div className="mb-3 flex items-center gap-2 text-sm font-medium text-foreground">
              <Codicon name="add" size="0.9rem" />
              添加模板
            </div>
            <div className="space-y-2">
              <input
                autoFocus
                className="w-full rounded-lg border border-(--ui-stroke-tertiary) bg-background px-2 py-1.5 text-xs text-foreground outline-none focus:border-(--theme-primary)"
                onChange={e => setAddTpl(s => (s ? { ...s, name: e.target.value } : s))}
                placeholder="模板名称（如：赛博朋克风）"
                value={addTpl.name}
              />
              <div className="flex gap-1">
                {(['image', 'video'] as const).map(m => (
                  <button
                    className={cn(
                      'flex-1 rounded-lg border px-2 py-1.5 text-xs transition',
                      addTpl.mode === m
                        ? 'border-(--theme-primary) bg-(--theme-primary)/10 text-(--theme-primary)'
                        : 'border-(--ui-stroke-tertiary) text-muted-foreground hover:text-foreground'
                    )}
                    key={m}
                    onClick={() => setAddTpl(s => (s ? { ...s, mode: m } : s))}
                    type="button"
                  >
                    {m === 'video' ? '🎬 生成视频' : '🖼️ 生成图片'}
                  </button>
                ))}
              </div>
              <textarea
                className="h-28 w-full resize-none rounded-lg border border-(--ui-stroke-tertiary) bg-background p-2 text-xs leading-relaxed text-foreground outline-none focus:border-(--theme-primary)"
                onChange={e => setAddTpl(s => (s ? { ...s, prompt: e.target.value } : s))}
                placeholder="预置提示词（套用到上传图片上的效果描述，中英文均可）"
                value={addTpl.prompt}
              />
              <input
                className="w-full rounded-lg border border-(--ui-stroke-tertiary) bg-background px-2 py-1.5 text-xs text-foreground outline-none focus:border-(--theme-primary)"
                onChange={e => setAddTpl(s => (s ? { ...s, desc: e.target.value } : s))}
                placeholder="一句话说明（可选，显示在卡片上）"
                value={addTpl.desc}
              />
            </div>
            <div className="mt-3 flex items-center justify-end gap-2">
              <button className="rounded-lg border border-(--ui-stroke-tertiary) px-3 py-1.5 text-xs text-muted-foreground transition hover:text-foreground" onClick={() => setAddTpl(null)} type="button">
                取消
              </button>
              <button className="rounded-lg border border-(--theme-primary) bg-(--theme-primary)/10 px-3 py-1.5 text-xs font-medium text-(--theme-primary) transition hover:bg-(--theme-primary)/20" onClick={() => void commitAddTemplate()} type="button">
                保存
              </button>
            </div>
          </div>
        </>
      )}
      {noteEdit && (
        <>
          <button
            aria-label="关闭备注"
            className="fixed inset-0 z-[120] cursor-default bg-black/30"
            onClick={() => setNoteEdit(null)}
            type="button"
          />
          <div className="fixed left-1/2 top-1/2 z-[130] w-80 -translate-x-1/2 -translate-y-1/2 rounded-xl border border-(--ui-stroke-tertiary) bg-background p-4 shadow-lg">
            <div className="mb-1 flex items-center gap-2 text-sm font-medium text-foreground">
              <Codicon name="note" size="0.9rem" />
              素材备注
            </div>
            <p className="mb-2 text-xs text-muted-foreground">记录该素材的问题，便于一眼区分。留空＝删除备注。</p>
            <textarea
              autoFocus
              className="h-24 w-full resize-none rounded-lg border border-(--ui-stroke-tertiary) bg-background p-2 text-sm text-foreground outline-none focus:border-(--theme-primary)"
              onChange={e => setNoteEdit(s => (s ? { ...s, value: e.target.value } : s))}
              onKeyDown={e => {
                if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                  e.preventDefault()
                  void commitNote()
                } else if (e.key === 'Escape') {
                  setNoteEdit(null)
                }
              }}
              placeholder="例如：三人脸漂了，需重做 S5"
              value={noteEdit.value}
            />
            <div className="mt-3 flex items-center justify-between">
              <span className="text-[0.65rem] text-muted-foreground">⌘/Ctrl+Enter 保存 · Esc 取消</span>
              <div className="flex gap-2">
                <button
                  className="rounded-lg border border-(--ui-stroke-tertiary) px-3 py-1.5 text-xs text-muted-foreground transition hover:text-foreground"
                  onClick={() => setNoteEdit(null)}
                  type="button"
                >
                  取消
                </button>
                <button
                  className="rounded-lg border border-(--theme-primary) bg-(--theme-primary)/10 px-3 py-1.5 text-xs font-medium text-(--theme-primary) transition hover:bg-(--theme-primary)/20"
                  onClick={() => void commitNote()}
                  type="button"
                >
                  保存
                </button>
              </div>
            </div>
          </div>
        </>
      )}

      {taskMenu && (
        <>
          <button
            aria-label="关闭菜单"
            className="fixed inset-0 z-40 cursor-default"
            onClick={() => setTaskMenu(null)}
            onContextMenu={e => {
              e.preventDefault()
              setTaskMenu(null)
            }}
            type="button"
          />
          <div
            className="fixed z-50 min-w-36 overflow-hidden rounded-xl border border-(--ui-stroke-tertiary) bg-background py-1 text-sm shadow-lg"
            style={{ left: taskMenu.x, top: taskMenu.y }}
          >
            {(taskMenu.task.source === 'script' || taskMenu.task.source === 'styling') && !taskMenu.task.script_complete && (scriptRun?.taskId !== taskMenu.task.id || scriptRun?.step === 'error') && (
              <button
                className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-(--theme-primary) hover:bg-muted/60"
                onClick={() => {
                  const t = taskMenu.task
                  setTaskMenu(null)
                  void resumeTask(t)
                }}
                type="button"
              >
                <Codicon name="debug-continue" size="0.85rem" />
                继续创作
              </button>
            )}
            <button
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-muted/60"
              onClick={() => {
                setRenameValue(taskMenu.task.title || '')
                setRenamingId(taskMenu.task.id)
                setTaskMenu(null)
              }}
              type="button"
            >
              <Codicon name="edit" size="0.85rem" />
              重命名
            </button>
            <button
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-muted/60"
              onClick={() => {
                const t = taskMenu.task
                setTaskMenu(null)
                void (async () => {
                  try {
                    const dirs = await window.hermesDesktop?.selectPaths({ directories: true })
                    const dest = dirs?.[0]
                    if (!dest) return
                    const r = await exportTask(t.id, dest)
                    notify({ kind: 'success', message: `已导出 ${r.exported} 个文件到 ${r.dest}` })
                  } catch (e) {
                    notifyError(e, '导出失败')
                  }
                })()
              }}
              type="button"
            >
              <Codicon name="export" size="0.85rem" />
              导出作品
            </button>
            <div className="border-t border-(--ui-stroke-tertiary) px-3 pb-1 pt-1.5">
              <div className="mb-1 text-[0.7rem] text-(--ui-text-tertiary)">标记来源（给历史作品补标识）</div>
              <div className="flex gap-1">
                {(['script', 'styling', 'template', 'free'] as const).map(s => {
                  const active = (taskMenu.task.source || 'free') === s
                  return (
                    <button
                      className={cn(
                        'flex-1 rounded px-1.5 py-1 text-[0.7rem] leading-none',
                        active ? 'bg-(--theme-primary) text-white' : 'bg-muted/60 hover:bg-muted'
                      )}
                      key={s}
                      onClick={() => {
                        const t = taskMenu.task
                        setTaskMenu(null)
                        void setTaskSource(t.id, s).then(() => reloadTasks()).catch(e => notifyError(e, '标记失败'))
                      }}
                      type="button"
                    >
                      {s === 'script' ? '脚本' : s === 'styling' ? '造型' : s === 'template' ? '模版' : '自由'}
                    </button>
                  )
                })}
              </div>
            </div>
            <button
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-muted/60"
              onClick={() => {
                const t = taskMenu.task
                setTaskMenu(null)
                void openCaption(t)
              }}
              type="button"
            >
              <Codicon name="megaphone" size="0.85rem" />
              发布文案
            </button>
            <button
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-muted/60"
              onClick={() => {
                const t = taskMenu.task
                setTaskMenu(null)
                void publishTask(t.id, !t.published)
                  .then(() => reloadTasks())
                  .catch(e => notifyError(e, '操作失败'))
              }}
              type="button"
            >
              <Codicon name={taskMenu.task.published ? 'close' : 'check'} size="0.85rem" />
              {taskMenu.task.published ? '取消发布' : '标记已发布'}
            </button>
            <button
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-destructive hover:bg-muted/60"
              onClick={() => {
                const t = taskMenu.task
                setTaskMenu(null)
                if (t.published) {
                  notify({ kind: 'error', message: '作品已发布，无法删除（请先取消发布）' })

                  return
                }
                setConfirmDelete(t.id)
              }}
              type="button"
            >
              <Codicon name="trash" size="0.85rem" />
              删除
            </button>
          </div>
        </>
      )}
    </section>
  )
}

// 模板卡片样例图（背景）：懒取 thumb → objectURL，卸载时 revoke 防泄漏；无样例渲染 null（回退渐变）。
function TemplateThumb({ id }: { id: string }) {
  const [url, setUrl] = useState<null | string>(null)

  useEffect(() => {
    let live = true
    let made: null | string = null

    fetchTemplateThumb(id)
      .then(u => {
        if (live) {
          made = u
          setUrl(u)
        } else {
          URL.revokeObjectURL(u)
        }
      })
      .catch(() => undefined)

    return () => {
      live = false

      if (made) {
        URL.revokeObjectURL(made)
      }
    }
  }, [id])

  if (!url) {
    return null
  }

  return <img alt="" className="absolute inset-0 h-full w-full object-cover" src={url} />
}

// 视频模板样例（卡片背景）：懒取样例短视频 → 静音循环自动播放；卸载 revoke。无则渲 null（回退静图）。
function TemplateVideo({ id }: { id: string }) {
  const [url, setUrl] = useState<null | string>(null)

  useEffect(() => {
    let live = true
    let made: null | string = null

    fetchTemplateVideo(id)
      .then(u => {
        if (live) {
          made = u
          setUrl(u)
        } else {
          URL.revokeObjectURL(u)
        }
      })
      .catch(() => undefined)

    return () => {
      live = false

      if (made) {
        URL.revokeObjectURL(made)
      }
    }
  }, [id])

  if (!url) {
    return null
  }

  return <video autoPlay className="absolute inset-0 h-full w-full object-cover" loop muted playsInline src={url} />
}

function EmptyCanvas({
  onAddTemplate,
  onDeleteTemplate,
  onPickTemplate,
  templates
}: {
  onAddTemplate: () => void
  onDeleteTemplate: (tpl: MediaTemplate) => void
  onPickTemplate: (tpl: MediaTemplate) => void
  templates: MediaTemplate[]
}) {
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* 头部行与左侧「作品库」头部同高对齐（px-6 py-2）：标题风格一致、按钮风格一致 */}
      <div className="flex items-center justify-between px-6 py-2">
        <p className="text-sm font-semibold text-foreground">从模板创建</p>
        <Button onClick={onAddTemplate} size="xs" type="button" variant="secondary">
          <Codicon className="mr-1" name="add" size="0.8rem" />
          添加模板
        </Button>
      </div>
      <div className="min-h-0 flex-1 overflow-auto px-6 pb-6">
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 md:grid-cols-4">
          {templates.map(tpl => (
            <div
              className="group relative flex aspect-[3/4] cursor-pointer flex-col justify-end overflow-hidden rounded-xl border border-(--ui-stroke-tertiary) bg-gradient-to-br from-(--theme-primary)/15 to-(--ui-stroke-tertiary)/10 p-2 text-left transition hover:border-(--theme-primary)"
              key={tpl.id}
              onClick={() => onPickTemplate(tpl)}
            >
              {tpl.has_thumb ? <TemplateThumb id={tpl.id} /> : null}
              {tpl.has_video ? <TemplateVideo id={tpl.id} /> : null}
              {tpl.has_thumb || tpl.has_video ? <div className="absolute inset-x-0 bottom-0 h-1/2 bg-gradient-to-t from-black/75 to-transparent" /> : null}
              <span className="absolute right-1.5 top-1.5 z-10 rounded-md bg-black/40 px-1.5 py-0.5 text-[0.6rem] text-white backdrop-blur">
                {tpl.mode === 'video' ? '🎬 视频' : '🖼️ 图'}
              </span>
              {!tpl.builtin && (
                <button
                  aria-label="删除模板"
                  className="absolute left-1.5 top-1.5 z-10 hidden h-5 w-5 place-items-center rounded-md bg-black/40 text-white backdrop-blur transition hover:bg-red-500/70 group-hover:grid"
                  onClick={e => {
                    e.stopPropagation()
                    onDeleteTemplate(tpl)
                  }}
                  type="button"
                >
                  <Codicon name="trash" size="0.7rem" />
                </button>
              )}
              <span className={cn('relative z-10 text-xs font-medium drop-shadow', tpl.has_thumb ? 'text-white' : 'text-foreground')}>{tpl.name}</span>
              {tpl.desc ? <span className={cn('relative z-10 mt-0.5 line-clamp-1 text-[0.65rem]', tpl.has_thumb ? 'text-white/80' : 'text-muted-foreground')}>{tpl.desc}</span> : null}
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
