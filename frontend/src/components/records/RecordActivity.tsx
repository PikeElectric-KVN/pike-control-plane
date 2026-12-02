import { Fragment, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  CornerDownRight, History, MessageSquare, Pencil, Plus, Trash2,
} from 'lucide-react'
import { auditApi } from '@/api/audit'
import { commentsApi } from '@/api/recordComments'
import { useAuthStore } from '@/store/authStore'
import { Skeleton } from '@/components/ui/skeleton'
import { Timeline, TimelineItem, TimelineSeparator, type TimelineTone } from '@/components/ui/timeline'
import { fieldLabel } from '@/utils/formatters'
import { cn } from '@/utils/cn'
import type { Field, RecordComment } from '@/types'
import { CommentComposer } from './CommentComposer'
import { CommentBodyText } from './CommentBodyText'
import { dayLabel, formatFieldValue, timeAgo } from './recordFormat'

/**
 * The record's Activity pane: comments and edit history on one rail, the way
 * Jira shows them, with a `All | Comments | History` filter.
 *
 * Two things this replaces: a flat comment list with a single-line input (no
 * replies, no editing, no mentions) and a history tab that printed
 * `JSON.stringify(before/after)` — so "what changed" meant reading two blobs
 * side by side and diffing them by eye.
 */

type Filter = 'all' | 'comments' | 'history'

type AuditEvent = Record<string, unknown> & { id: string; created_at: string }

type Entry =
  | { kind: 'comment'; at: string; comment: RecordComment; replies: RecordComment[] }
  | { kind: 'audit'; at: string; event: AuditEvent }

// System columns never say anything a person wants to read in a feed.
const HIDDEN_DIFF_KEYS = new Set(['id', 'created_at', 'updated_at', 'created_by', 'updated_by'])

function eventTone(type: string): TimelineTone {
  if (type.includes('CREATED')) return 'success'
  if (type.includes('DELETED')) return 'destructive'
  return 'default'
}

function EventIcon({ type }: { type: string }) {
  if (type.includes('CREATED')) return <Plus className="h-3 w-3" />
  if (type.includes('DELETED')) return <Trash2 className="h-3 w-3" />
  return <Pencil className="h-3 w-3" />
}

function eventLabel(type: string): string {
  if (type.includes('CREATED')) return 'created this record'
  if (type.includes('UPDATED')) return 'updated this record'
  if (type.includes('DELETED')) return 'deleted this record'
  return type.replace(/_/g, ' ').toLowerCase()
}

/** `Status: Open → In Progress`, one row per changed field. */
function fieldDiffs(
  before: Record<string, unknown> | null,
  after: Record<string, unknown> | null,
  fields: Field[],
): { label: string; from: string; to: string }[] {
  if (!before || !after) return []
  const byName = new Map(fields.map((f) => [f.name, f]))
  const keys = new Set([...Object.keys(before), ...Object.keys(after)])
  const out: { label: string; from: string; to: string }[] = []
  for (const key of keys) {
    if (HIDDEN_DIFF_KEYS.has(key)) continue
    const a = before[key]
    const b = after[key]
    if (JSON.stringify(a ?? null) === JSON.stringify(b ?? null)) continue
    const field = byName.get(key)
    out.push({
      label: field ? fieldLabel(field) : key.replace(/_/g, ' '),
      // Unknown fields (dropped since, or not in this table's list) still get a
      // readable value rather than being skipped.
      from: field ? formatFieldValue(a, field) : String(a ?? '—'),
      to: field ? formatFieldValue(b, field) : String(b ?? '—'),
    })
  }
  return out
}

function Avatar({ name, className }: { name: string; className?: string }) {
  return (
    <span className={cn(
      'h-[26px] w-[26px] rounded-full bg-primary/15 text-primary text-[10px] font-bold flex items-center justify-center uppercase shrink-0',
      className,
    )}>
      {(name || '?')[0]}
    </span>
  )
}

function CommentBody({
  comment, orgId, tableId, recordId, indent,
}: {
  comment: RecordComment; orgId: string; tableId: string; recordId: string; indent?: boolean
}) {
  const { user } = useAuthStore()
  const qc = useQueryClient()
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(comment.content)
  const mine = comment.user_id === user?.id

  const invalidate = () => qc.invalidateQueries({ queryKey: ['comments', tableId, recordId] })

  const updateMutation = useMutation({
    mutationFn: (content: string) => commentsApi.update(comment.id, content),
    onSuccess: () => { invalidate(); setEditing(false) },
  })
  const deleteMutation = useMutation({
    mutationFn: () => commentsApi.delete(comment.id),
    onSuccess: invalidate,
  })

  if (editing) {
    return (
      <div className={cn(indent && 'ml-1')}>
        <CommentComposer
          orgId={orgId}
          value={draft}
          onChange={setDraft}
          onSubmit={() => draft.trim() && updateMutation.mutate(draft.trim())}
          onCancel={() => { setDraft(comment.content); setEditing(false) }}
          submitLabel="Save"
          pending={updateMutation.isPending}
          autoFocus
        />
      </div>
    )
  }

  return (
    <div className="group/c rounded-md border border-border bg-muted/20 px-2.5 py-1.5">
      <div className="text-sm text-foreground/90 whitespace-pre-wrap [overflow-wrap:anywhere]">
        <CommentBodyText content={comment.content} />
      </div>
      {mine && (
        <div className="flex gap-2 mt-1 opacity-0 group-hover/c:opacity-100 transition-opacity">
          <button
            type="button"
            onClick={() => { setDraft(comment.content); setEditing(true) }}
            className="text-[10px] text-muted-foreground hover:text-foreground"
          >
            Edit
          </button>
          <button
            type="button"
            onClick={() => deleteMutation.mutate()}
            className="text-[10px] text-muted-foreground hover:text-destructive"
          >
            Delete
          </button>
        </div>
      )}
    </div>
  )
}

