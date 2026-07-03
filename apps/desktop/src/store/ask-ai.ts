// Ok Agent: 「问AI」面板状态——临时多轮"裸 LLM"速记对话（不持久化、不进会话列表）。
// 融入右侧栏「右坞」：与终端互斥（同一坞位只占一个），由状态栏开关切换；
// 条件渲染 + nonce 重挂载 = 每次打开都是新的；选中文字经 $askAiSeed 预填输入框。
import { atom } from 'nanostores'

import { $terminalTakeover, setTerminalTakeover } from '@/app/right-sidebar/store'

// 右坞是否切到「问AI」。不持久化——每次启动默认关闭、每开即新。
export const $askAiTakeover = atom<boolean>(false)
export const $askAiSeed = atom<string>('')
// 每次打开自增——面板内层按它做 key 重挂载，保证"每开即新"（即使已打开再点也重置）。
export const $askAiNonce = atom<number>(0)

// 终端被打开时让出坞位。互斥逻辑全部收在本 store 内，零上游 store 改动。
// （subscribe 在订阅时会以当前值触发一次：终端为开则清问AI，否则无副作用。）
$terminalTakeover.subscribe(on => {
  if (on) {
    $askAiTakeover.set(false)
  }
})

export function setAskAiTakeover(active: boolean): void {
  $askAiTakeover.set(active)

  if (active) {
    setTerminalTakeover(false) // 抢占坞位：关掉终端
  }
}

export function openAskAi(seed?: string): void {
  $askAiSeed.set(seed ?? '')
  $askAiNonce.set($askAiNonce.get() + 1)
  setAskAiTakeover(true)
}

export function closeAskAi(): void {
  setAskAiTakeover(false)
  $askAiSeed.set('')
}
