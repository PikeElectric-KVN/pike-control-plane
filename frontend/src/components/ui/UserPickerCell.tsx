import { useState, useRef } from 'react'
import { createPortal } from 'react-dom'
import { useQuery } from '@tanstack/react-query'
import { usersApi, type UserSearchResult } from '@/api/users'
import { User as UserIcon, X } from 'lucide-react'
import { cn } from '@/utils/cn'

interface UserPickerCellProps {
  orgId: string
  value: string        // stored UUID (may be empty/null)
  /** Called with the final selected userId (or '') when the user confirms a
   *  selection or clears. `member` carries the picked user's name/email so the
   *  caller can live-fill dependent columns (user_name / user_email); it is
   *  undefined on clear / escape. */
  onCommit: (userId: string, member?: UserSearchResult) => void
  autoFocus?: boolean
  className?: string
}

export function UserPickerCell({ orgId, value, onCommit, autoFocus = false, className }: UserPickerCellProps) {
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const containerRef = useRef<HTMLDivElement>(null)

  const { data: results = [] } = useQuery({
    queryKey: ['org-member-search', orgId, query],
    queryFn: () => usersApi.searchOrgMembers(orgId, query),
    enabled: open,
    staleTime: 30_000,
  })

  const select = (member: UserSearchResult) => {
    setOpen(false)
    setQuery('')
    onCommit(member.id, member)
  }

  const clear = (e: React.MouseEvent) => {
    e.stopPropagation()
    onCommit('')
  }

  const rect = open && containerRef.current ? containerRef.current.getBoundingClientRect() : null

  return (
    <div ref={containerRef} className={cn('relative w-full', className)}>
      <div className="flex items-center w-full focus-within:bg-primary/10 focus-within:ring-1 focus-within:ring-inset focus-within:ring-primary">
        <input
          autoFocus={autoFocus}
          value={query}
          onChange={(e) => { setQuery(e.target.value); setOpen(true) }}
          onFocus={() => setOpen(true)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') { setOpen(false); onCommit(value) }
            if (e.key === 'Enter' && results.length > 0) select(results[0])
          }}
          placeholder="Search users…"
          className="flex-1 min-w-0 h-full px-3 py-1.5 text-xs bg-transparent border-0 outline-none text-foreground placeholder:text-muted-foreground/50"
        />
        {value && (
          <button type="button" onMouseDown={clear} className="p-1.5 text-muted-foreground/50 hover:text-foreground shrink-0">
            <X className="h-3 w-3" />
          </button>
        )}
      </div>
      {open && results.length > 0 && rect && createPortal(
        <>
          <div className="fixed inset-0 z-[9998]" onClick={() => setOpen(false)} />
          <div
            className="fixed z-[9999] w-56 rounded-md border border-border bg-surface shadow-lg overflow-hidden"
            style={{ top: rect.bottom + 2, left: rect.left }}
          >
            {results.map((u) => (
              <button
                key={u.id}
                type="button"
                onClick={() => select(u)}
                className="w-full flex items-center gap-2 px-3 py-2 text-xs hover:bg-muted/40 text-left"
              >
                <div className="h-5 w-5 rounded-full bg-accent/20 flex items-center justify-center shrink-0">
                  <UserIcon className="h-3 w-3 text-accent" />
                </div>
                <div className="min-w-0">
                  <p className="truncate text-foreground font-medium">{u.full_name || u.email}</p>
                  {u.full_name && <p className="truncate text-muted-foreground/60">{u.email}</p>}
                </div>
              </button>
            ))}
          </div>
        </>,
        document.body
      )}
    </div>
  )
}

/** Read-only display — resolves stored UUID to user name */
export function UserDisplay({ orgId, userId }: { orgId: string; userId: string }) {
  const { data: user } = useQuery({
    queryKey: ['org-member', orgId, userId],
    queryFn: () => usersApi.getOrgMember(orgId, userId),
    staleTime: 300_000,
    enabled: !!userId && userId.length > 10,
  })

  if (!userId) return <span className="text-muted-foreground/40 italic text-xs">empty</span>

  return (
    <span className="flex items-center gap-1.5 text-xs">
      <div className="h-4 w-4 rounded-full bg-accent/20 flex items-center justify-center shrink-0">
        <UserIcon className="h-2.5 w-2.5 text-accent" />
      </div>
      <span className="truncate">
        {user ? (user.full_name || user.email) : <span className="text-muted-foreground/40 italic">…</span>}
      </span>
    </span>
  )
}
