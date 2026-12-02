import { useQuery } from '@tanstack/react-query'
import { Filter, X } from 'lucide-react'
import { useMemo } from 'react'

import { tablesApi } from '@/api/tables'
import { usersApi } from '@/api/users'
import { WidgetEmpty } from '@/components/dashboards/WidgetEmpty'
import { ColumnFilterControl } from '@/components/tables/ColumnFilterControl'
import { useScopeChain } from '@/components/ui/GlobalFilterPanel'
import { useAllRecordsOfflineAware } from '@/lib/offlineRecords'
import { useCrossFilterControl, useOwnCrossFilter } from '@/pages/dashboards/crossFilterContext'
import type { WidgetDef } from '@/pages/dashboards/DashboardBuilderPage'
import type { ColumnFilter } from '@/types/savedView'
import type { Field } from '@/types/table'
import { cn } from '@/utils/cn'
import { asRenderedField, linkOf } from '@/utils/links'

/**
 * A row of filter controls that narrows the whole page.
 *
 * Every other widget on a dashboard could already be filtered — but only by
 * clicking a chart slice. That works when the page happens to chart the thing
 * you want to filter by and is impossible otherwise, which left a dense page
 * with no way to ask "just the North region" at all.
 *
 * This publishes into the same cross-filter bus a chart click uses
 * (`CrossFilterProvider`), so there is no second filtering mechanism to keep in
 * step: every widget reading the same table narrows, and the selection shows up
 * as a removable chip in `CrossFilterBar` like any other.
 */

/** Field types worth offering when the author didn't name the columns. A closed
 *  set or a date gives a usable control with no typing; free text does not, and
 *  a bar of text boxes is a worse version of the grid's own filter row. */
const AUTO_FILTER_TYPES = ['select', 'multi_select', 'lookup', 'boolean', 'date', 'datetime', 'user']
/** A text column with at most this many distinct values is a pick list (names,
 *  statuses, sites); more than that is free text and keeps the search box. */
const PICK_LIST_MAX = 150
const TEXTISH = new Set(['text', 'string', 'varchar', 'email', 'phone', 'url'])
/** Auto-picked columns only. An explicit `filter_fields` is honoured in full —
 *  the author asked for them. */
const AUTO_FILTER_LIMIT = 4

