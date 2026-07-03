import { ThreadPrimitive, useAuiEvent, useAuiState } from '@assistant-ui/react'
import { useVirtualizer, type Virtualizer } from '@tanstack/react-virtual'
import {
  type ComponentProps,
  type FC,
  memo,
  type ReactNode,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef
} from 'react'

import { setMutableRef } from '@/lib/mutable-ref'
import { cn } from '@/lib/utils'
import { setThreadScrolledUp } from '@/store/thread-scroll'

const ESTIMATED_ITEM_HEIGHT = 220
const OVERSCAN = 4
const AT_BOTTOM_THRESHOLD = 4
// 中小会话（≤ 这个轮数）整列全渲染、不虚拟化：固定 220px 估值对长回答（可达 ~1500px）
// 严重低估，虚拟化向上滚时按真高修正会把视图推得乱跳；全渲染没有估值就没有这种跳动，
// 几十轮 markdown 桌面端扛得住。超过阈值的超长会话才回退虚拟化以保性能。
const NO_VIRTUALIZE_MAX_GROUPS = 60

type ThreadMessageComponents = ComponentProps<typeof ThreadPrimitive.MessageByIndex>['components']

type MessageGroup = { id: string; index: number; kind: 'standalone' } | { id: string; indices: number[]; kind: 'turn' }

interface VirtualizedThreadProps {
  clampToComposer: boolean
  components: ThreadMessageComponents
  emptyPlaceholder?: ReactNode
  loadingIndicator?: ReactNode
  sessionKey?: string | null
}

function buildGroups(signature: string): MessageGroup[] {
  if (!signature) {
    return []
  }

  const messages = signature.split('\n').map(row => {
    const [index, id, role] = row.split(':')

    return { id, index: Number(index), role }
  })

  const groups: MessageGroup[] = []

  for (let i = 0; i < messages.length; i++) {
    const message = messages[i]

    if (message.role !== 'user') {
      groups.push({ id: message.id, index: message.index, kind: 'standalone' })

      continue
    }

    const indices = [message.index]

    while (i + 1 < messages.length && messages[i + 1].role !== 'user') {
      indices.push(messages[++i].index)
    }

    groups.push({ id: message.id, indices, kind: 'turn' })
  }

  return groups
}

