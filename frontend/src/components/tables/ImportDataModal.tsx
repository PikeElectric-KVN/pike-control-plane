import { useState, useRef } from 'react'
import readXlsxFile from 'read-excel-file'
import { useMutation } from '@tanstack/react-query'
import { Upload, AlertCircle } from 'lucide-react'
import { Modal } from '@/components/ui/modal'
import { Button } from '@/components/ui/button'
import { tablesApi } from '@/api/tables'

/** Coerce a read-excel-file cell value into the string shape the rest of the
 *  import pipeline expects. Date cells from XLSX are returned as JS `Date`
 *  objects — emit ISO strings so the backend receives a deterministic format
 *  instead of `Date.toString()`'s locale-dependent output. */
function cellToString(val: unknown): string {
  if (val == null) return ''
  if (val instanceof Date) return val.toISOString()
  return String(val)
}

interface Props {
  open: boolean
  onClose: () => void
  tableId: string
  orgId: string
  existingRowCount: number
  onSuccess: () => void
}

function parseCsv(text: string): { headers: string[]; rows: Record<string, string>[] } {
  const lines = text.trim().split(/\r?\n/)
  if (!lines.length) return { headers: [], rows: [] }
  const headers = lines[0].split(',').map(h => h.trim().replace(/^"|"$/g, ''))
  const rows = lines.slice(1).map(line => {
    const vals = line.split(',').map(v => v.trim().replace(/^"|"$/g, ''))
    return Object.fromEntries(headers.map((h, i) => [h, vals[i] ?? '']))
  })
  return { headers, rows }
}

