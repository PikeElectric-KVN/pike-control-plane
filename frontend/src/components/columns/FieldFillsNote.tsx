/**
 * Shown in the grid / form builders next to a link column: what the FIELD
 * fills when this column is picked. Fills live on the field (table schema →
 * Edit field → Link) so they apply in every grid, form and app — builders no
 * longer configure their own copies.
 */
import { Link2 } from 'lucide-react'
import type { Field } from '@/types/table'
import { fillEntriesOf, linkOf } from '@/utils/links'

export function FieldFillsNote({ field, className }: { field: Field | undefined; className?: string }) {
  const link = linkOf(field)
  const entries = fillEntriesOf(field)
  return (
    <div className={className ?? 'mt-1.5 ml-7 flex items-start gap-2 text-[11px] text-muted-foreground'}>
      <Link2 className="h-3 w-3 mt-0.5 shrink-0" />
      {entries.length > 0 ? (
        <span>
          Picking a value also fills{' '}
          {entries.map((e, i) => (
            <span key={i}>
              {i > 0 && ', '}
              <span className="text-foreground/80">{e.source_column} → {e.target_field_name}</span>
            </span>
          ))}
          {' '}— set on the field, so it works the same in every grid, form and app.
        </span>
      ) : (
        <span>
          {link ? 'To copy values into other columns on pick' : 'To make this column a link and copy values on pick'}, use{' '}
          <span className="text-foreground/80">Edit field → Link → Also fill</span> on the table's schema. It then works in every grid, form and app.
        </span>
      )}
    </div>
  )
}

/** Heading for a per-grid / per-form map left from before links lived on fields. */
export function LegacyMapLabel() {
  return (
    <p className="mt-1.5 ml-7 text-[10px] uppercase tracking-widest text-warning">
      Legacy fill map — this grid/form only. Move it to the field's Link settings, then remove it here.
    </p>
  )
}
