import { useEffect, useState } from 'react'
import { cn } from '@/utils/cn'

// Ordered in pairs for a 2-column grid (warm left, cool right):
export const FULL_PALETTE = [
  '#F54400', '#7FE2EA',
  '#F69100', '#5E9DFF',
  '#F9C301', '#A874CB',
  '#ACD62A', '#EF7BB1',
  '#3CC151', '#6791A8',
]

export const PALE_PALETTE = [
  '#F8A897', '#AFF5F1',
  '#F9BE66', '#ABCDFF',
  '#FCE069', '#D0ADE1',
  '#D0E680', '#F7B5D4',
  '#96E2AB', '#DADADA',
]

export const COLOR_PALETTE = FULL_PALETTE.flatMap((full, i) => [full, PALE_PALETTE[i]])

export const MAX_COLOR_VALUES = PALE_PALETTE.length

export function defaultColorForIndex(i: number): string {
  return PALE_PALETTE[i % MAX_COLOR_VALUES]
}

interface ColorSwatchPickerProps {
  value: string
  onChange: (color: string) => void
}

export function ColorSwatchPicker({ value, onChange }: ColorSwatchPickerProps) {
  const [open, setOpen] = useState(false)
  const [hexInput, setHexInput] = useState(value)

  useEffect(() => { setHexInput(value) }, [value])

  function handleHexChange(raw: string) {
    setHexInput(raw)
    const normalized = raw.startsWith('#') ? raw : `#${raw}`
    if (/^#[0-9A-Fa-f]{6}$/.test(normalized)) {
      onChange(normalized)
    }
  }

  return (
    <div className="relative">
      {open && (
        <div className="fixed inset-0 z-[9]" onClick={() => setOpen(false)} />
      )}
      <button
        type="button"
        title="Change color"
        onClick={() => setOpen((o) => !o)}
        style={{ backgroundColor: value }}
        className="h-5 w-5 rounded shrink-0 ring-1 ring-border/60 hover:scale-110 transition-transform"
      />
      {open && (
        <div className="absolute left-0 top-full mt-1 p-2 rounded-lg border border-border bg-popover shadow-md z-10 min-w-[140px]">
          <div className="grid grid-cols-2 gap-2">
            {FULL_PALETTE.map((full, idx) => {
              const pale = PALE_PALETTE[idx]
              return (
                <div key={idx} className="flex">
                  {[full, pale].map((swatch, si) => (
                    <button
                      key={swatch}
                      type="button"
                      title={swatch}
                      onClick={() => { onChange(swatch); setOpen(false) }}
                      style={{ backgroundColor: swatch }}
                      className={cn(
                        'h-7 w-7 transition-transform hover:scale-110',
                        si === 0 ? 'rounded-l border border-r-0' : 'rounded-r border border-l-0',
                        value === swatch
                          ? 'ring-2 ring-foreground/60 border-foreground/20'
                          : 'border-border/50',
                      )}
                    />
                  ))}
                </div>
              )
            })}
          </div>
          <div className="mt-2 flex items-center gap-1.5">
            <div className="h-5 w-5 rounded shrink-0 ring-1 ring-border/60" style={{ backgroundColor: value }} />
            <input
              type="text"
              value={hexInput}
              onChange={(e) => handleHexChange(e.target.value)}
              className="w-full rounded border border-border bg-background px-1.5 py-0.5 text-xs font-mono text-foreground focus:outline-none focus:ring-1 focus:ring-ring"
              placeholder="#000000"
              spellCheck={false}
            />
          </div>
        </div>
      )}
    </div>
  )
}
