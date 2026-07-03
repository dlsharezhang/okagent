// Ok Agent: 「工具」view —— AI 效率工具箱。首页铺 tile，点进各工具子视图。
// 一工具一子视图文件（app/tools/<t>.tsx）；与「技能与工具」(agent 技能目录)是两回事。
import type * as React from 'react'
import { useEffect, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'

import { PAGE_INSET_X } from '../layout-constants'
import type { SetStatusbarItemGroup } from '../shell/statusbar-controls'

import { DashboardView } from './dashboard'
import { ExcelView } from './excel'
import { ImageToolView } from './image'
import { MeetingView } from './meeting'
import { NotesView } from './notes'
import { OcrView } from './ocr'
import { PaperView } from './paper'
import { PdfToolView } from './pdf'
import { PolishView } from './polish'
import { PptView } from './ppt'
import { MySkillsView } from './skills'
import { SkillSquare } from './skill-square'
import { SummarizeView } from './summarize'
import { TaskView } from './task'

interface ToolsViewProps extends React.ComponentProps<'section'> {
  setStatusbarItemGroup?: SetStatusbarItemGroup
}

type ToolView =
  | 'home'
  | 'dashboard'
  | 'excel'
  | 'files'
  | 'image'
  | 'meeting'
  | 'ocr'
  | 'paper'
  | 'polish'
  | 'ppt'
  | 'skills'
  | 'summary'
  | 'task'
  | 'todo'

// 工具 tile（emoji 图标稳，不依赖图标字体名）。
const TOOLS: { id: ToolView; emoji: string; name: string; desc: string; ready?: boolean }[] = [
  { id: 'task', emoji: '🎯', name: '办公任务', desc: '一句话，AI 自动办（自动调工具）', ready: true },
  { id: 'skills', emoji: '🧩', name: '我的技能', desc: '一句话造专属技能，随时调用', ready: true },
  { id: 'ppt', emoji: '📊', name: 'PPT 生成', desc: '一句话/大纲 → 可编辑 PPT', ready: true },
  { id: 'meeting', emoji: '🎙️', name: '录音转文字', desc: '自动会议纪要', ready: true },
  { id: 'excel', emoji: '📈', name: 'Excel 助手', desc: '公式 / 清洗 / 透视', ready: true },
  { id: 'dashboard', emoji: '📊', name: '数据看板', desc: '表格 → 交互式可视化面板', ready: true },
  { id: 'paper', emoji: '📝', name: '论文写作', desc: '源材料 → 大纲 → 逐节起草 → 导出 Word', ready: true },
  { id: 'summary', emoji: '📄', name: '长文总结', desc: '长文 / 合同 / PDF 总结', ready: true },
  { id: 'polish', emoji: '✉️', name: '邮件/周报润色', desc: 'AI 润色小工具', ready: true },
  { id: 'ocr', emoji: '🔤', name: '截图取字 + 翻译', desc: '图片文字提取(OCR)', ready: true },
  { id: 'files', emoji: '🗂️', name: '文件小工具', desc: 'PDF转Word / 压缩 / 合并', ready: true },
  { id: 'todo', emoji: '✅', name: '待办 / 速记', desc: '效率速记', ready: true },
  { id: 'image', emoji: '🖼️', name: '配图 / 抠图', desc: '免费配图小工具', ready: true }
]

// 子视图标题（首页显示「工具」）。
const VIEW_TITLE: Record<string, string> = {
  task: '办公任务',
  skills: '我的技能',
  ppt: 'PPT 生成',
  polish: '邮件/周报润色',
  summary: '长文总结',
  ocr: '截图取字 + 翻译',
  meeting: '录音转文字',
  image: '配图 / 抠图',
  files: '文件小工具',
  excel: 'Excel 助手',
  dashboard: '数据看板',
  paper: '论文写作',
  todo: '待办 / 速记'
}

export function ToolsView({ setStatusbarItemGroup, ...sectionProps }: ToolsViewProps) {
  const [view, setView] = useState<ToolView>('home')

  useEffect(() => setStatusbarItemGroup?.('tools', []), [setStatusbarItemGroup])

  return (
    <section className={`flex min-h-0 flex-1 flex-col ${PAGE_INSET_X}`} {...sectionProps}>
      <div className="flex items-center gap-2 px-6 py-3">
        {view !== 'home' && (
          <Button onClick={() => setView('home')} size="xs" type="button" variant="ghost">
            <Codicon className="mr-1" name="arrow-left" size="0.8rem" />
            工具技能
          </Button>
        )}
        <span className="text-sm font-semibold text-foreground">
          {view === 'home' ? '工具技能' : (VIEW_TITLE[view] ?? '工具技能')}
        </span>
        {view === 'home' && <span className="text-xs text-muted-foreground">效率工具 · 技能广场</span>}
      </div>

      {view === 'home' && (
        <div className="min-h-0 flex-1 overflow-auto px-6 pb-6">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4">
            {TOOLS.map(t => (
              <button
                className="group relative flex flex-col items-start gap-1 rounded-xl border border-(--ui-stroke-tertiary) bg-background p-4 text-left transition hover:border-(--theme-primary) hover:bg-muted/40 disabled:cursor-default disabled:opacity-60"
                disabled={!t.ready}
                key={t.id}
                onClick={() => t.ready && setView(t.id)}
                type="button"
              >
                <span className="text-2xl">{t.emoji}</span>
                <span className="mt-1 text-sm font-medium text-foreground">{t.name}</span>
                <span className="line-clamp-1 text-[0.7rem] text-muted-foreground">{t.desc}</span>
                {!t.ready && (
                  <span className="absolute right-2 top-2 rounded bg-muted px-1.5 py-0.5 text-[0.6rem] text-muted-foreground">敬请期待</span>
                )}
              </button>
            ))}
          </div>

          <SkillSquare />
        </div>
      )}
      {view === 'task' && <TaskView />}
      {view === 'skills' && <MySkillsView />}
      {view === 'ppt' && <PptView />}
      {view === 'polish' && <PolishView />}
      {view === 'summary' && <SummarizeView />}
      {view === 'ocr' && <OcrView />}
      {view === 'meeting' && <MeetingView />}
      {view === 'image' && <ImageToolView />}
      {view === 'files' && <PdfToolView />}
      {view === 'excel' && <ExcelView />}
      {view === 'dashboard' && <DashboardView />}
      {view === 'paper' && <PaperView />}
      {view === 'todo' && <NotesView />}
    </section>
  )
}
