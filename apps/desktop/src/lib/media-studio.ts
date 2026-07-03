// Ok Agent: 多媒体创作 RPC 客户端（media.* on the gateway WS）。
// 一个「作品」(Task) = 一条可迭代画布，落盘 <HERMES_HOME>/media/<task-id>/。
// UI 区域命名口径：作品库 | 预览区 | 素材区 | 输入区 | 操作区。素材 = Asset（图/视频）。
// （与既有 lib/media.ts 无关——那个是消息附件 helper。）
import { ensureActiveGatewayOpen } from '@/store/gateway'

export type MediaStepKind = 'image_edit' | 'image_gen' | 'video_gen'

export interface MediaStep {
  id: string
  kind: MediaStepKind
  prompt: string
  input_assets: string[]
  params: { aspect_ratio?: string; duration?: number; resolution?: string }
  output_asset: null | string
  output_type: 'image' | 'video'
  provider?: string
  model?: string
  status: string
  created_at: string
}

export interface MediaAssetRef {
  id: string
  type: 'image' | 'video'
  // 合成作品（ffmpeg 拼接所有视频段的产物）；素材区标「作品」。
  role?: 'work'
  // 用户备注（记录该素材的问题）；有则素材区标常驻角标 + hover 展示。
  note?: string
  // 「采用」标记（该素材可用）；有则素材区标常驻绿✓角标，便于一眼辨别可用段。
  adopted?: boolean
  // 真实磁盘绝对路径（task.get 返回）；供前端原生拖拽该文件到外部 app（如 CapCut）。
  path?: string
}

export interface MediaTask {
  id: string
  title: string
  cover: null | string
  source?: string // 'script'|'styling'|'free'
  script?: ParsedScript | ParsedStyling // 原始脚本（shots/looks），供「继续创作」从断点续跑
  caption?: string // 发布文案（默认脚本「## 发布文案」段，可编辑保存）
  created_at: string
  updated_at: string
  steps: MediaStep[]
  // 全部素材（上传 + 生成），按时间序；media.task.get 返回。
  assets?: MediaAssetRef[]
}

export interface MediaTaskSummary {
  id: string
  title: string
  cover: null | string
  step_count: number
  published?: boolean // 已发布：删除受保护
  source?: string // 'script'|'styling'|'free'：脚本/造型创作（自动跑）vs 自由创作
  script_total?: number // 脚本镜头/造型套数
  script_done?: number // 已完成镜头/套数（从 steps 推断）
  script_complete?: boolean // 整体完成（脚本=已合成；造型=全部出图）
  created_at: string
  updated_at: string
  // 瀑布流封面：最后一个可见素材（图/视频），空作品为 null。
  last_asset?: MediaAssetRef | null
}

export interface MediaAsset {
  id: string
  type: string
  ext: string
}

async function req<T>(method: string, params: Record<string, unknown> = {}, timeoutMs = 30_000): Promise<T> {
  const gateway = await ensureActiveGatewayOpen()

  if (!gateway) {
    throw new Error('Gateway 未连接')
  }

  return gateway.request<T>(method, params, timeoutMs)
}

export function listMediaTasks(): Promise<MediaTaskSummary[]> {
  return req<{ tasks: MediaTaskSummary[] }>('media.task.list').then(r => r.tasks)
}

export function createMediaTask(
  title?: string,
  opts?: { source?: string; script?: unknown; script_md?: string },
): Promise<MediaTask> {
  return req<{ task: MediaTask }>('media.task.create', {
    title,
    source: opts?.source,
    script: opts?.script,
    script_md: opts?.script_md,
  }).then(r => r.task)
}

export function getMediaTask(taskId: string): Promise<MediaTask> {
  return req<{ task: MediaTask }>('media.task.get', { task_id: taskId }).then(r => r.task)
}

export function deleteMediaTask(taskId: string): Promise<{ deleted: string }> {
  return req('media.task.delete', { task_id: taskId })
}

// 标记/取消「已发布」。已发布作品删除会被后端拦截，取消后方可删。
export function publishTask(taskId: string, published: boolean): Promise<{ published: boolean }> {
  return req('media.task.publish', { task_id: taskId, published })
}

// 导出作品素材到目标文件夹（可读命名「作品标题-镜头名-类型.ext」，内部文件名不动）。
export function exportTask(taskId: string, destDir: string): Promise<{ exported: number; dest: string }> {
  return req('media.task.export', { task_id: taskId, dest_dir: destDir })
}

// 手动标记作品来源（给 #96 之前的历史作品补脚本/造型/自由标识）。
export function setTaskSource(taskId: string, source: string): Promise<{ source: string }> {
  return req('media.task.set_source', { task_id: taskId, source })
}

