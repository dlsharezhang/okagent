// Ok Agent: 「造型创作」自动流水线编排。
// 全自动按服装/造型定妆照清单逐套跑：角色参考图(characterUse) → 换装定妆照(image.edit)。
// 与脚本创作不同：**只出图、不出视频、不合成**。每张落成标准 step 进同一 media task（与自由创作同构）。
// store 级 async：不依赖 MediaView 挂载，切到别的模块流水线照跑；完成/失败发桌面通知 + 飞书。
// 复用 media-script 的 $scriptRun 进度态（状态栏「生成中」指示零改），仅文案换成造型口径。
import {
  characterUse,
  createMediaTask,
  editImage,
  getAssetPath,
  mediaNotify,
  type ParsedStyling
} from '@/lib/media-studio'
import { $scriptRun, type ScriptRunState } from '@/store/media-script'

const NOTIFY_TARGET = 'feishu'

function patch(p: Partial<ScriptRunState>): void {
  const cur = $scriptRun.get()

  if (cur) {
    $scriptRun.set({ ...cur, ...p })
  }
}

function notify(title: string, body: string): void {
  void window.hermesDesktop?.notify({ title, body })
}

function pushNotify(text: string): void {
  void mediaNotify(text, NOTIFY_TARGET)
}

// 每套完成 → 推一条·带定妆照（取本地绝对路径，用 hermes send 的 MEDIA:<path> 带出图片）。
async function pushLookDone(taskId: string, assetId: string, title: string, name: string, n: number, total: number): Promise<void> {
  let media = ''

  try {
    const path = await getAssetPath(taskId, assetId)

    if (path) {
      media = ` MEDIA:${path}`
    }
  } catch {
    // 取路径失败就只发文字，不影响流水线
  }

  pushNotify(`👗《${title}》第 ${n}/${total} 套定妆照「${name}」完成。${media}`)
}

// 启动造型流水线：建好作品 task 后立即返回 taskId（作品库即刻可见），流水线在后台串行推进。
export async function runStylingPipeline(parsed: ParsedStyling, rawMd?: string): Promise<string> {
  const task = await createMediaTask(parsed.title, { source: 'styling', script: parsed, script_md: rawMd })

  $scriptRun.set({ currentShot: 0, step: 'ref', taskId: task.id, title: parsed.title, totalShots: parsed.looks.length })
  pushNotify(`👗 开始造型创作《${parsed.title}》，共 ${parsed.looks.length} 套定妆照，完成后飞书通知你。`)
  void runStyling(task.id, parsed) // 后台串行跑，不阻塞调用方

  return task.id
}

async function runStyling(taskId: string, parsed: ParsedStyling, startLook = 0): Promise<void> {
  const total = parsed.looks.length

  try {
    for (let i = startLook; i < parsed.looks.length; i += 1) {
      const look = parsed.looks[i]
      const n = i + 1

      if (!look.ref_name) {
        throw new Error(`第 ${n} 套「${look.name}」没匹配到角色库参考图（标题需含角色名，如 凌知夏/小程/小鹿/全家福）`)
      }

      patch({ currentShot: n, step: 'ref' })
      const ref = await characterUse(taskId, look.ref_name)

      patch({ step: 'frame' })
      const img = await editImage(taskId, look.prompt, [ref.id])

      if (!img.output_asset) {
        throw new Error(`第 ${n} 套定妆照「${look.name}」生成未返回结果`)
      }

      await pushLookDone(taskId, img.output_asset, parsed.title, look.name, n, total)
    }

    patch({ step: 'done' })
    notify('造型创作完成', parsed.title)
    pushNotify(`✅《${parsed.title}》造型创作完成，共 ${total} 套定妆照，回 Ok Agent 查看。满意的可上传角色库。`)
    window.setTimeout(() => $scriptRun.get()?.step === 'done' && $scriptRun.set(null), 8000)
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e)

    patch({ error: msg, step: 'error' })
    notify('造型创作失败', msg)
    pushNotify(`⚠️《${parsed.title}》造型创作中断：${msg}。已完成的定妆照已保留，可回 Ok Agent 续作。`)
  }
}

// 从断点续跑（作品库「继续创作」）：startLook=已完成套数，跳过它们、从下一套接着出图。
export async function resumeStylingPipeline(taskId: string, parsed: ParsedStyling, startLook: number): Promise<void> {
  $scriptRun.set({ currentShot: startLook, step: 'ref', taskId, title: parsed.title, totalShots: parsed.looks.length })
  pushNotify(`👗 继续造型创作《${parsed.title}》，从第 ${startLook + 1}/${parsed.looks.length} 套接着跑。`)
  await runStyling(taskId, parsed, startLook)
}
