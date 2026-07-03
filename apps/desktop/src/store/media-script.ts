// Ok Agent: 「脚本创作」自动流水线编排。
// 全自动按开拍清单逐镜头跑：角色参考图 → 首帧图(image.edit) → 镜头视频(video.generate)，
// 全部镜头跑完 → 合并(compose)。每步都落成标准 step 进同一个 media task（与自由创作同构）。
// store 级 async：不依赖 MediaView 挂载，切到别的模块流水线照跑；完成/失败发桌面通知。
import { atom } from 'nanostores'

import {
  characterUse,
  composeWork,
  createMediaTask,
  editImage,
  generateImage,
  generateVideo,
  getAssetPath,
  mediaNotify,
  type ParsedScript
} from '@/lib/media-studio'

// cover=封面、comment=评论区信息卡片（#2）；paused=用户暂停（完成当前镜头后停下，可继续）。
export type ScriptStep = 'ref' | 'frame' | 'video' | 'compose' | 'cover' | 'comment' | 'done' | 'error' | 'paused'

export interface ScriptRunState {
  taskId: string
  title: string
  totalShots: number
  currentShot: number // 1-based；0=刚建任务
  step: ScriptStep
  error?: string
  paused?: boolean // 用户请求暂停：流水线在下一镜开始前优雅停下（step→paused）
}

export const $scriptRun = atom<ScriptRunState | null>(null)

function patch(p: Partial<ScriptRunState>): void {
  const cur = $scriptRun.get()

  if (cur) {
    $scriptRun.set({ ...cur, ...p })
  }
}

function notify(title: string, body: string): void {
  void window.hermesDesktop?.notify({ title, body })
}

// 创作通知发到哪个 IM 通道。飞书限频宽松（远超个人微信 iLink），能完整承载「每镜一条 + 首帧图」；
// 个人微信限频极严（~3 条/5min）只能丢消息，故默认走飞书（用消息平台页扫码绑定）。
const NOTIFY_TARGET = 'feishu'

// 推送创作进度（best-effort，没接通道就静默）——长任务用户多半不在桌面前，IM 才是主通道。
function pushNotify(text: string): void {
  void mediaNotify(text, NOTIFY_TARGET)
}

// 每镜完成 → 推一条·带首帧图（粒度＝「每镜一条」）。取首帧素材本地绝对路径，
// 用 hermes send 的 `MEDIA:<path>` 附件语法带出图片。飞书限频宽松，每镜一条无压力。
async function pushShotDone(taskId: string, frameAssetId: string, title: string, n: number, total: number): Promise<void> {
  let media = ''

  try {
    const path = await getAssetPath(taskId, frameAssetId)

    if (path) {
      media = ` MEDIA:${path}`
    }
  } catch {
    // 取路径失败就只发文字，不影响流水线
  }

  pushNotify(`🎬《${title}》第 ${n}/${total} 镜完成（首帧图 + 视频）。${media}`)
}

// 启动脚本流水线：建好作品 task 后立即返回 taskId（作品库即刻可见），流水线在后台串行推进。
export async function runScriptPipeline(parsed: ParsedScript, rawMd?: string): Promise<string> {
  const task = await createMediaTask(parsed.title, { source: 'script', script: parsed, script_md: rawMd })
  $scriptRun.set({ currentShot: 0, step: 'ref', taskId: task.id, title: parsed.title, totalShots: parsed.shots.length })
  pushNotify(`🎬 开始创作《${parsed.title}》，共 ${parsed.shots.length} 个镜头，完成后微信通知你。`)
  void runPipeline(task.id, parsed) // 后台串行跑，不阻塞调用方

  return task.id
}