// 保存作品发布文案（默认取脚本「## 发布文案」段，可多次编辑）。
export function setTaskCaption(taskId: string, caption: string): Promise<{ caption: string }> {
  return req('media.task.set_caption', { task_id: taskId, caption })
}

export function renameMediaTask(taskId: string, title: string): Promise<unknown> {
  return req('media.task.rename', { task_id: taskId, title })
}

// 假删除：隐藏某素材（不删文件），task.get 不再返回它。
export function hideMediaAsset(taskId: string, assetId: string): Promise<unknown> {
  return req('media.asset.hide', { task_id: taskId, asset_id: assetId })
}

// 给某素材加/改备注（记录问题）；note 留空=删除备注。task.get 会把 note 挂回对应 asset。
export function setMediaAssetNote(taskId: string, assetId: string, note: string): Promise<unknown> {
  return req('media.asset.note', { task_id: taskId, asset_id: assetId, note })
}

// 标记/取消「采用」（该素材可用）。task.get 会把 adopted 挂回对应 asset，驱动绿✓角标。
export function setMediaAssetAdopted(taskId: string, assetId: string, adopted: boolean): Promise<unknown> {
  return req('media.asset.adopt', { task_id: taskId, asset_id: assetId, adopted })
}

export function uploadMediaAsset(taskId: string, filename: string, dataB64: string): Promise<MediaAsset> {
  return req<{ asset: MediaAsset }>('media.upload', { task_id: taskId, filename, data_b64: dataB64 }).then(r => r.asset)
}

// 文生图（无输入图）。生成较慢，给足超时。
export function generateImage(taskId: string, prompt: string, aspectRatio = '1:1'): Promise<MediaStep> {
  return req<{ step: MediaStep }>(
    'media.image.generate',
    { task_id: taskId, prompt, aspect_ratio: aspectRatio },
    180_000
  ).then(r => r.step)
}

// 图片编辑（≤3 输入图 + 提示词）。
export function editImage(taskId: string, prompt: string, inputAssets: string[]): Promise<MediaStep> {
  return req<{ step: MediaStep }>(
    'media.image.edit',
    { task_id: taskId, prompt, input_assets: inputAssets },
    180_000
  ).then(r => r.step)
}

// 图生视频（≤7 输入图 + 提示词 + 分辨率 + 时长）。xAI grok 异步出片，给足 5min。
export function generateVideo(
  taskId: string,
  prompt: string,
  inputAssets: string[],
  resolution: string,
  duration?: number
): Promise<MediaStep> {
  return req<{ step: MediaStep }>(
    'media.video.generate',
    { task_id: taskId, prompt, input_assets: inputAssets, resolution, duration },
    300_000
  ).then(r => r.step)
}

// 合成作品：把视频段拼成一个完整视频（后端 ffmpeg 重编码，较慢）。
// 传 assetIds = 按该顺序、只用这几段（用户指定）；不传 = 所有视频按时间顺序（旧行为）。
export function composeWork(taskId: string, assetIds?: string[]): Promise<MediaStep> {
  return req<{ step: MediaStep }>('media.compose', { task_id: taskId, asset_ids: assetIds }, 600_000).then(r => r.step)
}

// 取 asset 内容并转成 object URL（供 <img>/<video> 用）。调用方负责 revoke。
// thumb=true 取缩略图（小 webp，图/视频统一首帧）——素材区/作品库瓦片用，避免拉全量原文件。
export async function fetchAssetUrl(taskId: string, assetId: string, thumb = false): Promise<string> {
  const { data_b64, mime } = await req<{ data_b64: string; mime: string }>('media.asset', {
    task_id: taskId,
    asset_id: assetId,
    thumb
  })

  const bin = atob(data_b64)
  const arr = new Uint8Array(bin.length)

  for (let i = 0; i < bin.length; i += 1) {
    arr[i] = bin.charCodeAt(i)
  }

  return URL.createObjectURL(new Blob([arr], { type: mime }))
}

// 取 asset 的本地绝对路径（供右键菜单「打开文件位置」/用默认应用打开/拷贝路径）。
export function getAssetPath(taskId: string, assetId: string): Promise<string> {
  return req<{ path: string }>('media.asset.path', { task_id: taskId, asset_id: assetId }).then(r => r.path)
}

// 把一条创作进度推到消息平台（默认飞书 home channel；个人微信 iLink 限频极严，飞书才是主通道）。
// best-effort：后端通道没接/发送失败都只回 {sent:false}，不抛异常——调用方 fire-and-forget 即可。
export function mediaNotify(text: string, target = 'feishu'): Promise<{ sent: boolean; reason?: string }> {
  return req<{ sent: boolean; reason?: string }>('media.notify', { text, target }, 60_000)
}

