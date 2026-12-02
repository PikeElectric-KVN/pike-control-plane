import { useState } from 'react'
import { cn } from '@/utils/cn'

// Pretty-prints a JS value as JSON, but replaces long string values with a
// clickable preview so big blobs (base64 images, encoded files, multi-KB logs)
// don't drown the rest of the data. Click the preview to expand that one
// field; click again to collapse. Tracked per JSON-path so collapsed state
// is independent across fields.

const LONG_STR_THRESHOLD = 200
const LONG_STR_PREVIEW = 80

export function CompactJsonView({ value, className }: { value: unknown; className?: string }) {
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set())
  const toggle = (path: string) =>
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(path)) next.delete(path); else next.add(path)
      return next
    })

  return (
    <div className={cn('font-mono text-[11px] leading-relaxed whitespace-pre overflow-auto p-3 text-foreground', className)}>
      {renderJsonNode(value, '$', 0, expanded, toggle)}
    </div>
  )
}

function renderJsonNode(
  value: unknown,
  path: string,
  indent: number,
  expanded: Set<string>,
  toggle: (p: string) => void,
): React.ReactNode {
  const pad = '  '.repeat(indent)
  const childPad = '  '.repeat(indent + 1)

  if (value === null) return <span className="text-muted-foreground">null</span>
  if (typeof value === 'boolean') return <span className="text-amber-400">{String(value)}</span>
  if (typeof value === 'number') return <span className="text-cyan-400">{String(value)}</span>

  if (typeof value === 'string') {
    if (value.length > LONG_STR_THRESHOLD) {
      const isOpen = expanded.has(path)
      if (!isOpen) {
        const preview = value.slice(0, LONG_STR_PREVIEW).replace(/\n/g, '\\n').replace(/\r/g, '\\r')
        return (
          <button
            type="button"
            onClick={() => toggle(path)}
            className="inline text-left rounded px-0.5 hover:bg-accent/15 align-baseline"
            title={`Click to expand · ${value.length.toLocaleString()} chars`}
          >
            <span className="text-emerald-400">{JSON.stringify(preview).replace(/"$/, '…"')}</span>
            <span className="ml-1 text-[10px] text-muted-foreground">▶ {value.length.toLocaleString()} chars</span>
          </button>
        )
      }
      return (
        <>
          <button
            type="button"
            onClick={() => toggle(path)}
            className="text-[10px] text-muted-foreground hover:text-foreground rounded px-0.5 hover:bg-accent/15"
          >
            ▼ {value.length.toLocaleString()} chars (collapse)
          </button>
          <span className="text-emerald-400 break-all whitespace-pre-wrap">{'\n'}{childPad}{JSON.stringify(value)}</span>
        </>
      )
    }
    return <span className="text-emerald-400">{JSON.stringify(value)}</span>
  }

  if (Array.isArray(value)) {
    if (value.length === 0) return <span>[]</span>
    return (
      <>
        {'['}
        {value.map((v, i) => (
          <span key={i}>
            {'\n'}{childPad}{renderJsonNode(v, `${path}[${i}]`, indent + 1, expanded, toggle)}{i < value.length - 1 ? ',' : ''}
          </span>
        ))}
        {'\n'}{pad}{']'}
      </>
    )
  }

  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>)
    if (entries.length === 0) return <span>{'{}'}</span>
    return (
      <>
        {'{'}
        {entries.map(([k, v], i) => (
          <span key={k}>
            {'\n'}{childPad}<span className="text-sky-400">{JSON.stringify(k)}</span>: {renderJsonNode(v, `${path}.${k}`, indent + 1, expanded, toggle)}{i < entries.length - 1 ? ',' : ''}
          </span>
        ))}
        {'\n'}{pad}{'}'}
      </>
    )
  }

  return <span>{String(value)}</span>
}