export function ImportDataModal({ open, onClose, tableId, orgId, existingRowCount, onSuccess }: Props) {
  const upsertStorageKey = `pike_upsert_key_${tableId}`
  const [rows, setRows] = useState<Record<string, string>[]>([])
  const [headers, setHeaders] = useState<string[]>([])
  const [error, setError] = useState<string | null>(null)
  const [isDragOver, setIsDragOver] = useState(false)
  const [upsertKey, setUpsertKey] = useState<string>(() => localStorage.getItem(`pike_upsert_key_${tableId}`) ?? '')
  const fileRef = useRef<HTMLInputElement>(null)

  const reset = () => { setRows([]); setHeaders([]); setError(null) }
  const handleClose = () => { reset(); onClose() }

  const importMutation = useMutation({
    mutationFn: () => tablesApi.bulkCreateRecords(orgId, tableId, rows as Record<string, unknown>[], upsertKey || null),
    onSuccess: () => {
      if (upsertKey) localStorage.setItem(upsertStorageKey, upsertKey)
      else localStorage.removeItem(upsertStorageKey)
      reset()
      onSuccess()
      onClose()
    },
  })

  const processFile = (file: File) => {
    const isExcel = file.name.endsWith('.xlsx') || file.name.endsWith('.xls')
    const isCsv = file.name.endsWith('.csv')
    if (!isCsv && !isExcel) { setError('Please select a .csv, .xlsx, or .xls file'); return }
    if (isExcel) {
      // read-excel-file accepts a File / Blob directly and returns rows as
      // arrays of cells (row 0 is the header row). It's CVE-2023-30533-free,
      // unlike the previous xlsx@0.18.5 dependency which CodeQL flagged for
      // prototype pollution in sheet_to_json.
      readXlsxFile(file)
        .then((sheetRows) => {
          if (!sheetRows.length) { setError('Spreadsheet appears empty'); return }
          // Treat the first row as headers. Skip columns whose header cell
          // is blank — that matches xlsx.utils.sheet_to_json's prior behavior
          // (it never produced keys for unlabeled columns) and prevents
          // collisions on empty-string keys.
          const headerEntries = sheetRows[0]
            .map((cell, idx) => ({ header: cell == null ? '' : String(cell).trim(), idx }))
            .filter((e) => e.header.length > 0)
          if (!headerEntries.length) { setError('No header cells found in the first row'); return }
          const hdrs = headerEntries.map((e) => e.header)
          const parsed: Record<string, string>[] = sheetRows.slice(1).map((row) =>
            Object.fromEntries(headerEntries.map((e) => [e.header, cellToString(row[e.idx])])),
          )
          if (!parsed.length) { setError('Spreadsheet appears empty'); return }
          setHeaders(hdrs); setRows(parsed); setError(null)
        })
        .catch((err: unknown) => {
          const msg = err instanceof Error ? err.message : 'unknown error'
          setError(`Could not parse spreadsheet: ${msg}`)
        })
    } else {
      const reader = new FileReader()
      reader.onload = (ev) => {
        const { headers: hdrs, rows: parsed } = parseCsv(ev.target?.result as string)
        if (!hdrs.length) { setError('CSV appears empty or malformed'); return }
        setHeaders(hdrs); setRows(parsed); setError(null)
      }
      reader.readAsText(file)
    }
  }

  return (
    <Modal open={open} onClose={handleClose} title="Import Data" size="lg">
      <div className="space-y-4">
        <p className="text-sm text-muted-foreground">First row must be a header row. New columns are created automatically. Select a unique identifier column to update existing rows on re-import instead of creating duplicates.</p>
        <div
          className={`border-2 border-dashed rounded-lg p-6 text-center cursor-pointer transition-colors ${isDragOver ? 'border-primary bg-primary/5' : 'border-border hover:border-primary/50'}`}
          onClick={() => fileRef.current?.click()}
          onDragOver={(e) => { e.preventDefault(); setIsDragOver(true) }}
          onDragLeave={() => setIsDragOver(false)}
          onDrop={(e) => { e.preventDefault(); setIsDragOver(false); const f = e.dataTransfer.files?.[0]; if (f) processFile(f) }}
        >
          <Upload className={`h-8 w-8 mx-auto mb-2 transition-colors ${isDragOver ? 'text-primary' : 'text-muted-foreground/50'}`} />
          <p className="text-sm text-muted-foreground">Drop a CSV or Excel file here, or click to choose</p>
          <input ref={fileRef} type="file" accept=".csv,.xlsx,.xls" className="sr-only" onChange={(e) => { const f = e.target.files?.[0]; if (f) processFile(f) }} />
        </div>
        {error && (
          <div className="flex items-center gap-2 text-sm text-destructive bg-destructive/10 rounded-md px-3 py-2">
            <AlertCircle className="h-4 w-4 shrink-0" />{error}
          </div>
        )}
        {rows.length > 0 && (
          <div className="space-y-3">
            <p className="text-sm font-medium text-foreground">Preview — {rows.length} row{rows.length !== 1 ? 's' : ''} detected</p>
            <div className="overflow-auto rounded-md border border-border max-h-56 bg-card">
              <table className="text-xs w-full">
                <thead className="bg-muted/50"><tr>{headers.map(h => <th key={h} className="px-3 py-1.5 text-left font-medium text-muted-foreground whitespace-nowrap">{h}</th>)}</tr></thead>
                <tbody>
                  {rows.slice(0, 5).map((row, i) => (
                    <tr key={i} className="border-t border-border/50">{headers.map(h => <td key={h} className="px-3 py-1.5 text-foreground truncate max-w-[160px]">{row[h]}</td>)}</tr>
                  ))}
                </tbody>
              </table>
              {rows.length > 5 && <p className="px-3 py-1.5 text-xs text-muted-foreground border-t border-border/50">… and {rows.length - 5} more rows</p>}
            </div>
            {existingRowCount === 0 ? (
              <div className="space-y-1.5">
                <label className="text-sm font-medium text-foreground">Unique identifier column <span className="text-muted-foreground font-normal">(optional)</span></label>
                <p className="text-xs text-muted-foreground">If selected, rows with a matching value in this column will be updated rather than duplicated on re-import.</p>
                <select
                  value={upsertKey}
                  onChange={(e) => setUpsertKey(e.target.value)}
                  className="w-full px-3 py-2 text-sm bg-surface border border-border rounded-md text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                >
                  <option value="">— none, always create new rows —</option>
                  {headers.map(h => <option key={h} value={h}>{h}</option>)}
                </select>
              </div>
            ) : upsertKey ? (
              <p className="text-xs text-muted-foreground">Rows matching <span className="font-medium text-foreground">{upsertKey}</span> will be updated; unmatched rows will be added.</p>
            ) : null}
          </div>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={handleClose}>Cancel</Button>
          <Button disabled={!rows.length} isLoading={importMutation.isPending} onClick={() => importMutation.mutate()}>
            Import {rows.length > 0 ? `${rows.length} rows` : ''}
          </Button>
        </div>
      </div>
    </Modal>
  )
}
