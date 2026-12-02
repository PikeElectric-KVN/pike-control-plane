/**
 * Markdown-style text rendered as React elements — never
 * `dangerouslySetInnerHTML` — so text an AI wrote can't inject markup.
 *
 * Supports what pages and chat answers actually use: paragraphs, `#`–`###`
 * headings, `-`/`*`/`•` bullets, `1.` numbered lists, fenced ``` code blocks,
 * and the inline marks `**bold**`, `*italic*`, `` `code` `` and
 * `[text](https://…)`. Anything else is shown as written.
 */
import { useMemo, type ReactNode } from 'react'
import { cn } from '@/utils/cn'

/** Inline marks inside one line. Only http(s) links can match, so a
 *  `javascript:` URL never reaches an href. */
function renderInlineMarkup(text: string, keyPrefix: string): ReactNode[] {
  const out: ReactNode[] = []
  const pattern = /\*\*(.+?)\*\*|\*(.+?)\*|`(.+?)`|\[(.+?)\]\((https?:\/\/[^\s)]+)\)/g
  let last = 0
  let m: RegExpExecArray | null
  let i = 0
  while ((m = pattern.exec(text)) !== null) {
    if (m.index > last) out.push(text.slice(last, m.index))
    const key = `${keyPrefix}-${i++}`
    if (m[1]) out.push(<strong key={key} className="font-semibold text-foreground">{m[1]}</strong>)
    else if (m[2]) out.push(<em key={key}>{m[2]}</em>)
    else if (m[3]) out.push(<code key={key} className="rounded bg-muted px-1 py-0.5 text-[0.85em]">{m[3]}</code>)
    else if (m[4]) out.push(
      // External by default: a page can live in an iframe.
      <a key={key} href={m[5]} target="_blank" rel="noopener noreferrer" className="text-primary underline underline-offset-2">{m[4]}</a>,
    )
    last = m.index + m[0].length
  }
  if (last < text.length) out.push(text.slice(last))
  return out
}

type Block =
  | { kind: 'h1' | 'h2' | 'h3'; text: string }
  | { kind: 'p'; lines: string[] }
  | { kind: 'ul' | 'ol'; items: string[]; start: number }
  | { kind: 'code'; text: string }

function parseMarkdownBlocks(source: string, paragraphPerLine = false): Block[] {
  const lines = source.replace(/\r\n/g, '\n').split('\n')
  const out: Block[] = []
  let code: string[] | null = null
  for (const raw of lines) {
    if (/^\s*```/.test(raw)) {
      if (code) { out.push({ kind: 'code', text: code.join('\n') }); code = null }
      else code = []
      continue
    }
    if (code) { code.push(raw); continue }
    const line = raw.trimEnd()
    const prev = out[out.length - 1]
    const bullet = /^\s*[-*•]\s+(.*)$/.exec(line)
    const numbered = /^\s*(\d+)[.)]\s+(.*)$/.exec(line)
    const heading = /^(#{1,3})\s+(.*)$/.exec(line)
    if (bullet) {
      if (prev?.kind === 'ul') prev.items.push(bullet[1])
      else out.push({ kind: 'ul', items: [bullet[1]], start: 1 })
    } else if (numbered) {
      if (prev?.kind === 'ol') prev.items.push(numbered[2])
      else out.push({ kind: 'ol', items: [numbered[2]], start: Number(numbered[1]) || 1 })
    } else if (heading) {
      out.push({ kind: (['h1', 'h2', 'h3'] as const)[heading[1].length - 1], text: heading[2] })
    } else if (line.trim() === '') {
      out.push({ kind: 'p', lines: [] }) // paragraph break marker, dropped below
    } else if (!paragraphPerLine && prev?.kind === 'p' && prev.lines.length) {
      prev.lines.push(line)
    } else {
      out.push({ kind: 'p', lines: [line] })
    }
  }
  if (code) out.push({ kind: 'code', text: code.join('\n') }) // unclosed fence
  return out.filter((b) => b.kind !== 'p' || b.lines.length > 0)
}

export function MarkdownText({
  text,
  className,
  paragraphPerLine = false,
}: {
  text: string
  className?: string
  /** Each source line becomes its own paragraph (the page Rich Text widget's
   *  long-standing behaviour); otherwise consecutive lines form one paragraph
   *  with line breaks, as chat answers expect. */
  paragraphPerLine?: boolean
}) {
  const blocks = useMemo(() => parseMarkdownBlocks(text, paragraphPerLine), [text, paragraphPerLine])
  return (
    <div className={cn('flex flex-col gap-2 break-words', className)}>
      {blocks.map((b, i) => {
        const k = `b${i}`
        switch (b.kind) {
          case 'h1': return <h3 key={i} className="text-base font-semibold text-foreground">{renderInlineMarkup(b.text, k)}</h3>
          case 'h2': return <h4 key={i} className="text-sm font-semibold text-foreground">{renderInlineMarkup(b.text, k)}</h4>
          case 'h3': return <h5 key={i} className="text-sm font-medium text-foreground">{renderInlineMarkup(b.text, k)}</h5>
          case 'ul':
            return (
              <ul key={i} className="ml-4 list-disc space-y-1">
                {b.items.map((l, j) => <li key={j}>{renderInlineMarkup(l, `${k}-${j}`)}</li>)}
              </ul>
            )
          case 'ol':
            return (
              <ol key={i} start={b.start} className="ml-5 list-decimal space-y-1">
                {b.items.map((l, j) => <li key={j}>{renderInlineMarkup(l, `${k}-${j}`)}</li>)}
              </ol>
            )
          case 'code':
            return (
              <pre key={i} className="overflow-x-auto rounded-md bg-muted px-3 py-2 font-mono text-xs text-foreground">
                <code>{b.text}</code>
              </pre>
            )
          default:
            return (
              <p key={i}>
                {b.lines.map((l, j) => (
                  <span key={j}>{j > 0 && <br />}{renderInlineMarkup(l, `${k}-${j}`)}</span>
                ))}
              </p>
            )
        }
      })}
    </div>
  )
}
