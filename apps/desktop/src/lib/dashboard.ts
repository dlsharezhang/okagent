// Ok Agent: 工具 ·「数据看板」RPC 客户端（office.dashboard）。
// 架构A：上传表 + 一句话需求 → LLM 产看板 IR → pandas 算数 → 内嵌 ECharts 的自包含 HTML。
// 后端 tui_gateway/office_tools.py。
import { ensureActiveGatewayOpen } from '@/store/gateway'

export interface DashboardResult {
  title: string
  html: string // 自包含 HTML（内嵌 echarts），前端 iframe 预览
  path: string // 落盘路径，可用「浏览器打开」
  panel_count: number
  warnings: string[]
}

// 表（xlsx/csv）+ 需求 → 交互式可视化看板。LLM 产 IR + pandas 算数，给足超时。
export function generateDashboard(p: { filename: string; dataB64: string; request: string }): Promise<DashboardResult> {
  return ensureActiveGatewayOpen().then(gateway => {
    if (!gateway) {
      throw new Error('Gateway 未连接')
    }

    return gateway.request<DashboardResult>(
      'office.dashboard',
      { filename: p.filename, data_b64: p.dataB64, request: p.request },
      180_000
    )
  })
}
