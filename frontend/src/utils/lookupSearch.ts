import type { ReportColumnOverride } from '@/pages/reports/reportEditShared'
import type { ColumnOverride } from '@/api/dataGrids'

type LookupOption = { value: unknown; label: string; extras?: Record<string, unknown> }

/**
 * Given column overrides (from a report or grid), a map of resolved lookup
 * options (keyed by lookup_id), and a search term, return the stored `value`s
 * whose display label (or any mapped visible source column) contains the term.
 *
 * The result is passed to the backend as `lookup_matches` so a full-dataset
 * search can match rows by label even across pages.
 */
export function computeLookupMatches(
  columnOverrides: Record<string, ReportColumnOverride | ColumnOverride>,
  resolvedLookups: Record<string, LookupOption[]>,
  search: string,
): Array<{ col: string; values: string[] }> {
  if (!search.trim()) return []
  const term = search.trim().toLowerCase()
  const result: Array<{ col: string; values: string[] }> = []

  for (const [col, ov] of Object.entries(columnOverrides)) {
    if (ov.field_type_override !== 'lookup' || !ov.lookup_id) continue
    const options = resolvedLookups[ov.lookup_id] ?? []
    if (!options.length) continue

    const matchingValues: string[] = []
    for (const opt of options) {
      let matches = opt.label.toLowerCase().includes(term)
      if (!matches) {
        // Also check mapped source columns that are visible
        const map = (ov as ReportColumnOverride).lookup_field_map ?? (ov as ColumnOverride).lookup_field_map ?? []
        for (const { source, hidden } of map) {
          if (hidden || !source || source === 'value') continue
          const v = source === 'label' ? opt.label : (opt.extras?.[source] != null ? String(opt.extras[source]) : null)
          if (v && v.toLowerCase().includes(term)) { matches = true; break }
        }
      }
      if (matches) matchingValues.push(String(opt.value))
    }
    if (matchingValues.length) result.push({ col, values: matchingValues })
  }

  return result
}
