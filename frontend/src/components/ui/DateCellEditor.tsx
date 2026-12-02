import { useRef, useState } from 'react'
import * as PopoverPrimitive from '@radix-ui/react-popover'
import { Calendar, ChevronLeft, ChevronRight } from 'lucide-react'
import { format } from 'date-fns'
import { parseDateText, parseDateTimeText, toEditDate } from '@/utils/dateParse'
import { cn } from '@/utils/cn'

const DAYS = ['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa']
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December']

function buildCalendarDays(year: number, month: number): Date[] {
  const first = new Date(year, month, 1)
  const last = new Date(year, month + 1, 0)
  const days: Date[] = []
  // Leading days from previous month
  for (let i = 0; i < first.getDay(); i++) {
    days.push(new Date(year, month, -first.getDay() + i + 1))
  }
  // Days in month
  for (let d = 1; d <= last.getDate(); d++) days.push(new Date(year, month, d))
  // Trailing days to fill 6 rows
  const remaining = 42 - days.length
  for (let i = 1; i <= remaining; i++) days.push(new Date(year, month + 1, i))
  return days
}

function isSameDay(a: Date, b: Date): boolean {
  return a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
}

function MonthGrid({ selected, onPick }: { selected: Date | null; onPick: (day: Date) => void }) {
  const today = new Date()
  const base = selected ?? today
  const [year, setYear] = useState(base.getFullYear())
  const [month, setMonth] = useState(base.getMonth())
  const days = buildCalendarDays(year, month)

  const step = (dir: 1 | -1) => {
    const next = new Date(year, month + dir, 1)
    setYear(next.getFullYear())
    setMonth(next.getMonth())
  }

  return (
    <div className="w-56 select-none">
      <div className="flex items-center justify-between mb-1">
        <button
          type="button"
          onClick={() => step(-1)}
          className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
          title="Previous month"
        >
          <ChevronLeft className="h-3.5 w-3.5" />
        </button>
        <span className="text-xs font-medium text-foreground">{MONTHS[month]} {year}</span>
        <button
          type="button"
          onClick={() => step(1)}
          className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
          title="Next month"
        >
          <ChevronRight className="h-3.5 w-3.5" />
        </button>
      </div>
      <div className="grid grid-cols-7 text-center">
        {DAYS.map((d) => (
          <span key={d} className="text-[10px] text-muted-foreground py-0.5">{d}</span>
        ))}
        {days.map((day, i) => {
          const inMonth = day.getMonth() === month
          const isToday = isSameDay(day, today)
          const isSelected = !!selected && isSameDay(day, selected)
          return (
            <button
              key={i}
              type="button"
              onClick={() => onPick(day)}
              className={cn(
                'h-7 w-7 mx-auto flex items-center justify-center rounded text-xs transition-colors',
                'hover:bg-accent hover:text-accent-foreground',
                !inMonth && 'text-muted-foreground/40',
                isToday && !isSelected && 'ring-1 ring-inset ring-primary/50',
                isSelected && 'bg-primary text-primary-foreground hover:bg-primary hover:text-primary-foreground',
              )}
            >
              {day.getDate()}
            </button>
          )
        })}
      </div>
      <div className="flex justify-center border-t border-border mt-1 pt-1">
        <button
          type="button"
          onClick={() => onPick(new Date(today.getFullYear(), today.getMonth(), today.getDate()))}
          className="text-[11px] text-primary hover:underline"
        >
          Today
        </button>
      </div>
    </div>
  )
}

/** Inline-grid editor for date / datetime cells: a typeable text input plus a
 *  calendar popover. All parsing is LOCAL (see utils/dateParse.ts) — the value
 *  prop is the parent's raw draft text and normalisation to the stored ISO
 *  shape happens in the parent's commit path. */
