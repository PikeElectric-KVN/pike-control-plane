import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Paperclip, Send, X } from 'lucide-react'
import { orgsApi } from '@/api/orgs'
import { Button } from '@/components/ui/button'
import { useAttachmentAppId } from '@/components/tables/AttachmentContext'
import { uploadAttachment } from '@/components/tables/useFileUpload'
import { isImageSrc } from '@/components/tables/fileAttachmentUtils'
import { attachmentToken, mentionToken } from './commentTokens'
import { cn } from '@/utils/cn'

/** Caret-anchored `@query` — no spaces, so a mention never swallows a sentence. */
const MENTION_QUERY_RE = /@([^\s@]{0,24})$/

/**
 * The conversation composer: multi-line and auto-growing, ⌘/Ctrl+Enter to post,
 * `@` to mention a member, drag a file onto it to attach.
 *
 * Used for new comments, replies and edits — the three differ only in their
 * label and initial value, so they share one implementation rather than three
 * near-identical textareas.
 */
export function CommentComposer({
  orgId,
  value,
  onChange,
  onSubmit,
  onCancel,
  placeholder = 'Add a comment…',
  submitLabel,
  pending,
  autoFocus,
}: {
  orgId: string
  value: string
  onChange: (v: string) => void
  onSubmit: () => void
  onCancel?: () => void
  placeholder?: string
  submitLabel?: string
  pending?: boolean
  autoFocus?: boolean
}) {
  const appId = useAttachmentAppId()
  const taRef = useRef<HTMLTextAreaElement>(null)
  const [query, setQuery] = useState<string | null>(null)
  const [highlight, setHighlight] = useState(0)
  const [dragging, setDragging] = useState(false)
  const [uploading, setUploading] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)

  const { data: members = [] } = useQuery({
    queryKey: ['org-members-search', orgId, query],
    queryFn: () => orgsApi.searchMembers(orgId, query ?? ''),
    enabled: query !== null && !!orgId,
    staleTime: 60_000,
  })
  const suggestions = members.slice(0, 6)
  const menuOpen = query !== null && suggestions.length > 0

  // Auto-grow: reset then match the content, capped so a long comment scrolls
  // instead of pushing the post button off-screen.
  useEffect(() => {
    const ta = taRef.current
    if (!ta) return
    ta.style.height = 'auto'
    ta.style.height = `${Math.min(ta.scrollHeight, 200)}px`
  }, [value])

  function handleChange(v: string) {
    onChange(v)
    const caret = taRef.current?.selectionStart ?? v.length
    const m = MENTION_QUERY_RE.exec(v.slice(0, caret))
    setQuery(m ? m[1] : null)
    // Every keystroke re-runs the member search, so the highlight goes back to
    // the top with it — otherwise row 4 of the old list stays selected.
    setHighlight(0)
  }

  function applyMention(user: { id: string; full_name: string; email: string }) {
    const ta = taRef.current
    const caret = ta?.selectionStart ?? value.length
    const before = value.slice(0, caret)
    const m = MENTION_QUERY_RE.exec(before)
    if (!m) return
    const name = user.full_name || user.email
    const next = `${before.slice(0, m.index)}${mentionToken(name, user.id)} ${value.slice(caret)}`
    onChange(next)
    setQuery(null)
    requestAnimationFrame(() => {
      const pos = m.index + mentionToken(name, user.id).length + 1
      ta?.focus()
      ta?.setSelectionRange(pos, pos)
    })
  }

  async function attach(files: FileList | File[]) {
    const list = Array.from(files)
    if (!list.length) return
    setUploading(true)
    try {
      let next = value
      for (const file of list) {
        const ref = await uploadAttachment(file, 'file', { appId, useBlob: !!appId })
        const token = attachmentToken(file.name, ref, isImageSrc(ref))
        next = next ? `${next.replace(/\s*$/, '')}\n${token}` : token
      }
      onChange(next)
    } catch (err) {
      alert((err as Error).message || 'Upload failed.')
    } finally {
      setUploading(false)
    }
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (menuOpen) {
      if (e.key === 'ArrowDown') { e.preventDefault(); setHighlight((h) => (h + 1) % suggestions.length); return }
      if (e.key === 'ArrowUp') { e.preventDefault(); setHighlight((h) => (h - 1 + suggestions.length) % suggestions.length); return }
      if (e.key === 'Enter' || e.key === 'Tab') { e.preventDefault(); applyMention(suggestions[highlight]); return }
      if (e.key === 'Escape') { e.preventDefault(); setQuery(null); return }
    }
    // ⌘/Ctrl+Enter posts; a bare Enter is a newline, because a comment worth
    // threading is usually more than one line.
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
      e.preventDefault()
      if (value.trim()) onSubmit()
      return
    }
    if (e.key === 'Escape' && onCancel) { e.preventDefault(); onCancel() }
  }

  return (
    <div className="relative">
      {menuOpen && (
        <div className="absolute bottom-full mb-1 left-0 right-0 z-20 rounded-md border border-border bg-popover shadow-md overflow-hidden">
          {suggestions.map((u, i) => (
            <button
              key={u.id}
              type="button"
              onMouseDown={(e) => { e.preventDefault(); applyMention(u) }}
              onMouseEnter={() => setHighlight(i)}
              className={cn(
                'w-full flex items-center gap-2 px-2.5 py-1.5 text-left text-xs',
                i === highlight ? 'bg-muted text-foreground' : 'text-muted-foreground',
              )}
            >
              <span className="h-5 w-5 rounded-full bg-primary/20 text-primary text-[9px] font-bold flex items-center justify-center uppercase shrink-0">
                {(u.full_name || u.email)[0]}
              </span>
              <span className="truncate">{u.full_name || u.email}</span>
            </button>
          ))}
        </div>
      )}

      <div
        onDragOver={(e) => { e.preventDefault(); setDragging(true) }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => { e.preventDefault(); setDragging(false); void attach(e.dataTransfer.files) }}
        className={cn(
          'rounded-md border bg-muted/30 transition-colors',
          dragging ? 'border-primary bg-primary/5' : 'border-transparent',
        )}
      >
        <textarea
          ref={taRef}
          value={value}
          autoFocus={autoFocus}
          onChange={(e) => handleChange(e.target.value)}
          onKeyDown={handleKeyDown}
          onPaste={(e) => {
            const files = Array.from(e.clipboardData.files)
            if (files.length) { e.preventDefault(); void attach(files) }
          }}
          rows={1}
          placeholder={placeholder}
          className="w-full resize-none bg-transparent px-3 py-2 text-sm outline-none text-foreground placeholder:text-muted-foreground"
        />
        <div className="flex items-center gap-1 px-2 pb-1.5">
          <button
            type="button"
            onClick={() => fileRef.current?.click()}
            title="Attach a file"
            className="text-muted-foreground hover:text-foreground p-1 rounded transition-colors"
          >
            <Paperclip className="h-3.5 w-3.5" />
          </button>
          <span className="text-[10px] text-muted-foreground">
            {uploading ? 'Uploading…' : '@ to mention · ⌘⏎ to post'}
          </span>
          <span className="ml-auto flex items-center gap-1">
            {onCancel && (
              <Button type="button" size="icon-sm" variant="ghost" onClick={onCancel} title="Cancel">
                <X className="h-3.5 w-3.5" />
              </Button>
            )}
            <Button
              type="button"
              size={submitLabel ? 'sm' : 'icon-sm'}
              onClick={onSubmit}
              disabled={!value.trim() || pending || uploading}
              title="Post"
            >
              {submitLabel ?? <Send className="h-3.5 w-3.5" />}
            </Button>
          </span>
        </div>
        <input
          ref={fileRef}
          type="file"
          multiple
          className="sr-only"
          onChange={(e) => { const f = e.target.files; e.target.value = ''; if (f) void attach(f) }}
        />
      </div>
    </div>
  )
}