// ── 角色库 + 脚本创作（开拍清单自动流水线）──────────────────────────────
export interface MediaCharacter {
  name: string
  ext: string
}

export interface ScriptShot {
  name?: string // 镜头名（【】内），用于导出归档可读命名
  ref_image: string
  first_frame_prompt: string
  video_prompt: string
}

export interface ParsedScript {
  title: string
  shots: ScriptShot[]
  caption?: string // 发布文案段（脚本「## 发布文案」整段：标题+正文+话题）
  cover?: { ref_image: string; prompt: string } // 封面（#2）：参考角色定妆照 + 封面生成提示词 → 图生图
  comment_card?: { prompt: string } // 评论区信息卡片（#2）：纯文生图（无参考图）
}

export function characterList(): Promise<MediaCharacter[]> {
  return req<{ characters: MediaCharacter[] }>('media.character.list').then(r => r.characters)
}

// 上传角色定妆照到角色库（保持原文件名，脚本按文件名精确匹配）。
export function characterUpload(filename: string, dataB64: string): Promise<MediaCharacter> {
  return req<{ character: MediaCharacter }>('media.character.upload', { filename, data_b64: dataB64 }).then(r => r.character)
}

// 把角色库里的 name 复制进 task assets，返回参考图 asset。
export function characterUse(taskId: string, name: string): Promise<MediaAsset> {
  return req<{ asset: MediaAsset }>('media.character.use', { task_id: taskId, name }).then(r => r.asset)
}

// 解析开拍清单 md → { title, shots }。
export function scriptParse(mdText: string): Promise<ParsedScript> {
  return req<ParsedScript>('media.script.parse', { md_text: mdText })
}

export interface StylingLook {
  name: string
  ref_name: string // 角色库文件名，按标题里的角色名自动匹配
  prompt: string
}

export interface ParsedStyling {
  title: string
  looks: StylingLook[]
}

// 解析「服装/造型版定妆照」md → { title, looks }（造型创作：逐套只出图 image.edit，不出视频、不合成）。
export function stylingParse(mdText: string): Promise<ParsedStyling> {
  return req<ParsedStyling>('media.styling.parse', { md_text: mdText })
}

// ── 创作模板（「从模板创建」需求5）────────────────────────────────────────
// 模板 = 预置提示词 + 模式（image=图生图走 editImage / video=图生视频走 generateVideo）。
// 内置 20（builtin=true）+ 用户自定义（builtin=false，可删）。点卡 → 上传图 → 直接生成。
export interface MediaTemplate {
  id: string
  name: string
  mode: 'image' | 'video'
  prompt: string
  desc?: string
  builtin: boolean
  has_thumb?: boolean // 是否已有样例缩略图（卡片背景图）
  has_video?: boolean // 视频模板是否已有样例短视频（卡片静音循环自动播放）
}

export function listTemplates(): Promise<MediaTemplate[]> {
  return req<{ templates: MediaTemplate[] }>('media.template.list').then(r => r.templates)
}

function _b64ToObjectUrl(data_b64: string, mime: string): string {
  const bin = atob(data_b64)
  const arr = new Uint8Array(bin.length)

  for (let i = 0; i < bin.length; i += 1) {
    arr[i] = bin.charCodeAt(i)
  }

  return URL.createObjectURL(new Blob([arr], { type: mime }))
}

// 取模板样例图（卡片背景）→ object URL；调用方负责 revoke。无样例则 reject（前端回退渐变占位）。
export async function fetchTemplateThumb(id: string): Promise<string> {
  const { data_b64, mime } = await req<{ data_b64: string; mime: string }>('media.template.thumb', { id })

  return _b64ToObjectUrl(data_b64, mime)
}

// 取模板样例短视频（卡片自动播放预览）→ object URL；调用方负责 revoke。给足超时（视频较大）。
export async function fetchTemplateVideo(id: string): Promise<string> {
  const { data_b64, mime } = await req<{ data_b64: string; mime: string }>('media.template.video', { id }, 60_000)

  return _b64ToObjectUrl(data_b64, mime)
}

// 添加自定义模板（持久化到 ${HERMES_HOME}/media/templates.json）。
export function addTemplate(name: string, prompt: string, mode: 'image' | 'video', desc = ''): Promise<MediaTemplate> {
  return req<{ template: MediaTemplate }>('media.template.add', { name, prompt, mode, desc }).then(r => r.template)
}

// 删除自定义模板（内置不可删）。
export function deleteTemplate(id: string): Promise<{ deleted: string }> {
  return req('media.template.delete', { id })
}
