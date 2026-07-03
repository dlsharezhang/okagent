// Ok Agent: 飞书 / Lark 扫码绑定卡片。
//
// 流程：start 取设备码二维码 → 前端渲染 → 轮询状态（wait/confirmed）→ confirmed 后端
// 已自动创建 bot 应用、落 FEISHU_* 凭据并重启网关，前端刷新平台列表。
// 后端状态机见 hermes_cli/web_server.py 的 feishu onboarding 一节；扫码注册核心在
// gateway/platforms/feishu.py（_init/_begin/_poll_registration，与 CLI setup 共用）。
import QRCode from 'qrcode'
import { useCallback, useEffect, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { cancelFeishuOnboarding, getFeishuOnboardingStatus, startFeishuOnboarding } from '@/hermes'
import { useI18n } from '@/i18n'
import { notify, notifyError } from '@/store/notifications'

type Phase = 'confirmed' | 'error' | 'idle' | 'scanning' | 'starting'

const POLL_INTERVAL_MS = 2500

export function FeishuOnboardingCard({ onConfigured }: { onConfigured: () => void }) {
  const { t } = useI18n()
  const w = t.messaging.feishuOnboarding
  const [phase, setPhase] = useState<Phase>('idle')
  const [qrDataUrl, setQrDataUrl] = useState<string | null>(null)
  const onboardingIdRef = useRef<string | null>(null)
  const pollTimerRef = useRef<number | null>(null)

  const stopPolling = useCallback(() => {
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current)
      pollTimerRef.current = null
    }
  }, [])

  const renderQr = useCallback(async (url: string) => {
    setQrDataUrl(await QRCode.toDataURL(url, { width: 220, margin: 1 }))
  }, [])

  const poll = useCallback(async () => {
    const id = onboardingIdRef.current

    if (!id) {
      return
    }

    try {
      const result = await getFeishuOnboardingStatus(id)

      if (result.status === 'confirmed') {
        stopPolling()
        setPhase('confirmed')
        notify({ kind: 'success', title: w.successTitle, message: result.app_id ?? '' })
        onConfigured()

        return
      }
    } catch (err) {
      stopPolling()
      setPhase('error')
      notifyError(err, w.failedTitle)

      return
    }

    pollTimerRef.current = window.setTimeout(() => void poll(), POLL_INTERVAL_MS)
  }, [onConfigured, stopPolling, w])

  const start = useCallback(async () => {
    setPhase('starting')

    try {
      const result = await startFeishuOnboarding()

      onboardingIdRef.current = result.onboarding_id
      await renderQr(result.qr_url)
      setPhase('scanning')
      pollTimerRef.current = window.setTimeout(() => void poll(), POLL_INTERVAL_MS)
    } catch (err) {
      setPhase('error')
      notifyError(err, w.failedTitle)
    }
  }, [poll, renderQr, w])

  const cancel = useCallback(() => {
    stopPolling()

    const id = onboardingIdRef.current

    if (id) {
      void cancelFeishuOnboarding(id).catch(() => undefined)
      onboardingIdRef.current = null
    }

    setPhase('idle')
    setQrDataUrl(null)
  }, [stopPolling])

  useEffect(() => cancel, [cancel])

  return (
    <div className="flex flex-col gap-3 rounded-lg border border-(--ui-border) p-4">
      <div className="text-sm font-medium">{w.title}</div>
      <p className="text-xs text-(--ui-text-tertiary)">{w.intro}</p>

      {phase === 'idle' || phase === 'error' ? (
        <Button className="self-start" onClick={() => void start()} size="sm">
          {w.startButton}
        </Button>
      ) : null}

      {phase === 'starting' && <p className="text-xs">{w.fetchingQr}</p>}

      {phase === 'scanning' && qrDataUrl ? (
        <div className="flex flex-col items-start gap-2">
          <img alt={w.qrAlt} className="rounded bg-white p-2" height={220} src={qrDataUrl} width={220} />
          <p className="text-xs text-(--ui-text-secondary)">{w.scanHint}</p>
          <Button onClick={cancel} size="sm" variant="ghost">
            {w.cancelButton}
          </Button>
        </div>
      ) : null}

      {phase === 'confirmed' && <p className="text-xs text-(--ui-text-secondary)">{w.confirmedHint}</p>}
    </div>
  )
}
