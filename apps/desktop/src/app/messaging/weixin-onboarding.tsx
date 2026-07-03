// Ok Agent: 个人微信（iLink）扫码绑定卡片。
//
// 流程：start 取码 → 前端渲染二维码 → 轮询状态（wait/scanned/refreshed/
// confirmed）→ confirmed 后端已落凭据并自动重启网关，前端刷新平台列表。
// 后端状态机见 hermes_cli/web_server.py 的 weixin onboarding 一节。
import QRCode from 'qrcode'
import { useCallback, useEffect, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { cancelWeixinOnboarding, getWeixinOnboardingStatus, startWeixinOnboarding } from '@/hermes'
import { useI18n } from '@/i18n'
import { notify, notifyError } from '@/store/notifications'

type Phase = 'confirmed' | 'error' | 'idle' | 'scanning' | 'starting'

const POLL_INTERVAL_MS = 2000

export function WeixinOnboardingCard({ onConfigured }: { onConfigured: () => void }) {
  const { t } = useI18n()
  const w = t.messaging.weixinOnboarding
  const [phase, setPhase] = useState<Phase>('idle')
  const [qrDataUrl, setQrDataUrl] = useState<string | null>(null)
  const [scanned, setScanned] = useState(false)
  const [accountId, setAccountId] = useState('')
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
      const result = await getWeixinOnboardingStatus(id)

      if (result.status === 'confirmed') {
        stopPolling()
        setPhase('confirmed')
        setAccountId(result.account_id ?? '')
        notify({ kind: 'success', title: w.successTitle, message: result.account_id ?? '' })
        onConfigured()

        return
      }

      if (result.status === 'scanned') {
        setScanned(true)
      } else if (result.status === 'refreshed' && result.qr_url) {
        setScanned(false)
        await renderQr(result.qr_url)
      }
    } catch (err) {
      stopPolling()
      setPhase('error')
      notifyError(err, w.failedTitle)

      return
    }

    pollTimerRef.current = window.setTimeout(() => void poll(), POLL_INTERVAL_MS)
  }, [onConfigured, renderQr, stopPolling, w])

  const start = useCallback(async () => {
    setPhase('starting')
    setScanned(false)

    try {
      const result = await startWeixinOnboarding()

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
      void cancelWeixinOnboarding(id).catch(() => undefined)
      onboardingIdRef.current = null
    }

    setPhase('idle')
    setQrDataUrl(null)
    setScanned(false)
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
          <p className="text-xs text-(--ui-text-secondary)">{scanned ? w.scannedHint : w.scanHint}</p>
          <Button onClick={cancel} size="sm" variant="ghost">
            {w.cancelButton}
          </Button>
        </div>
      ) : null}

      {phase === 'confirmed' && (
        <p className="text-xs text-(--ui-text-secondary)">
          {w.confirmedHint} {accountId ? `（${accountId}）` : ''}
        </p>
      )}
    </div>
  )
}
