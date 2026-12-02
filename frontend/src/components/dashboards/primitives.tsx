import { useState } from 'react'
import { ImageOff } from 'lucide-react'
import { cn } from '@/utils/cn'
import { PAGE_ICON_MAP } from '@/pages/dashboards/DashboardBuilderPage'
import type { WidgetDef } from '@/pages/dashboards/DashboardBuilderPage'
import {
  accentStyle, alignClass, justifyClass, GAP_CLASS, type WidgetPad,
} from './widgetPresentation'

/**
 * Layout primitives — the widget types that carry no data source and exist
 * purely so a page can be composed: a heading, a paragraph, a rule, some
 * breathing room, a logo.
 *
 * All presentational: none of them fetch, none of them take orgId/appId, and
 * none of them render HTML from user input (see `TextWidget`).
 */

const TEXT_VARIANT_CLASS = {
  title: 'text-3xl font-semibold tracking-tight text-foreground',
  heading: 'text-xl font-semibold tracking-tight text-foreground',
  subheading: 'text-base font-medium text-foreground',
  body: 'text-sm text-foreground',
  caption: 'text-xs uppercase tracking-widest text-muted-foreground',
} as const

const SECONDARY_CLASS = {
  title: 'text-base text-muted-foreground',
  heading: 'text-sm text-muted-foreground',
  subheading: 'text-sm text-muted-foreground',
  body: 'text-sm text-muted-foreground',
  caption: 'text-xs text-muted-foreground',
} as const

/**
 * Split plain text into paragraphs on blank lines, keeping single newlines as
 * line breaks.
 *
 * Deliberately NOT markdown and deliberately not `dangerouslySetInnerHTML`:
 * this text can come from the AI builder or from a published portal snapshot,
 * and nothing else in the app renders raw HTML. Typing `<b>x</b>` here shows
 * those characters.
 */
function paragraphs(text: string): string[][] {
  return text
    .split(/\n{2,}/)
    .map((block) => block.split('\n'))
    .filter((lines) => lines.some((l) => l.trim() !== ''))
}

export function TextWidget({ widget }: { widget: WidgetDef }) {
  const cfg = widget.config ?? {}
  const variant = cfg.text_variant ?? 'body'
  const body = (cfg.text ?? '').trim()
  const secondary = (cfg.text_secondary ?? '').trim()
  // Icon names come from the curated PAGE_ICON_MAP the page/app pickers offer.
  // Looked up inline (not via a helper) so React can see a plain component
  // reference; an unknown name — an AI naming an icon that doesn't exist —
  // simply renders nothing.
  const Icon = cfg.icon ? PAGE_ICON_MAP[cfg.icon] : null

  if (!body && !secondary) {
    return (
      <p className="text-xs text-muted-foreground italic">Empty text widget</p>
    )
  }

  return (
    <div className={cn('space-y-1.5', alignClass(cfg.align))}>
      {Icon && (
        <Icon
          className={cn('h-5 w-5', cfg.align === 'center' && 'mx-auto', cfg.align === 'right' && 'ml-auto')}
          style={accentStyle(cfg.accent)}
        />
      )}
      {paragraphs(body).map((lines, i) => (
        <p key={i} className={TEXT_VARIANT_CLASS[variant]} style={accentStyle(cfg.accent)}>
          {lines.map((line, j) => (
            <span key={j}>
              {line}
              {j < lines.length - 1 && <br />}
            </span>
          ))}
        </p>
      ))}
      {secondary && (
        <p className={SECONDARY_CLASS[variant]}>{secondary}</p>
      )}
    </div>
  )
}

/** Vertical breathing room around a rule. Static classes — Tailwind can't see
 *  a composed `py-${n}`. */
const DIVIDER_PAD: Record<WidgetPad, string> = {
  none: '', sm: 'py-1', md: 'py-3', lg: 'py-6',
}

export function DividerWidget({ widget }: { widget: WidgetDef }) {
  const cfg = widget.config ?? {}
  const label = (widget.title ?? '').trim()

  return (
    <div className={cn('flex items-center', DIVIDER_PAD[cfg.pad ?? 'sm'])}>
      <span className="flex-1 border-t border-border" />
      {label && (
        <>
          <span className="px-3 text-[11px] uppercase tracking-widest text-muted-foreground">
            {label}
          </span>
          <span className="flex-1 border-t border-border" />
        </>
      )}
    </div>
  )
}

export function SpacerWidget({ widget }: { widget: WidgetDef }) {
  const cfg = widget.config ?? {}
  return <div aria-hidden className={GAP_CLASS[cfg.pad ?? 'md']} />
}

export function ImageWidget({ widget }: { widget: WidgetDef }) {
  const cfg = widget.config ?? {}
  const [failed, setFailed] = useState(false)
  const url = (cfg.image_url ?? '').trim()

  // An expiring signed attachment URL would break for anonymous portal
  // visitors, so this widget takes a plain external URL.
  if (!url || failed) {
    return (
      <div
        className="flex flex-col items-center justify-center gap-2 rounded-md border border-dashed border-border bg-muted/20 text-muted-foreground"
        style={{ height: cfg.image_height ?? 160 }}
      >
        <ImageOff className="h-5 w-5" />
        <span className="text-xs">{url ? 'Image could not be loaded' : 'No image URL set'}</span>
      </div>
    )
  }

  return (
    <div className={cn('flex w-full', justifyClass(cfg.align))}>
      <img
        src={url}
        alt={widget.title || ''}
        onError={() => setFailed(true)}
        className={cn(
          'max-w-full',
          cfg.image_fit === 'cover' ? 'w-full object-cover' : 'object-contain',
          cfg.image_rounded && 'rounded-lg',
        )}
        style={{ height: cfg.image_height ?? undefined }}
      />
    </div>
  )
}