export function DateCellEditor({ mode, value, onChange, onCommit, onCancel, onTab }: {
  mode: 'date' | 'datetime'
  /** The parent-owned draft text (the input is fully controlled). */
  value: string
  onChange: (text: string) => void
  /** Commit the draft. `commitValue`, when provided, is a just-picked text
   *  that hasn't round-tripped through parent state yet — the parent must
   *  prefer it over its own (stale-in-this-tick) draft. */
  onCommit: (commitValue?: string) => void
  onCancel: () => void
  onTab: (dir: 1 | -1) => void
}) {
  const [open, setOpen] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)
  // Blur guards: Tab hands control to the parent's cell-move (which commits
  // itself), and mousedown on the calendar button must not commit-and-close
  // the editor before the popover can open.
  const suppressBlurRef = useRef(false)
  const interactingRef = useRef(false)

  const parseText = mode === 'date' ? parseDateText : parseDateTimeText
  const trimmed = value.trim()
  const parsed = trimmed ? parseText(trimmed) : null
  const invalid = trimmed !== '' && !parsed

  const handleOpenChange = (o: boolean) => {
    setOpen(o)
    // Dismissing the calendar (outside click / Escape / trigger) returns focus
    // to the input so typing can continue. Harmless when the editor is
    // unmounting after a date-mode pick (the ref is already null).
    if (!o) setTimeout(() => inputRef.current?.focus(), 0)
  }

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') {
      e.preventDefault()
      if (!invalid) onCommit()
    } else if (e.key === 'Escape') {
      // With the calendar open, Escape only closes the calendar (Radix's
      // document-level listener already did); keep the editor alive.
      if (open) return
      onCancel()
    } else if (e.key === 'Tab') {
      e.preventDefault()
      suppressBlurRef.current = true
      onTab(e.shiftKey ? -1 : 1)
    } else if (e.altKey && e.key === 'ArrowDown') {
      e.preventDefault()
      setOpen(true)
    }
  }

  const handleBlur = () => {
    if (suppressBlurRef.current || interactingRef.current || open) return
    if (invalid) onCancel()
    else onCommit()
  }

  const pickDay = (day: Date) => {
    if (mode === 'date') {
      const text = toEditDate(day)
      onChange(text)
      setOpen(false)
      onCommit(text)
      return
    }
    // datetime: replace the date part only, keep any typed time, keep editing.
    const current = trimmed ? parseDateTimeText(trimmed) : null
    const time = current ? format(current, 'HH:mm') : ''
    onChange(time && time !== '00:00' ? `${toEditDate(day)} ${time}` : toEditDate(day))
    setOpen(false)
    setTimeout(() => inputRef.current?.focus(), 0)
  }

  return (
    <div className="flex items-center gap-0.5 w-full">
      <input
        ref={inputRef}
        autoFocus
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onBlur={handleBlur}
        onKeyDown={handleKeyDown}
        placeholder={mode === 'date' ? 'MM-DD-YYYY' : 'MM-DD-YYYY HH:MM'}
        title={invalid
          ? (mode === 'date'
            ? 'Not a recognised date — try 03-05-2026, 3/5/2026, or Mar 5, 2026'
            : 'Not a recognised date/time — try 03-05-2026 14:30 or 3/5/2026 2:30 pm')
          : undefined}
        className={cn(
          'h-6 w-full min-w-0 bg-background border rounded px-1 text-xs text-foreground focus:outline-none',
          invalid ? 'border-destructive' : 'border-primary/50',
        )}
      />
      <PopoverPrimitive.Root open={open} onOpenChange={handleOpenChange} modal={false}>
        <PopoverPrimitive.Trigger asChild>
          <button
            type="button"
            tabIndex={-1}
            onMouseDown={(e) => {
              // Keep focus in the input so the editor's blur-commit doesn't
              // fire while the popover is opening.
              e.preventDefault()
              interactingRef.current = true
              setTimeout(() => { interactingRef.current = false }, 0)
            }}
            className="p-0.5 rounded text-foreground hover:bg-muted/50 shrink-0 transition-colors"
            title="Open calendar (Alt+↓)"
          >
            <Calendar className="h-3.5 w-3.5" />
          </button>
        </PopoverPrimitive.Trigger>
        <PopoverPrimitive.Portal>
          <PopoverPrimitive.Content
            align="end"
            sideOffset={4}
            collisionPadding={8}
            onOpenAutoFocus={(e) => e.preventDefault()}
            // Keys inside the calendar must not reach the grid cell's handlers
            // (Escape would cancel the whole edit).
            onKeyDown={(e) => e.stopPropagation()}
            className="z-50 rounded-md border border-border bg-popover text-popover-foreground shadow-md p-2"
          >
            <MonthGrid selected={parsed} onPick={pickDay} />
          </PopoverPrimitive.Content>
        </PopoverPrimitive.Portal>
      </PopoverPrimitive.Root>
    </div>
  )
}
