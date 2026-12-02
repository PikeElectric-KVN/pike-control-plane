import { Mail, Phone, ExternalLink } from 'lucide-react'
import type { CSSProperties } from 'react'

import { cn } from '@/utils/cn'
import { initialsOf, shortenUrl, type TextKind } from '@/utils/cellDisplay'
import { fallbackTint, useIsDarkMode } from '@/utils/statusColor'

function href(kind: Exclude<TextKind, null>, value: string): string {
  const s = value.trim()
  if (kind === 'email') return `mailto:${s}`
  if (kind === 'phone') return `tel:${s.replace(/[^\d+]/g, '')}`
  return /^https?:\/\//i.test(s) ? s : `https://${s}`
}

const ICONS = { email: Mail, phone: Phone, url: ExternalLink } as const

/** A typed value with an action affordance.
 *
 *  The ICON is the link; the text is not. Grid cells are click-to-edit, so
 *  making the whole cell a link would cost the ability to correct a typo'd
 *  address — the icon gives the row a real action without shadowing editing.
 *  `stopPropagation` keeps the click from also opening the cell editor. */
export function TypedValue({ kind, value, className }: {
  kind: Exclude<TextKind, null>
  value: string
  className?: string
}) {
  const Icon = ICONS[kind]
  const text = kind === 'url' ? shortenUrl(value) : value
  return (
    <span className={cn('flex min-w-0 items-center gap-1.5', className)}>
      <a
        href={href(kind, value)}
        target={kind === 'url' ? '_blank' : undefined}
        rel={kind === 'url' ? 'noreferrer noopener' : undefined}
        onClick={(e) => e.stopPropagation()}
        onMouseDown={(e) => e.stopPropagation()}
        title={kind === 'email' ? `Email ${value}` : kind === 'phone' ? `Call ${value}` : value}
        className="shrink-0 rounded p-0.5 text-muted-foreground/60 transition-colors hover:bg-primary/10 hover:text-primary"
      >
        <Icon className="h-3 w-3" />
      </a>
      <span className="truncate" title={text}>{text}</span>
    </span>
  )
}

/** Identity marker for the column that names the row. Colored from a hash of
 *  the value (same helper the Kanban/Gallery badges use) so the same person is
 *  always the same color without anyone configuring a palette. */
export function InitialsAvatar({ name, className }: { name: string; className?: string }) {
  const isDark = useIsDarkMode()
  const tint = fallbackTint(name, isDark) as CSSProperties
  return (
    <span
      aria-hidden
      className={cn(
        'flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[9px] font-semibold uppercase leading-none',
        className,
      )}
      style={tint}
    >
      {initialsOf(name)}
    </span>
  )
}