async function runPipeline(taskId: string, parsed: ParsedScript, startShot = 0, resumeFrameAsset?: string): Promise<void> {
  const total = parsed.shots.length

  try {
    for (let i = startShot; i < parsed.shots.length; i += 1) {
      // 用户暂停：在每一镜开始前检查（不打断正在跑的那一镜），优雅停在 paused 态，可「继续」。
      if ($scriptRun.get()?.paused) {
        patch({ step: 'paused' })
        pushNotify(`⏸《${parsed.title}》已暂停（已完成 ${i}/${total} 镜），随时回 Ok Agent 点「继续」。`)

        return
      }

      const shot = parsed.shots[i]
      const n = i + 1

      // 续跑：起始镜若首帧图已生成过（上次断在视频前），复用、不重复生成（#3 反馈）。
      let frameAsset: string
      if (i === startShot && resumeFrameAsset) {
        frameAsset = resumeFrameAsset
      } else {
        patch({ currentShot: n, step: 'ref' })
        const ref = await characterUse(taskId, shot.ref_image)
        patch({ step: 'frame' })
        const frame = await editImage(taskId, shot.first_frame_prompt, [ref.id])
        if (!frame.output_asset) {
          throw new Error(`第 ${n} 镜首帧图生成未返回结果`)
        }
        frameAsset = frame.output_asset
      }

      patch({ currentShot: n, step: 'video' })
      await generateVideo(taskId, shot.video_prompt, [frameAsset], '480p')

      // 每镜一条·带首帧图（整镜跑完后发一条，iLink 限频下控量；首帧图作为附件带出）。
      await pushShotDone(taskId, frameAsset, parsed.title, n, total)
    }

    // 单镜清单无需合成（compose 要求 ≥2 段视频，否则会报错把整条流水线判失败）。
    if (total >= 2) {
      patch({ step: 'compose' })
      await composeWork(taskId)
    }

    // 封面（#2）：参考角色定妆照 + 封面生成提示词出图。作品级附加图，失败不致命、不挡完成。
    if (parsed.cover && !$scriptRun.get()?.paused) {
      try {
        patch({ step: 'cover' })
        const cref = await characterUse(taskId, parsed.cover.ref_image)
        await editImage(taskId, parsed.cover.prompt, [cref.id])
      } catch {
        // 封面失败不影响主作品（镜头视频已成）
      }
    }

    // 评论区信息卡片（#2）：纯文生图（无参考图）。同样失败不致命。
    if (parsed.comment_card && !$scriptRun.get()?.paused) {
      try {
        patch({ step: 'comment' })
        await generateImage(taskId, parsed.comment_card.prompt)
      } catch {
        // 信息卡片失败不影响主作品
      }
    }

    patch({ step: 'done' })
    notify('脚本创作完成', parsed.title)
    pushNotify(
      total >= 2
        ? `✅《${parsed.title}》创作完成，${total} 个镜头已合成作品，回 Ok Agent 查看。`
        : `✅《${parsed.title}》创作完成（共 ${total} 镜），回 Ok Agent 查看。`
    )
    window.setTimeout(() => $scriptRun.get()?.step === 'done' && $scriptRun.set(null), 8000)
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e)
    patch({ error: msg, step: 'error' })
    notify('脚本创作失败', msg)
    pushNotify(`⚠️《${parsed.title}》创作中断：${msg}。已完成的镜头已保留，可回 Ok Agent 续作。`)
  }
}

// 从断点续跑（作品库「继续创作」）：startShot=已完成镜头数，跳过它们、从下一镜接着跑到合成。
export async function resumeScriptPipeline(taskId: string, parsed: ParsedScript, startShot: number, resumeFrameAsset?: string): Promise<void> {
  $scriptRun.set({ currentShot: startShot, step: resumeFrameAsset ? 'video' : 'ref', taskId, title: parsed.title, totalShots: parsed.shots.length })
  pushNotify(`🎬 继续创作《${parsed.title}》，从第 ${startShot + 1}/${parsed.shots.length} 镜接着跑。`)
  await runPipeline(taskId, parsed, startShot, resumeFrameAsset)
}

// 用户点「暂停」：标记 paused，流水线会在下一镜开始前停下（不打断正在跑的那一镜）。
// 只对正在跑的脚本/造型生效（done/error/paused 态忽略）。「继续」走作品卡的 resumeTask。
export function pauseScriptRun(): void {
  const cur = $scriptRun.get()

  if (cur && cur.step !== 'done' && cur.step !== 'error' && cur.step !== 'paused') {
    $scriptRun.set({ ...cur, paused: true })
  }
}

export function dismissScriptRun(): void {
  $scriptRun.set(null)
}
