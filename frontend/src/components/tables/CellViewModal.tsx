import * as Dialog from '@radix-ui/react-dialog'
import { X, Copy, Check, Save, Pencil } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Button } from '@/components/ui/button'

// Popup that shows a single cell's full content. Use when a table cell is
// truncated with an ellipsis and the user clicks an "expand" affordance —
// the cell stays one line in the row, this modal reveals the rest.
//
// If `onSave` is provided the popup is editable: shows a textarea + Save
// button. Otherwise read-only `<pre>` view with a Copy button.
//
// `value` is rendered as preformatted text (preserves whitespace, wraps long
// lines). For non-string values it's JSON.stringified.

export function CellViewModal({
  open, title, value, onClose, onSave,
}: {
  open: boolean
  title: string
  value: unknown
  onClose: () => void
  /** When provided, the popup becomes editable. Called with the new text on
   *  Save click. Skip for fields that need typed editing (relations, users,
   *  files, lookups) — those have their own pickers in the row. */
  onSave?: (newValue: string) => void
}) {
  const [copied, setCopied] = useState(false)

  const initialText = value == null
    ? ''
    : typeof value === 'string'
      ? value
      : typeof value === 'object'
        ? JSON.stringify(value, null, 2)
        : String(value)

  // Editor state — initialised from the incoming value each time the popup
  // re-opens so the textarea reflects the latest row data.
  const [draft, setDraft] = useState(initialText)
  useEffect(() => {
    if (open) setDraft(initialText)
    // initialText is derived from `value`, which is the stable dep
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, value])

  const dirty = draft !== initialText

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(initialText)
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch {
      /* clipboard unavailable — ignore */
    }
  }

  const handleSave = () => {
    if (!onSave || !dirty) return
    onSave(draft)
    onClose()
  }

  const editable = !!onSave

  return (
    <Dialog.Root open={open} onOpenChange={(o) => !o && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/60 backdrop-blur-sm data-[state=open]:animate-fade-in" />
        <Dialog.Content
          aria-describedby={undefined}
          className="fixed left-1/2 top-1/2 z-50 w-[80vw] max-w-3xl max-h-[80vh] -translate-x-1/2 -translate-y-1/2 rounded-lg border border-border bg-card shadow-xl flex flex-col"
        >
          <div className="flex items-center gap-2 p-3 border-b border-border shrink-0">
            <Dialog.Title className="text-sm font-medium text-foreground truncate flex-1 flex items-center gap-1.5" title={title}>
              {editable && <Pencil className="h-3.5 w-3.5 text-muted-foreground shrink-0" />}
              <span className="truncate">{title}</span>
            </Dialog.Title>
            <Button variant="ghost" size="sm" onClick={handleCopy} disabled={!initialText} title="Copy to clipboard">
              {copied ? <Check className="h-3.5 w-3.5 mr-1 text-emerald-500" /> : <Copy className="h-3.5 w-3.5 mr-1" />}
              {copied ? 'Copied' : 'Copy'}
            </Button>
            {editable && (
              <Button size="sm" onClick={handleSave} disabled={!dirty} title="Save changes">
                <Save className="h-3.5 w-3.5 mr-1" /> Save
              </Button>
            )}
            <Button variant="ghost" size="icon-sm" onClick={onClose}>
              <X className="h-4 w-4" />
            </Button>
          </div>
          <div className="flex-1 min-h-0 overflow-auto p-3">
            {editable ? (
              <textarea
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                    e.preventDefault()
                    handleSave()
                  }
                }}
                placeholder="(empty)"
                className="w-full h-full min-h-[200px] text-xs text-foreground font-mono bg-background border border-border rounded p-2 resize-none focus:outline-none focus:ring-1 focus:ring-primary"
                autoFocus
              />
            ) : initialText ? (
              <pre className="whitespace-pre-wrap break-words text-xs text-foreground font-mono">{initialText}</pre>
            ) : (
              <p className="text-xs text-muted-foreground italic">(empty)</p>
            )}
          </div>
          {editable && (
            <div className="px-3 py-1.5 border-t border-border text-[10px] text-muted-foreground shrink-0">
              Ctrl/⌘+Enter to save · Esc to close
            </div>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
