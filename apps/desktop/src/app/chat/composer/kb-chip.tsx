// Ok Agent: composer knowledge-base selector (PRD-2.3 选择知识库).
// Sits left of the input. Selection rides on every prompt.submit as
// `knowledge_base`; the gateway retrieves and injects matching chunks.
import { useStore } from '@nanostores/react'
import { useState } from 'react'

import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger
} from '@/components/ui/dropdown-menu'
import { useI18n } from '@/i18n'
import { type KbInfo, listKbs } from '@/lib/kb'
import { cn } from '@/lib/utils'
import { $selectedKb, setSelectedKb } from '@/store/kb'
import { notifyError } from '@/store/notifications'

export function KbChip() {
  const { t } = useI18n()
  const c = t.knowledge.chip
  const selected = useStore($selectedKb)
  const [kbs, setKbs] = useState<KbInfo[] | null>(null)
  const [loading, setLoading] = useState(false)

  async function handleOpenChange(open: boolean) {
    if (!open || loading) {
      return
    }

    setLoading(true)

    try {
      setKbs(await listKbs())
    } catch (err) {
      notifyError(err, t.knowledge.loadListFailed)
    } finally {
      setLoading(false)
    }
  }

  const active = selected !== ''

  return (
    <DropdownMenu onOpenChange={open => void handleOpenChange(open)}>
      <DropdownMenuTrigger asChild>
        <Button
          aria-label={active ? c.title(selected) : c.select}
          className={cn(
            'h-7 max-w-40 gap-1 rounded-full px-2 text-xs',
            active ? 'text-foreground' : 'text-(--ui-text-tertiary) hover:text-foreground'
          )}
          size="sm"
          title={active ? c.title(selected) : c.select}
          type="button"
          variant="ghost"
        >
          <Codicon name="library" size="0.8rem" />
          {active && <span className="truncate">{selected}</span>}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="max-h-72 w-56 overflow-y-auto" side="top">
        <DropdownMenuLabel>{c.select}</DropdownMenuLabel>
        {loading && kbs === null ? (
          <DropdownMenuItem disabled>{c.loadingItem}</DropdownMenuItem>
        ) : (kbs ?? []).length === 0 ? (
          <DropdownMenuItem disabled>{c.empty}</DropdownMenuItem>
        ) : (
          (kbs ?? []).map(kb => (
            <DropdownMenuItem key={kb.name} onClick={() => setSelectedKb(kb.name)}>
              <Codicon className={cn(kb.name !== selected && 'invisible')} name="check" size="0.75rem" />
              <span className="truncate">{kb.name}</span>
              <span className="ml-auto text-[0.65rem] text-(--ui-text-tertiary)">{c.docs(kb.doc_count)}</span>
            </DropdownMenuItem>
          ))
        )}
        {active && (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem onClick={() => setSelectedKb('')}>
              <Codicon name="close" size="0.75rem" />
              {c.none}
            </DropdownMenuItem>
          </>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
