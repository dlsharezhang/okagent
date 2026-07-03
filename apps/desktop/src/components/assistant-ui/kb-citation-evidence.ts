// 引用卡片证据匹配（#27/#31）——纯逻辑，无 React 依赖，便于单测。
// 给定"命中块原文"与"模型答案"，求出块里被答案引用到的高亮区间（按块原文索引）。
// 区间为空 = 该块不是答案出处，调用方据此过滤，避免拿无关块充数。

// 去空白归一化，保留"归一化字符 → 原文索引"映射（PDF 抽取常在数字/词间塞空格，
// 如块"5000 元" vs 答案"5000元"，归一化后才能对上；高亮时再用映射回到原文区间）。
export function normalize(s: string): { norm: string; map: number[] } {
  const chars: string[] = []
  const map: number[] = []
  for (let i = 0; i < s.length; i++) {
    if (!/\s/.test(s[i])) {
      chars.push(s[i])
      map.push(i)
    }
  }
  return { norm: chars.join(''), map }
}

// 两类证据：
// ① 数字/数值：答案数字串（去空白）在块归一化里逐个定位。**单个数字（无单位）不算证据**
//    ——"3""1"这类太常见，会匹配到任何含该数字的无关块（误高亮）；要求 ≥2 字符或带单位。
// ② 文本：答案与块的公共子串（贪心取 ≥minLen 的最长匹配）——模型改写处自然断开、相同的
//    长段照亮，既治空白差异又容忍改写。
// 为空 = 该块不是答案出处。
export function evidenceRanges(block: string, answer: string): Array<[number, number]> {
  if (!answer || !block) {
    return []
  }
  const B = normalize(block)
  const A = normalize(answer)
  const bRanges: Array<[number, number]> = [] // B.norm 索引区间

  // ① 数字/数值
  for (const m of answer.matchAll(/\d[\d,.]*\s*(?:元|年|岁|%|个月|天|人|档|级|周|次|平米|平方米)?/g)) {
    const tok = m[0].replace(/\s/g, '')
    // 纯单个数字（无单位、无小数/千分位）太常见，跳过——否则"等级3"的"3"会点亮任意含 3 的块。
    if (!tok || /^\d$/.test(tok)) {
      continue
    }
    let from = B.norm.indexOf(tok)
    while (from !== -1) {
      bRanges.push([from, from + tok.length])
      from = B.norm.indexOf(tok, from + tok.length)
    }
  }

  // ② 文本公共子串（贪心，从 A 每个位置找 B 中最长匹配）
  const minLen = 4
  let i = 0
  while (i < A.norm.length) {
    let best: { b: number; len: number } | null = null
    for (let j = 0; j < B.norm.length; j++) {
      let k = 0
      while (i + k < A.norm.length && j + k < B.norm.length && A.norm[i + k] === B.norm[j + k]) {
        k++
      }
      if (k >= minLen && (!best || k > best.len)) {
        best = { b: j, len: k }
      }
    }
    if (best) {
      bRanges.push([best.b, best.b + best.len])
      i += best.len
    } else {
      i++
    }
  }

  if (bRanges.length === 0) {
    return []
  }
  // B.norm 区间 → 原文区间，再排序合并重叠
  const orig = bRanges
    .map(([s, e]) => [B.map[s], B.map[e - 1] + 1] as [number, number])
    .sort((a, b) => a[0] - b[0])
  const merged: Array<[number, number]> = []
  for (const [s, e] of orig) {
    const last = merged[merged.length - 1]
    if (last && s <= last[1]) {
      last[1] = Math.max(last[1], e)
    } else {
      merged.push([s, e])
    }
  }
  return merged
}
