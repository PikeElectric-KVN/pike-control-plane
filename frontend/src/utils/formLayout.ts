/**
 * Form presentation shared by the page form widget (record pages) and the
 * standalone form entry page: readable field labels, and where a form's
 * related grids go.
 */
import type { DataGridAttachment, Form } from '@/types/form'
import { humanizeColumnName } from '@/utils/cellDisplay'

/** A form field's label: the form's own label, else the column's label, else
 *  the column name made readable ("yard_name" → "Yard Name"). Falling back to
 *  the raw column name is how forms came to read `requested_by_name`. */
export function fieldLabel(
  ff: { label?: string | null; field_id: string },
  tableField?: { name?: string | null; label?: string | null } | null,
): string {
  const own = (ff.label ?? '').trim()
  if (own) return own
  const col = (tableField?.label ?? '').trim()
  if (col) return col
  return tableField?.name ? humanizeColumnName(tableField.name) : ff.field_id
}

export interface RelatedLayout {
  /** Related grids render in their own area below the form's fields. */
  below: boolean
  /** Tab indexes that hold fields — the only tabs shown above, in the header. */
  fieldTabs: number[]
  /** Grids for the area below, in tab order (then authoring order). */
  related: DataGridAttachment[]
}

/** Where a form's related grids go.
 *
 * A record page is a form whose extra tabs hold only grids (what
 * `create_record_page` builds: Details on tab 0, one tab per child). Showing
 * those as top tabs hid the lines behind a second click, so by default
 * grid-only tabs — and grids on no tab — move below the fields: one grid as a
 * section, several behind a small tab strip under the header. Grids attached
 * to a tab that also has fields stay with those fields. `layout_config.related
 * = 'tabs'` keeps the old behaviour. */
export function relatedLayout(
  form: Pick<Form, 'steps_config' | 'layout_config'> | null | undefined,
  fields: { step_number?: number | null }[],
  attachments: DataGridAttachment[],
): RelatedLayout {
  const tabs = form?.steps_config ?? []
  const fieldTabs = tabs.length
    ? tabs.map((_, idx) => idx).filter((idx) => fields.some((f) => (f.step_number ?? 0) === idx))
    : []
  const none: RelatedLayout = { below: false, fieldTabs: tabs.map((_, idx) => idx), related: [] }
  if (!attachments.length || form?.layout_config?.related === 'tabs') return none

  const isRelated = (a: DataGridAttachment) =>
    !tabs.length || a.tab_index == null || !fieldTabs.includes(a.tab_index)
  const related = attachments
    .map((a, order) => ({ a, order }))
    .filter(({ a }) => isRelated(a))
    .sort((x, y) => ((x.a.tab_index ?? -1) - (y.a.tab_index ?? -1)) || (x.order - y.order))
    .map(({ a }) => a)
  if (!related.length) return none
  return { below: true, fieldTabs, related }
}
