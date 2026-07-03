// Ok Agent: 把后端源码（当前分支 HEAD 的 git bundle）与安装脚本staged 进
// 构建目录，随 extraResources 进入安装包。安装时 install.sh 的 repository
// 阶段从本地 bundle 克隆，替代上游 GitHub 下载（我们的代码不在上游仓库）。
const { execFileSync } = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')

const appRoot = path.resolve(__dirname, '..')
const repoRoot = path.resolve(appRoot, '..', '..')
const buildDir = path.join(appRoot, 'build')

fs.mkdirSync(buildDir, { recursive: true })

// 构建守卫：bundle 打的是已提交的分支 tip（git bundle create <branch>），而前端
// vite 构建的是工作树。若带未提交改动构建，会产出"前端=工作树新代码、后端 bundle=
// 旧 HEAD"的错位包——曾导致新加的 kb.* RPC 在装好的实例里报 "unknown method"
// （前端调了、后端 bundle 没有）。这里在打 bundle 前断言工作树干净，从源头杜绝
// 前后端不同源。开发期确需带脏构建可设 OKAGENT_ALLOW_DIRTY_BUILD=1（自负其责，
// 装出来的后端会落后于前端）。
// 只看已跟踪文件的改动（M/A/D/R 等）——它们会进前端构建却不进 bundle，造成错位。
// 未跟踪文件（?? 开头，如临时 icon.png）不进 HEAD、也不必然进前端构建，不算错位源。
const dirty = execFileSync('git', ['status', '--porcelain'], { cwd: repoRoot })
  .toString()
  .split('\n')
  .filter(l => l.trim() && !l.startsWith('??'))
  .join('\n')
  .trim()
if (dirty && process.env.OKAGENT_ALLOW_DIRTY_BUILD !== '1') {
  console.error(
    '[stage-backend-source] 工作树有未提交改动，禁止构建：\n' +
      dirty
        .split('\n')
        .slice(0, 20)
        .map(l => '  ' + l)
        .join('\n') +
      '\n\nbundle 只含已提交的 HEAD，带脏构建会让安装包里的后端落后于前端' +
      '（新 RPC 报 unknown method）。请先 git commit，或设 OKAGENT_ALLOW_DIRTY_BUILD=1 强制。'
  )
  process.exit(1)
}

const branch = execFileSync('git', ['rev-parse', '--abbrev-ref', 'HEAD'], { cwd: repoRoot })
  .toString()
  .trim()
const bundlePath = path.join(buildDir, 'okagent-backend.bundle')

console.log(`[stage-backend-source] bundling ${branch} -> ${bundlePath}`)
execFileSync('git', ['bundle', 'create', bundlePath, branch], { cwd: repoRoot, stdio: 'inherit' })

for (const name of ['install.sh', 'install.ps1']) {
  const src = path.join(repoRoot, 'scripts', name)
  const dst = path.join(buildDir, `okagent-${name}`)
  fs.copyFileSync(src, dst)
  console.log(`[stage-backend-source] staged ${name} -> ${dst}`)
}