export function RecordActivity({
  orgId, tableId, recordId, fields,
}: {
  orgId: string; tableId: string; recordId: string; fields: Field[]
}) {
  const qc = useQueryClient()
  const [filter, setFilter] = useState<Filter>('all')
  const [draft, setDraft] = useState('')
  const [replyTo, setReplyTo] = useState<string | null>(null)
  const [replyDraft, setReplyDraft] = useState('')
  const [openThreads, setOpenThreads] = useState<Set<string>>(new Set())

  const { data: comments = [], isLoading: commentsLoading } = useQuery({
    queryKey: ['comments', tableId, recordId],
    queryFn: () => commentsApi.list(tableId, recordId),
    enabled: !!tableId && !!recordId,
  })

  const { data: audit, isLoading: auditLoading } = useQuery({
    queryKey: ['record-history', recordId],
    queryFn: () => auditApi.list(orgId, { resource_id: recordId, limit: 100 }),
    enabled: !!orgId && !!recordId && filter !== 'comments',
  })

  const createMutation = useMutation({
    mutationFn: ({ content, parentId }: { content: string; parentId?: string | null }) =>
      commentsApi.create(tableId, recordId, content, parentId),
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: ['comments', tableId, recordId] })
      if (created.parent_id) {
        // Posting a reply should leave its thread open, not collapse it back.
        setOpenThreads((prev) => new Set(prev).add(created.parent_id!))
        setReplyDraft('')
        setReplyTo(null)
      } else {
        setDraft('')
      }
    },
  })

  const entries = useMemo<Entry[]>(() => {
    const out: Entry[] = []
    if (filter !== 'history') {
      const replies = new Map<string, RecordComment[]>()
      for (const c of comments) {
        if (!c.parent_id) continue
        const list = replies.get(c.parent_id) ?? []
        list.push(c)
        replies.set(c.parent_id, list)
      }
      for (const c of comments) {
        if (c.parent_id) continue
        out.push({ kind: 'comment', at: c.created_at, comment: c, replies: replies.get(c.id) ?? [] })
      }
    }
    if (filter !== 'comments') {
      for (const ev of (audit?.items ?? []) as AuditEvent[]) {
        out.push({ kind: 'audit', at: String(ev.created_at), event: ev })
      }
    }
    return out.sort((a, b) => new Date(a.at).getTime() - new Date(b.at).getTime())
  }, [comments, audit, filter])

  const loading = (filter !== 'history' && commentsLoading) || (filter !== 'comments' && auditLoading)

  const FILTERS: [Filter, string][] = [['all', 'All'], ['comments', 'Comments'], ['history', 'History']]

  return (
    <div className="flex flex-col h-full">
      {/* Filter */}
      <div className="flex gap-0.5 rounded-md border border-border p-0.5 m-3 mb-0 w-fit bg-muted/30 shrink-0">
        {FILTERS.map(([id, label]) => (
          <button
            key={id}
            type="button"
            onClick={() => setFilter(id)}
            className={cn(
              'px-2.5 py-1 rounded text-xs font-medium transition-colors',
              filter === id ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground',
            )}
          >
            {label}
          </button>
        ))}
      </div>

      {/* Feed */}
      <div className="flex-1 overflow-y-auto px-3 py-3">
        {loading && (
          <div className="space-y-2">{[1, 2, 3].map((i) => <Skeleton key={i} className="h-12" />)}</div>
        )}

        {!loading && entries.length === 0 && (
          <div className="py-8 text-center text-muted-foreground">
            {filter === 'history'
              ? <History className="h-8 w-8 mx-auto mb-2 opacity-25" />
              : <MessageSquare className="h-8 w-8 mx-auto mb-2 opacity-25" />}
            <p className="text-sm">{filter === 'history' ? 'No history yet' : 'Nothing here yet'}</p>
          </div>
        )}

        {!loading && entries.length > 0 && (
          <Timeline>
            {entries.map((entry, i) => {
              const last = i === entries.length - 1
              const showDay = i === 0 || dayLabel(entries[i - 1].at) !== dayLabel(entry.at)

              if (entry.kind === 'audit') {
                const ev = entry.event
                const type = String(ev.event_type ?? '')
                const before = (ev.before_snapshot ?? ev.before ?? null) as Record<string, unknown> | null
                const after = (ev.after_snapshot ?? ev.after ?? null) as Record<string, unknown> | null
                const diffs = fieldDiffs(before, after, fields)
                const actor = String(ev.actor_email ?? ev.actor_id ?? 'System')
                return (
                  <Fragment key={ev.id}>
                    {showDay && <TimelineSeparator label={dayLabel(entry.at)} />}
                    <TimelineItem
                      icon={<EventIcon type={type} />}
                      tone={eventTone(type)}
                      last={last}
                      title={<><span className="font-medium">{actor}</span> {eventLabel(type)}</>}
                      meta={timeAgo(entry.at)}
                    >
                      {diffs.length > 0 && (
                        <ul className="space-y-0.5">
                          {diffs.map((d) => (
                            <li key={d.label} className="text-[11px] text-muted-foreground [overflow-wrap:anywhere]">
                              <span className="text-foreground/80">{d.label}:</span>{' '}
                              <span className="line-through opacity-70">{d.from}</span>
                              {' → '}
                              <span className="text-foreground">{d.to}</span>
                            </li>
                          ))}
                        </ul>
                      )}
                    </TimelineItem>
                  </Fragment>
                )
              }

              const { comment, replies } = entry
              const threadOpen = openThreads.has(comment.id)
              return (
                <Fragment key={comment.id}>
                  {showDay && <TimelineSeparator label={dayLabel(entry.at)} />}
                  <TimelineItem
                    icon={<Avatar name={comment.user_name ?? '?'} className="h-full w-full" />}
                    tone="primary"
                    last={last}
                    title={<span className="font-medium">{comment.user_name ?? 'Unknown'}</span>}
                    meta={
                      <>
                        {timeAgo(comment.created_at)}
                        {comment.edited_at && <span className="ml-1 italic">edited</span>}
                      </>
                    }
                  >
                    <CommentBody comment={comment} orgId={orgId} tableId={tableId} recordId={recordId} />

                    <div className="flex items-center gap-2 mt-1">
                      <button
                        type="button"
                        onClick={() => { setReplyTo(replyTo === comment.id ? null : comment.id); setReplyDraft('') }}
                        className="inline-flex items-center gap-1 text-[10px] text-muted-foreground hover:text-foreground"
                      >
                        <CornerDownRight className="h-3 w-3" /> Reply
                      </button>
                      {replies.length > 0 && (
                        <button
                          type="button"
                          onClick={() => setOpenThreads((prev) => {
                            const next = new Set(prev)
                            if (next.has(comment.id)) next.delete(comment.id)
                            else next.add(comment.id)
                            return next
                          })}
                          className="text-[10px] text-primary hover:underline"
                        >
                          {threadOpen ? 'Hide' : `${replies.length} ${replies.length === 1 ? 'reply' : 'replies'}`}
                        </button>
                      )}
                    </div>

                    {threadOpen && (
                      <div className="mt-2 space-y-2 border-l border-border pl-2.5">
                        {replies.map((r) => (
                          <div key={r.id} className="flex items-start gap-2">
                            <Avatar name={r.user_name ?? '?'} className="h-5 w-5 text-[9px]" />
                            <div className="flex-1 min-w-0">
                              <div className="flex items-baseline gap-2">
                                <span className="text-[11px] font-medium text-foreground">{r.user_name ?? 'Unknown'}</span>
                                <span className="text-[10px] text-muted-foreground">
                                  {timeAgo(r.created_at)}{r.edited_at && <span className="ml-1 italic">edited</span>}
                                </span>
                              </div>
                              <CommentBody comment={r} orgId={orgId} tableId={tableId} recordId={recordId} indent />
                            </div>
                          </div>
                        ))}
                      </div>
                    )}

                    {replyTo === comment.id && (
                      <div className="mt-2">
                        <CommentComposer
                          orgId={orgId}
                          value={replyDraft}
                          onChange={setReplyDraft}
                          onSubmit={() => replyDraft.trim() && createMutation.mutate({ content: replyDraft.trim(), parentId: comment.id })}
                          onCancel={() => { setReplyTo(null); setReplyDraft('') }}
                          placeholder="Reply…"
                          pending={createMutation.isPending}
                          autoFocus
                        />
                      </div>
                    )}
                  </TimelineItem>
                </Fragment>
              )
            })}
          </Timeline>
        )}
      </div>

      {/* Composer — hidden while looking at history only, where it would have
          nothing to attach itself to. */}
      {filter !== 'history' && (
        <div className="border-t border-border px-3 py-2.5 shrink-0">
          <CommentComposer
            orgId={orgId}
            value={draft}
            onChange={setDraft}
            onSubmit={() => draft.trim() && createMutation.mutate({ content: draft.trim() })}
            pending={createMutation.isPending}
          />
        </div>
      )}
    </div>
  )
}