const VirtualizedThreadInner: FC<VirtualizedThreadProps> = ({
  clampToComposer,
  components,
  emptyPlaceholder,
  loadingIndicator,
  sessionKey
}) => {
  const messageSignature = useAuiState(s =>
    s.thread.messages.map((message, index) => `${index}:${message.id}:${message.role}`).join('\n')
  )

  const isRunning = useAuiState(s => s.thread.isRunning)

  const groups = useMemo(() => buildGroups(messageSignature), [messageSignature])
  const renderEmpty = groups.length === 0 && Boolean(emptyPlaceholder)
  // 整列全渲染 vs 虚拟化（见 NO_VIRTUALIZE_MAX_GROUPS）。
  const virtualize = groups.length > NO_VIRTUALIZE_MAX_GROUPS
  const scrollerRef = useRef<HTMLDivElement | null>(null)

  // Shared ref so scrollToFn can check whether the user is parked at the
  // bottom without needing a ref from inside useThreadScrollAnchor.
  const stickyBottomRef = useRef(true)

  const virtualizer = useVirtualizer({
    count: groups.length,
    estimateSize: () => ESTIMATED_ITEM_HEIGHT,
    getItemKey: index => groups[index]?.id ?? index,
    getScrollElement: () => scrollerRef.current,
    // Seed the rect so the initial range mounts something before
    // `observeElementRect` reports the real layout (it overrides this).
    initialRect: { height: 600, width: 800 },
    overscan: OVERSCAN,
    // When the virtualizer adjusts scroll due to item measurement changes,
    // skip the adjustment if the user is at the bottom. Our ResizeObserver +
    // pinToBottom loop handles scroll anchoring; letting the virtualizer also
    // adjust creates a feedback loop where the two fight each other,
    // producing visible rubber-banding (the view snaps to the composer
    // then jumps back up).
    scrollToFn: (offset, _options, instance) => {
      const el = instance.scrollElement

      if (!el) {
        return
      }

      if (stickyBottomRef.current) {
        const maxScroll = el.scrollHeight - el.clientHeight
        const distFromBottom = maxScroll - el.scrollTop

        if (distFromBottom <= AT_BOTTOM_THRESHOLD && offset < maxScroll) {
          return
        }
      }

      ;(el as HTMLElement).scrollTo(0, offset)
    }
  })

  useThreadScrollAnchor({
    enabled: !renderEmpty,
    groupCount: groups.length,
    isRunning,
    scrollerRef,
    sessionKey: sessionKey ?? null,
    stickyBottomRef,
    virtualize,
    virtualizer
  })

  const virtualItems = virtualizer.getVirtualItems()
  const totalSize = virtualizer.getTotalSize()
  const paddingTop = virtualItems[0]?.start ?? 0
  const paddingBottom = Math.max(0, totalSize - (virtualItems.at(-1)?.end ?? 0))

  // 一个 group 的内容体（turn 对 = 用户+助手；standalone = 单条），两种渲染路径共用。
  const renderGroupBody = (group: MessageGroup): ReactNode =>
    group.kind === 'turn' ? (
      <div
        className="composer-human-ai-pair-container relative flex min-w-0 flex-col gap-(--conversation-turn-gap)"
        data-slot="aui_turn-pair"
      >
        {group.indices.map(index => (
          <ThreadPrimitive.MessageByIndex components={components} index={index} key={index} />
        ))}
      </div>
    ) : (
      <ThreadPrimitive.MessageByIndex components={components} index={group.index} />
    )

  return (
    <div
      className="relative min-h-0 max-w-full overflow-hidden contain-[layout_paint]"
      style={{ height: clampToComposer ? 'var(--thread-viewport-height)' : '100%' }}
    >
      <div
        // [overflow-anchor:none]：关掉浏览器原生滚动锚定。本列表是自然流 + padding 占位虚拟化，
        // 向上滚时高个消息（被 220px 估值低估）首次挂载后被 @tanstack/react-virtual 测高补偿一次；
        // 若再叠浏览器的原生锚定，同一个高度差被**双重纠正** → 视图猛跳（鼠标滚轮整格更明显）。
        // 只留 TanStack 的补偿，跳动消失。诊断见 scripts/diag-scroll-reset.mjs。
        className="size-full overflow-x-hidden overflow-y-auto overscroll-contain [overflow-anchor:none]"
        data-slot="aui_thread-viewport"
        ref={scrollerRef}
      >
        {renderEmpty ? (
          <div
            className="mx-auto grid h-full w-full max-w-(--composer-width) grid-rows-[minmax(0,1fr)_auto] min-w-0 gap-(--conversation-turn-gap) px-6 py-8"
            data-slot="aui_thread-content"
          >
            {emptyPlaceholder}
          </div>
        ) : (
          <div
            className={cn(
              'mx-auto flex w-full max-w-(--composer-width) min-w-0 flex-col px-6 pt-[calc(var(--titlebar-height)+1.5rem)]'
            )}
            data-slot="aui_thread-content"
          >
            {/* 自然流虚拟化：挂载项作为普通 flex 兄弟节点渲染，让用户气泡的 position:sticky
                相对滚动容器生效（不被 transform 干扰）；padding 占位为未挂载项预留滚动空间。
                中小会话(≤NO_VIRTUALIZE_MAX_GROUPS)走 else：整列全渲染、无估值、无测高跳动。 */}
            {virtualize ? (
              <div style={{ paddingBottom: `${paddingBottom}px`, paddingTop: `${paddingTop}px` }}>
                {virtualItems.map(virtualItem => {
                  const group = groups[virtualItem.index]

                  if (!group) {
                    return null
                  }

                  return (
                    <div
                      className="flex min-w-0 flex-col gap-(--conversation-turn-gap) pb-(--conversation-turn-gap)"
                      data-index={virtualItem.index}
                      key={virtualItem.key}
                      ref={virtualizer.measureElement}
                    >
                      {renderGroupBody(group)}
                    </div>
                  )
                })}
              </div>
            ) : (
              groups.map((group, index) => (
                <div
                  className={cn(
                    'flex min-w-0 flex-col gap-(--conversation-turn-gap) pb-(--conversation-turn-gap)',
                    // 孤立用户消息（一条 user、无 AI 回复）后面紧跟下一条用户气泡会"粘"成一片，
                    // 加底部间距把两条用户输入分开。
                    group.kind === 'turn' && group.indices.length === 1 && 'mb-4'
                  )}
                  data-index={index}
                  key={group.id}
                >
                  {renderGroupBody(group)}
                </div>
              ))
            )}
            {loadingIndicator}
            {clampToComposer && (
              <div
                aria-hidden="true"
                className="shrink-0"
                data-slot="aui_composer-clearance"
                style={{ height: 'var(--thread-last-message-clearance)' }}
              />
            )}
          </div>
        )}
      </div>
    </div>
  )
}

