import { describe, expect, it } from 'vitest'

import { evidenceRanges, normalize } from './kb-citation-evidence'

// 用区间还原出"被高亮的块原文子串"，断言更直观。
function highlighted(block: string, answer: string): string[] {
  return evidenceRanges(block, answer).map(([s, e]) => block.slice(s, e))
}

describe('normalize', () => {
  it('去掉空白并保留原文索引映射', () => {
    const { norm, map } = normalize('5000 元')
    expect(norm).toBe('5000元')
    expect(map).toEqual([0, 1, 2, 3, 5]) // "元"在原文索引 5
  })
})

describe('evidenceRanges 数字证据', () => {
  it('多位数字命中并高亮（跨原文空白）', () => {
    // 块里 PDF 抽取塞了空格，答案没有——归一化后仍对上
    expect(highlighted('岗位工资 5,700 元', '应为5,700元').some(s => s.includes('5,700'))).toBe(true)
  })

  it('带单位的短数字命中（如 6年）', () => {
    expect(highlighted('司龄满 6年 可享', '工作6年').some(s => s.includes('6年'))).toBe(true)
  })

  it('单个裸数字不算证据——避免"等级3"的 3 点亮任意含 3 的块', () => {
    // 块含很多 3，但答案的 3 是"绩效等级3"里的裸数字，不应高亮
    expect(highlighted('本制度第3章 共3条 适用3类人员', '绩效等级3')).toEqual([])
  })

  it('带单位/多位的数字仍命中（回归：不要误伤）', () => {
    expect(highlighted('共14个薪级', '分为14个薪级').some(s => s.includes('14'))).toBe(true)
  })
})

describe('evidenceRanges 文本证据', () => {
  it('≥4 字公共子串高亮，改写处自然断开', () => {
    const hl = highlighted('租房补贴的申请条件如下', '租房补贴的申请需满足以下条件')
    expect(hl.some(s => s.includes('租房补贴的申请'))).toBe(true)
  })

  it('短于阈值的零散重合不算证据（无关块返回空）', () => {
    expect(evidenceRanges('员工食堂提供午餐', '年假为每年十天')).toEqual([])
  })

  it('空答案或空块返回空', () => {
    expect(evidenceRanges('任意块', '')).toEqual([])
    expect(evidenceRanges('', '任意答案')).toEqual([])
  })
})

describe('evidenceRanges 区间合并', () => {
  it('重叠/相邻区间合并、按原文顺序', () => {
    const ranges = evidenceRanges('岗位工资标准为5,700元每月', '岗位工资标准是5,700元')
    // 区间应有序且不重叠
    for (let i = 1; i < ranges.length; i++) {
      expect(ranges[i][0]).toBeGreaterThanOrEqual(ranges[i - 1][1])
    }
  })
})
