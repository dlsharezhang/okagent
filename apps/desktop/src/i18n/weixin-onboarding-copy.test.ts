// 防回归：weixinOnboarding 文案必须位于顶层 messaging 节（曾被脚本误插进
// commandCenter.nav.messaging 子对象导致运行时 undefined → 页面崩溃）。
import { describe, expect, it } from 'vitest'

import { en } from './en'
import { ja } from './ja'
import { zh } from './zh'
import { zhHant } from './zh-hant'

describe('messaging.weixinOnboarding copy', () => {
  it.each([
    ['en', en],
    ['zh', zh],
    ['zh-hant', zhHant],
    ['ja', ja]
  ])('%s has complete weixinOnboarding section', (_name, locale) => {
    const w = locale.messaging.weixinOnboarding

    expect(w.title).toBeTruthy()
    expect(w.startButton).toBeTruthy()
    expect(w.scanHint).toBeTruthy()
    expect(w.confirmedHint).toBeTruthy()
  })
})