export const VirtualizedThread = memo(VirtualizedThreadInner)

function scrollElementToBottom(el: HTMLDivElement) {
  el.scrollTop = el.scrollHeight
}

interface ScrollAnchorOptions {
  enabled: boolean
  groupCount: number
  isRunning: boolean
  scrollerRef: React.RefObject<HTMLDivElement | null>
  sessionKey: string | null
  stickyBottomRef: React.MutableRefObject<boolean>
  virtualize: boolean
  virtualizer: Virtualizer<HTMLDivElement, Element>
}

function useThreadScrollAnchor({
  enabled,
  groupCount,
  isRunning,
  scrollerRef,
  sessionKey,
  stickyBottomRef,
  virtualize,
  virtualizer
}: ScrollAnchorOptions) {
  // `stickyBottomRef` = parked at bottom, content growth should follow. Cleared on
  // user-driven upward scroll; re-armed when they reach bottom again.
  // This is a shared ref — scrollToFn reads it to prevent the virtualizer's
  // measurement adjustments from fighting our pinToBottom.
  const lastTopRef = useRef(0)
  const lastHeightRef = useRef(0)
  const lastClientHeightRef = useRef(0)
  // Counter that tracks how many scroll events we expect to be ours rather
  // than the user's. `pinToBottom` writes `el.scrollTop`, which fires an
  // async `scroll` event; without this guard the on-scroll handler can race
  // with the programmatic write (because content also grew, the *resulting*
  // scrollTop can be lower than `lastTopRef` from the previous frame) and
  // misread the programmatic pin as the user scrolling up — which disarms
  // sticky-bottom and the user's just-submitted message slides above the
  // fold. See `apps/desktop/scripts/measure-jump.mjs` for the repro
  // (distFromBottom 0 → 49 within one frame, sticking forever).
  const programmaticScrollPendingRef = useRef(0)
  const prevSessionKeyRef = useRef(sessionKey)
  const prevGroupCountRef = useRef(0)

  const pinToBottom = useCallback(() => {
    const el = scrollerRef.current

    if (!el) {
      return
    }

    // Already parked at the bottom: writing `scrollTop` is a no-op and the
    // browser fires NO scroll event, so arming the programmatic gate here would
    // leave it permanently set. Repeated pins (streaming heartbeats, the
    // post-run lock loop) then accumulate the gate, and the next genuine user
    // scroll-up is misread as one of our programmatic scrolls — re-arming
    // sticky-bottom and yanking the viewport back down. Refresh trackers, bail.
    const distFromBottom = el.scrollHeight - (el.scrollTop + el.clientHeight)

    if (distFromBottom <= AT_BOTTOM_THRESHOLD) {
      lastTopRef.current = el.scrollTop
      lastHeightRef.current = el.scrollHeight
      lastClientHeightRef.current = el.clientHeight

      return
    }

    // Hold the disarm gate across the scroll event the next line will fire.
    // Set to 1 rather than incrementing: coalesced writes within a frame fire a
    // single scroll event, so a counter > 1 can never drain and would swallow a
    // later real user scroll.
    programmaticScrollPendingRef.current = 1
    scrollElementToBottom(el)
    lastTopRef.current = el.scrollTop
    lastHeightRef.current = el.scrollHeight
    lastClientHeightRef.current = el.clientHeight
  }, [scrollerRef])

  const jumpToBottom = useCallback(() => {
    setMutableRef(stickyBottomRef, true)

    // 虚拟化时用 scrollToIndex 定位末项；整列全渲染时 scrollHeight 是真实的，
    // 直接 pinToBottom（scrollTop=scrollHeight）即落到真底，不能走估值的 scrollToIndex。
    if (virtualize && groupCount > 0) {
      virtualizer.scrollToIndex(groupCount - 1, { align: 'end', behavior: 'auto' })
    }

    requestAnimationFrame(() => {
      if (stickyBottomRef.current) {
        pinToBottom()
      }
    })
  }, [groupCount, pinToBottom, stickyBottomRef, virtualize, virtualizer])

  useEffect(() => () => setThreadScrolledUp(false), [])

  // Track at-bottom state, dim composer when scrolled up, disarm on user
  // scroll/wheel/touch.
  useEffect(() => {
    const el = scrollerRef.current

    if (!el) {
      return undefined
    }

    const disarm = () => {
      setMutableRef(stickyBottomRef, false)
      programmaticScrollPendingRef.current = 0
    }

    const onScroll = () => {
      const top = el.scrollTop

      // If this scroll event is the consequence of `pinToBottom` writing
      // `el.scrollTop`, treat it as ours: don't disarm. The RO + rAF pin
      // loop will re-pin on the next frame if the browser clamped us
      // short of bottom (because content grew in the same frame).
      // Without this guard the post-pin scrollTop gets misread as the
      // user scrolling up, disarming sticky-bottom permanently and
      // leaving the just-submitted message below the fold.
      if (programmaticScrollPendingRef.current > 0) {
        programmaticScrollPendingRef.current -= 1
        lastTopRef.current = top
        lastHeightRef.current = el.scrollHeight
        lastClientHeightRef.current = el.clientHeight
        // Always re-arm — sticky-bottom should hold through clamp races.
        setMutableRef(stickyBottomRef, true)
        const atBottom = el.scrollHeight - (top + el.clientHeight) <= AT_BOTTOM_THRESHOLD
        setThreadScrolledUp(!atBottom)

        return
      }

      // Disarm only when `scrollTop` decreases while both content height and
      // viewport height are stable. A bare `top < lastTopRef.current` check is
      // unsafe: virtualizer measurement, streaming markdown, composer resizing,
      // window resizing, and toolbar/status updates can all move scrollTop as a
      // layout side effect. Wheel-up and touchmove still disarm immediately via
      // their own listeners below, so real user intent remains covered.
      const heightGrew = el.scrollHeight > lastHeightRef.current
      const clientHeightChanged = Math.abs(el.clientHeight - lastClientHeightRef.current) > 1

      if (!heightGrew && !clientHeightChanged && top + 1 < lastTopRef.current) {
        setMutableRef(stickyBottomRef, false)
      }

      lastTopRef.current = top
      lastHeightRef.current = el.scrollHeight
      lastClientHeightRef.current = el.clientHeight

      const atBottom = el.scrollHeight - (top + el.clientHeight) <= AT_BOTTOM_THRESHOLD

      if (atBottom) {
        setMutableRef(stickyBottomRef, true)
      }

      setThreadScrolledUp(!atBottom)
    }

    const onWheel = (event: WheelEvent) => {
      if (event.deltaY < 0) {
        disarm()
      }
    }

    el.addEventListener('scroll', onScroll, { passive: true })
    el.addEventListener('wheel', onWheel, { passive: true })
    el.addEventListener('touchmove', disarm, { passive: true })

    return () => {
      el.removeEventListener('scroll', onScroll)
      el.removeEventListener('wheel', onWheel)
      el.removeEventListener('touchmove', disarm)
    }
  }, [scrollerRef, stickyBottomRef])

  // Intentionally NO streaming auto-follow. Earlier builds ran a
  // ResizeObserver here that re-pinned the viewport to the bottom on every
  // content growth while a turn was running, so the chat tracked tokens as
  // they streamed. That behavior is removed by request: once a turn is in
  // flight the viewport stays exactly where the user left it. The viewport
  // is still moved to the bottom ONCE per user submit / new turn / session
  // change (see the layout effect and the session-change effect below) so a
  // freshly submitted message lands in view — but it does not chase the
  // stream afterward.

  // Jump to bottom on session change OR when an empty thread first gets
  // content. Both share the same intent and the same effect.
  useEffect(() => {
    const sessionChanged = prevSessionKeyRef.current !== sessionKey
    const becameNonEmpty = prevGroupCountRef.current === 0 && groupCount > 0

    prevSessionKeyRef.current = sessionKey
    prevGroupCountRef.current = groupCount

    if (enabled && (sessionChanged || becameNonEmpty)) {
      jumpToBottom()
    }
  }, [enabled, groupCount, jumpToBottom, sessionKey])

  // Pre-paint pin: when groupCount increases while armed (a new turn arriving
  // from the user submit or assistant turn start), pin BEFORE the browser
  // commits the layout to screen. Using useLayoutEffect rather than useEffect
  // so this runs synchronously after React commits the DOM mutation but before
  // the browser paints. Without this, there's a ~50ms visual window where the
  // new message sits below the fold.
  //
  // We pin TWICE in this critical path — once synchronously, then once on
  // the next rAF. The second pin catches the case where React mounts the
  // new message in the second commit (after our layout effect ran), which
  // grows scrollHeight again; without the rAF pin the user briefly sees a
  // ~15 px gap below the new message. This fires once per user submit / new
  // turn arrival — it is NOT streaming-token follow (that path is removed
  // above), so a turn that streams a long response after this initial jump
  // will not chase the bottom.
  const prevGroupCountForLayoutRef = useRef(groupCount)
  useLayoutEffect(() => {
    if (!enabled) {
      return
    }

    if (groupCount > prevGroupCountForLayoutRef.current && stickyBottomRef.current) {
      // Defer to rAF so that browser scroll/wheel events from the current
      // frame are processed first.  Without this deferral, a trackpad
      // scroll-up during streaming can race with this effect: the wheel
      // event hasn't fired yet so stickyBottomRef is still true, and the
      // immediate pinToBottom() would snap the viewport back to bottom
      // against the user's intent.
      requestAnimationFrame(() => {
        if (stickyBottomRef.current) {
          pinToBottom()
        }
      })
    }

    prevGroupCountForLayoutRef.current = groupCount
  }, [enabled, groupCount, pinToBottom, stickyBottomRef])

  // Intentionally NO post-run bottom lock. Earlier builds kept pinning to
  // the bottom for POST_RUN_BOTTOM_LOCK_MS after `isRunning` flipped false to
  // chase final Shiki re-highlight measurement. With streaming follow gone,
  // re-pinning at completion would yank the viewport back to the bottom even
  // though the user is reading earlier content — the opposite of what's
  // wanted. The one-time submit / new-turn jump already covers landing a
  // fresh message in view.
  const prevIsRunningForLayoutRef = useRef(isRunning)
  useLayoutEffect(() => {
    prevIsRunningForLayoutRef.current = isRunning
  }, [isRunning])

  useAuiEvent('thread.runStart', jumpToBottom)
}