export function FilterBarWidget({ orgId, widget }: { orgId: string; widget: WidgetDef }) {
  const cfg = widget.config ?? {}
  const tableId = typeof cfg.filter_table_id === 'string' ? cfg.filter_table_id : ''
  // Joined rather than held as an array: `config` is rebuilt on every render,
  // so the array's identity changes even when its contents don't. Field names
  // are identifiers, so a comma can't appear inside one.
  const namedKey = Array.isArray(cfg.filter_fields)
    ? (cfg.filter_fields as unknown[]).map((f) => String(f)).join(',')
    : ''

  const { toggle } = useCrossFilterControl()
  // The bus is the single source of truth for what this bar has selected, not
  // local state: that is what makes removing the chip in CrossFilterBar reset
  // the control rather than leaving it showing a filter no longer applied.
  const own = useOwnCrossFilter(widget.id)
  const active = useMemo<ColumnFilter[]>(() => own?.filters ?? [], [own])

  const { data: table } = useQuery({
    queryKey: ['table', tableId],
    queryFn: () => tablesApi.get(orgId, tableId),
    enabled: !!tableId,
    staleTime: 300_000,
  })

  const scopeChain = useScopeChain(table, orgId)
  // Shares the `['all-records', …]` cache with the charts and boards on this
  // page, so the options cost nothing on a page that already loaded the table.
  const { records } = useAllRecordsOfflineAware(orgId, tableId || undefined, {
    pageSize: 500, scopeChain, enabled: !!tableId,
  })

  /** Options for a column with no lookup bound — the values actually present. */
  const distinctValuesFor = (col: string): string[] => {
    const seen = new Set<string>()
    for (const row of records) {
      const raw = row[col]
      if (raw == null || raw === '') continue
      for (const part of String(raw).split(',')) {
        const v = part.trim()
        if (v) seen.add(v)
      }
      if (seen.size > 200) break  // a free-text column is not a checklist
    }
    return Array.from(seen).sort()
  }

  const fields = useMemo<Field[]>(() => {
    // Link columns (a text column linked to a lookup list, a record link, a
    // user link) are treated as what they link to.
    const all = (table?.fields ?? []).map(asRenderedField)
    if (namedKey) {
      // Keep the author's order, drop names that no longer exist rather than
      // rendering a control bound to a column the table doesn't have.
      return namedKey
        .split(',')
        .map((n) => all.find((f) => f.name === n))
        .filter((f): f is Field => !!f)
    }
    return all
      .filter((f) => !f.is_system && (AUTO_FILTER_TYPES.includes(f.field_type) || !!f.related_table_id))
      .slice(0, AUTO_FILTER_LIMIT)
  }, [table, namedKey])

  // Names for record-link columns: the ids present, labelled by the linked
  // table's title column (one batched request per linked table).
  const linkColumns = useMemo(
    () => fields.filter((f) => linkOf(f)?.kind === 'table').map((f) => ({ name: f.name, tableId: linkOf(f)!.targetId! })),
    [fields],
  )
  const linkIdsKey = linkColumns.map((c) => `${c.name}:${distinctValuesFor(c.name).join('|')}`).join(';')
  const { data: linkLabels = {} } = useQuery({
    queryKey: ['filter-bar-link-labels', widget.id, linkIdsKey],
    queryFn: async () => {
      const out: Record<string, Record<string, string>> = {}
      for (const c of linkColumns) {
        const ids = distinctValuesFor(c.name)
        out[c.name] = ids.length ? await tablesApi.recordLabels(c.tableId, ids) : {}
      }
      return out
    },
    enabled: linkColumns.length > 0 && records.length > 0,
    staleTime: 120_000,
  })
  // Display names for user-link columns (one profile lookup per distinct user).
  const userIds = fields.filter((f) => linkOf(f)?.kind === 'user').flatMap((f) => distinctValuesFor(f.name))
  const userIdsKey = [...new Set(userIds)].sort().join('|')
  const { data: userNames = {} } = useQuery({
    queryKey: ['filter-bar-user-names', orgId, userIdsKey],
    queryFn: async () => {
      const out: Record<string, string> = {}
      await Promise.all(userIdsKey.split('|').filter(Boolean).map(async (id) => {
        try {
          const u = await usersApi.getOrgMember(orgId, id)
          out[id] = u.full_name || u.email || id
        } catch { /* not resolvable — the id is shown */ }
      }))
      return out
    },
    enabled: !!userIdsKey,
    staleTime: 300_000,
  })

  /** Replace this bar's whole selection. `toggle` clears a source when handed
   *  the identical conditions or an empty list, which is exactly the behaviour
   *  wanted for clearing the last control. */
  const publish = (next: ColumnFilter[]) =>
    toggle({ sourceWidgetId: widget.id, tableId, filters: next })

  const setFilter = (col: string, next: ColumnFilter | null) => {
    const rest = active.filter((f) => f.col !== col)
    publish(next ? [...rest, next] : rest)
  }

  if (!tableId) {
    return (
      <WidgetEmpty
        icon={Filter}
        message="Filter bar not configured"
        hint="Point it at a table — the same table the widgets on this page read."
      />
    )
  }
  if (!fields.length) {
    return (
      <WidgetEmpty
        icon={Filter}
        message="Nothing to filter by"
        hint="Name the columns in `filter_fields`, or add a select, date or lookup field to the table."
      />
    )
  }

  return (
    <div className="flex flex-wrap items-end gap-2">
      <Filter className="h-3.5 w-3.5 mb-1.5 shrink-0 text-muted-foreground" />
      {fields.map((field) => {
        // Option source, in order: the lookup list a column links to; the
        // linked records' names for a record link; the values present for a
        // user column or a short text column (a pick list instead of a box).
        const link = linkOf(field)
        const lookupId = link?.kind === 'lookup' ? link.targetId : null
        const values = lookupId ? [] : distinctValuesFor(field.name)
        const pickable = !lookupId && values.length > 0 && (
          link?.kind === 'table' || link?.kind === 'user'
          || (TEXTISH.has(field.field_type) && values.length <= PICK_LIST_MAX)
        )
        const controlType = lookupId ? 'lookup' : pickable ? 'select' : field.field_type
        return (
          <div key={field.id} className="min-w-[130px] max-w-[220px] flex-1 space-y-1">
            <label className="block text-[10px] uppercase tracking-wide text-muted-foreground truncate">
              {field.label || field.name}
            </label>
            <ColumnFilterControl
              column={field.name}
              fieldType={controlType}
              label={field.label || field.name}
              lookupId={lookupId}
              distinctValues={lookupId ? undefined : values}
              optionLabels={link?.kind === 'table' ? linkLabels[field.name] : link?.kind === 'user' ? userNames : undefined}
              value={active.find((f) => f.col === field.name) ?? null}
              onChange={(next) => setFilter(field.name, next)}
            />
          </div>
        )
      })}
      <button
        type="button"
        onClick={() => publish([])}
        disabled={!active.length}
        className={cn(
          'mb-0.5 inline-flex h-6 shrink-0 items-center gap-1 rounded border px-2 text-[11px] transition-colors',
          active.length
            ? 'border-border text-muted-foreground hover:bg-muted/50 hover:text-foreground'
            : 'border-transparent text-transparent pointer-events-none',
        )}
      >
        <X className="h-3 w-3" />
        Clear
      </button>
    </div>
  )
}
