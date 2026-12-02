import { Image } from 'lucide-react'
import type { Field, TableRecord } from '@/types'
import { formatDate } from '@/utils/formatters'
import { stringToColor } from './viewUtils'

interface GalleryViewProps {
  records: TableRecord[]
  fields: Field[]
  titleField: string
  subtitleField?: string
  imageField?: string
  onRecordClick?: (record: TableRecord) => void
}

function formatValue(val: unknown, field: Field): string {
  if (val === null || val === undefined || val === '') return '—'
  if (field.field_type === 'boolean') return val ? 'Yes' : 'No'
  if (field.field_type === 'date' && val) {
    // Calendar date — format without timezone conversion (avoids off-by-one).
    const formatted = formatDate(String(val))
    if (formatted) return formatted
  }
  return String(val)
}

export function GalleryView({ records, fields, titleField, subtitleField, imageField, onRecordClick }: GalleryViewProps) {
  const titleF = fields.find((f) => f.name === titleField)
  const subtitleF = subtitleField ? fields.find((f) => f.name === subtitleField) : undefined
  const imageF = imageField ? fields.find((f) => f.name === imageField) : undefined
  const remainingFields = fields.filter(
    (f) => f.name !== titleField && f.name !== subtitleField && f.name !== imageField && f.name !== 'id'
  )

  if (records.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center h-full text-muted-foreground py-20">
        <Image className="h-10 w-10 mb-3 opacity-25" />
        <p className="text-sm">No records to display</p>
      </div>
    )
  }

  return (
    <div className="p-4 overflow-y-auto h-full">
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-3">
        {records.map((record) => {
          const titleVal = titleF ? String(record[titleF.name] ?? '') : String(record.id ?? '')
          const subtitleVal = subtitleF ? formatValue(record[subtitleF.name], subtitleF) : undefined
          const imageUrl = imageF ? String(record[imageF.name] ?? '') : ''
          const accentColor = stringToColor(String(record.id ?? titleVal))

          return (
            <div
              key={String(record.id)}
              className="rounded-lg border border-border bg-card overflow-hidden hover:border-primary/40 hover:shadow-md transition-all cursor-pointer group"
              onClick={() => onRecordClick?.(record)}
            >
              {/* Card header — image or color strip */}
              {imageUrl && (imageUrl.startsWith('http') || imageUrl.startsWith('/')) ? (
                <div className="h-28 overflow-hidden bg-muted">
                  <img src={imageUrl} alt={titleVal} className="w-full h-full object-cover" />
                </div>
              ) : (
                <div
                  className="h-2 w-full"
                  style={{ backgroundColor: accentColor }}
                />
              )}

              <div className="p-3 space-y-2">
                {/* Title */}
                <p className="font-semibold text-sm text-foreground line-clamp-2 leading-snug">
                  {titleVal || <span className="text-muted-foreground italic">Untitled</span>}
                </p>

                {/* Subtitle */}
                {subtitleVal && subtitleVal !== '—' && (
                  <p className="text-xs text-muted-foreground line-clamp-1">{subtitleVal}</p>
                )}

                {/* Remaining fields as pills */}
                {remainingFields.length > 0 && (
                  <div className="flex flex-wrap gap-1 pt-1">
                    {remainingFields.slice(0, 4).map((f) => {
                      const v = formatValue(record[f.name], f)
                      if (v === '—') return null
                      return (
                        <span
                          key={f.name}
                          className="inline-flex items-center gap-1 text-[10px] px-1.5 py-0.5 rounded bg-muted/50 text-muted-foreground max-w-[120px] truncate"
                          title={`${f.name}: ${v}`}
                        >
                          <span className="text-muted-foreground/50 truncate">{f.name}:</span>
                          <span className="truncate">{v}</span>
                        </span>
                      )
                    })}
                  </div>
                )}
              </div>
            </div>
          )
        })}
      </div>
    </div>
  )
}
