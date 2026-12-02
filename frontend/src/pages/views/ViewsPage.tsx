import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import { useState, useEffect } from 'react'
import { Play, Save, Trash2, Code2, ChevronRight, AlertCircle, WandSparkles, ChevronLeft, ChevronDown, ChevronsLeft, ChevronsRight } from 'lucide-react'
import { viewsApi, type ViewRecord, type ViewRunResult } from '@/api/views'
import { tablesApi } from '@/api/tables'
import { useTheme } from 'next-themes'
import { Button } from '@/components/ui/button'
import { Modal } from '@/components/ui/modal'
import { Input } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { Badge } from '@/components/ui/badge'
import { useAppPermissions } from '@/hooks/useAppPermissions'
import { useForm } from 'react-hook-form'
import CodeMirror from '@uiw/react-codemirror'
import { sql } from '@codemirror/lang-sql'
import { dracula } from '@uiw/codemirror-theme-dracula'
import { EditorView } from '@codemirror/view'
import { format as formatSql } from 'sql-formatter'

// ── Results grid ─────────────────────────────────────────────────────────────

function ResultsGrid({ result }: { result: ViewRunResult }) {
  const [page, setPage] = useState(0)
  const [pageSize, setPageSize] = useState(50)

  // Reset to first page whenever new results arrive
  useEffect(() => { setPage(0) }, [result])

  if (result.error) {
    return (
      <div className="flex items-start gap-2 p-4 rounded-lg bg-destructive/10 border border-destructive/30">
        <AlertCircle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
        <div>
          <p className="text-sm font-medium text-destructive">Query error</p>
          <p className="text-xs text-destructive/80 mt-1 font-mono whitespace-pre-wrap">{result.error}</p>
        </div>
      </div>
    )
  }

  if (result.columns.length === 0) {
    return (
      <p className="text-sm text-muted-foreground text-center py-8">No results returned.</p>
    )
  }

  const total = result.rows.length
  const totalPages = Math.max(1, Math.ceil(total / pageSize))
  const safePage = Math.min(page, totalPages - 1)
  const from = total === 0 ? 0 : safePage * pageSize + 1
  const to = Math.min((safePage + 1) * pageSize, total)
  const pageRows = result.rows.slice(safePage * pageSize, (safePage + 1) * pageSize)

  return (
    <div className="flex flex-col min-w-0">
      {/* Table */}
      <div className="overflow-x-auto rounded-lg border border-border bg-card">
        <table className="w-full text-sm border-collapse min-w-max">
          <thead className="sticky top-0 z-10">
            <tr className="border-b border-border bg-surface">
              {result.columns.map((col) => (
                <th
                  key={col}
                  className="text-left text-xs font-semibold text-muted-foreground px-4 py-2.5 whitespace-nowrap"
                >
                  {col}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {pageRows.map((row, i) => (
              <tr
                key={safePage * pageSize + i}
                className={`border-b border-border/50 ${i % 2 === 0 ? 'bg-surface' : 'bg-background'}`}
              >
                {result.columns.map((col) => (
                  <td key={col} className="px-4 py-2 text-foreground text-xs font-mono max-w-[260px] truncate">
                    {row[col] != null
                      ? String(row[col])
                      : <span className="text-muted-foreground/40 italic">NULL</span>}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Pagination bar */}
      <div className="flex items-center justify-between gap-4 shrink-0 border-t border-border pt-2.5 mt-2">
        {/* Left: rows per page */}
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <span>Rows per page</span>
          <div className="relative">
            <select
              value={pageSize}
              onChange={(e) => { setPageSize(Number(e.target.value)); setPage(0) }}
              className="h-7 pl-2 pr-6 rounded-md border border-input bg-transparent text-xs text-foreground appearance-none focus:outline-none focus:ring-1 focus:ring-ring cursor-pointer"
            >
              {[25, 50, 100, 250, 500].map((n) => (
                <option key={n} value={n}>{n}</option>
              ))}
            </select>
            <ChevronDown className="pointer-events-none absolute right-1.5 top-1/2 -translate-y-1/2 h-3 w-3 text-muted-foreground" />
          </div>
        </div>

        {/* Center: record count */}
        <span className="text-xs text-muted-foreground">
          {total === 0 ? 'No rows' : `${from}–${to} of ${total} rows`}
        </span>

        {/* Right: page navigation */}
        <div className="flex items-center gap-1">
          <button
            onClick={() => setPage(0)}
            disabled={safePage === 0}
            className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted disabled:opacity-30 disabled:pointer-events-none transition-colors"
            title="First page"
          >
            <ChevronsLeft className="h-3.5 w-3.5" />
          </button>
          <button
            onClick={() => setPage((p) => Math.max(0, p - 1))}
            disabled={safePage === 0}
            className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted disabled:opacity-30 disabled:pointer-events-none transition-colors"
            title="Previous page"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
          </button>
          <span className="text-xs text-muted-foreground px-2">
            Page {safePage + 1} of {totalPages}
          </span>
          <button
            onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
            disabled={safePage >= totalPages - 1}
            className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted disabled:opacity-30 disabled:pointer-events-none transition-colors"
            title="Next page"
          >
            <ChevronRight className="h-3.5 w-3.5" />
          </button>
          <button
            onClick={() => setPage(totalPages - 1)}
            disabled={safePage >= totalPages - 1}
            className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted disabled:opacity-30 disabled:pointer-events-none transition-colors"
            title="Last page"
          >
            <ChevronsRight className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </div>
  )
}

// ── CodeMirror editor extensions ─────────────────────────────────────────────

const editorExtensions = [
  sql(),
  EditorView.lineWrapping,
  EditorView.theme({
    '&': {
      fontSize: '13px',
      height: '100%',
    },
    '.cm-scroller': {
      fontFamily: "'JetBrains Mono', 'Fira Code', 'Cascadia Code', monospace",
      overflow: 'auto',
    },
    '.cm-content': {
      padding: '12px 0',
    },
    '.cm-line': {
      padding: '0 16px',
    },
    '.cm-focused': {
      outline: 'none',
    },
  }),
]

// ── Page ─────────────────────────────────────────────────────────────────────

export function ViewsPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const { can } = useAppPermissions(appId)
  const { resolvedTheme } = useTheme()
  const qc = useQueryClient()

  const [sqlValue, setSqlValue] = useState('SELECT *\nFROM \nLIMIT 100')
  const [result, setResult] = useState<ViewRunResult | null>(null)
  const [activeViewId, setActiveViewId] = useState<string | null>(null)
  const [showSaveModal, setShowSaveModal] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [showTablesPanel, setShowTablesPanel] = useState(false)
  const [formatError, setFormatError] = useState<string | null>(null)

  const { register, handleSubmit, reset } = useForm<{ name: string }>()

  // ── Queries ──────────────────────────────────────────────────────────────

  const { data: views = [] } = useQuery({
    queryKey: ['views', appId],
    queryFn: () => viewsApi.list(appId!),
    enabled: !!appId,
  })

  const { data: tables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  // ── Mutations ────────────────────────────────────────────────────────────

  const runMutation = useMutation({
    mutationFn: () => viewsApi.run(appId!, sqlValue),
    onSuccess: (data) => setResult(data),
    // A 403 (e.g. the query references a field hidden from the user's role)
    // surfaces the reason in `detail`. Funnel it into the same error display
    // used for SQL errors so the user sees *why* the query was blocked.
    onError: (err: any) => {
      const detail = err?.response?.data?.detail
      setResult({
        columns: [],
        rows: [],
        row_count: 0,
        error: typeof detail === 'string' ? detail : 'You do not have access to run this query.',
      })
    },
  })

  const createMutation = useMutation({
    mutationFn: (data: { name: string }) =>
      viewsApi.create(appId!, { name: data.name, sql_query: sqlValue }),
    onSuccess: (view) => {
      qc.invalidateQueries({ queryKey: ['views', appId] })
      setActiveViewId(view.id)
      setShowSaveModal(false)
      setCreateError(null)
      reset()
    },
    onError: (err: any) => {
      setCreateError(err?.response?.data?.detail ?? 'Failed to create. You may not have permission.')
    },
  })

  const updateMutation = useMutation({
    mutationFn: () => viewsApi.update(activeViewId!, { sql_query: sqlValue }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['views', appId] }),
  })

  const deleteMutation = useMutation({
    mutationFn: (viewId: string) => viewsApi.delete(viewId),
    onSuccess: (_, viewId) => {
      qc.invalidateQueries({ queryKey: ['views', appId] })
      if (activeViewId === viewId) {
        setActiveViewId(null)
        setSqlValue('SELECT *\nFROM \nLIMIT 100')
        setResult(null)
      }
    },
  })


  // ── Handlers ─────────────────────────────────────────────────────────────

  const loadView = (view: ViewRecord) => {
    setActiveViewId(view.id)
    setSqlValue(view.sql_query)
    setResult(null)
  }

  const handleSave = () => {
    if (activeViewId) {
      updateMutation.mutate()
    } else {
      setShowSaveModal(true)
    }
  }

  const handleFormat = () => {
    setFormatError(null)
    try {
      const formatted = formatSql(sqlValue, {
        language: 'sqlite',
        tabWidth: 2,
        keywordCase: 'upper',
        indentStyle: 'standard',
      })
      setSqlValue(formatted)
    } catch (e) {
      setFormatError('Could not format — check your SQL syntax.')
    }
  }

  const insertTableName = (physicalName: string) => {
    setSqlValue((prev) => {
      if (/FROM\s*\n/i.test(prev)) {
        return prev.replace(/FROM\s*\n/i, `FROM ${physicalName}\n`)
      }
      return prev + `\n-- ${physicalName}`
    })
  }

  const activeView = views.find((v) => v.id === activeViewId)

  // ── Render ───────────────────────────────────────────────────────────────

  return (
    <div className="flex flex-col">
      <PageHeader
        title="Views"
        description="Write SQL queries against your tables and save them as reusable views"
      />

      <div className="grid grid-cols-[220px_1fr] gap-4">

        {/* ── Left panel: saved views + tables ─────────────────────────── */}
        <div className="flex flex-col gap-3">

          {/* Saved Views */}
          <div>
            <div className="flex items-center justify-between mb-1.5">
              <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/60">
                Saved Views
              </p>
              <button
                onClick={() => {
                  setActiveViewId(null)
                  setSqlValue('SELECT *\nFROM \nLIMIT 100')
                  setResult(null)
                }}
                className="text-xs text-primary hover:underline"
              >
                + New
              </button>
            </div>
            {views.length === 0 ? (
              <p className="text-xs text-muted-foreground px-1 py-2">No saved views yet.</p>
            ) : (
              <div className="space-y-1">
                {views.map((v) => (
                  <div
                    key={v.id}
                    className={`group flex items-center gap-1.5 rounded-md px-2.5 py-1.5 cursor-pointer transition-colors ${
                      v.id === activeViewId
                        ? 'bg-primary/15 text-primary'
                        : 'text-foreground hover:bg-muted/50'
                    }`}
                    onClick={() => loadView(v)}
                  >
                    <Code2 className="h-3.5 w-3.5 shrink-0 text-accent" />
                    <span className="text-sm flex-1 truncate">{v.name}</span>
                    {can('view', 'delete') && (
                      <button
                        onClick={(e) => { e.stopPropagation(); deleteMutation.mutate(v.id) }}
                        className="opacity-0 group-hover:opacity-100 p-0.5 rounded text-muted-foreground/50 hover:text-destructive transition-all"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Tables reference */}
          <div>
            <button
              onClick={() => setShowTablesPanel((p) => !p)}
              className="flex items-center gap-1 text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/60 hover:text-muted-foreground transition-colors mb-1.5 w-full"
            >
              <ChevronRight
                className={`h-3 w-3 transition-transform ${showTablesPanel ? 'rotate-90' : ''}`}
              />
              Tables
            </button>
            {showTablesPanel && (
              <div className="space-y-1">
                {tables.map((t) => (
                  <div key={t.id} className="rounded-md border border-border bg-surface px-2.5 py-2 min-w-0 overflow-hidden">
                    <p className="text-xs font-medium text-foreground truncate">{t.name}</p>
                    <button
                      onClick={() => insertTableName(t.physical_table_name)}
                      className="text-[10px] font-mono text-muted-foreground hover:text-primary transition-colors mt-0.5 block w-full text-left truncate"
                      title={t.physical_table_name}
                    >
                      {t.physical_table_name}
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* ── Right panel: editor + results ────────────────────────────── */}
        <div className="flex flex-col gap-3 min-w-0">

          {/* Toolbar */}
          <div className="flex items-center gap-2 shrink-0">
            <div className="flex-1 flex items-center gap-2 min-w-0">
              {activeView ? (
                <>
                  <Code2 className="h-4 w-4 text-accent shrink-0" />
                  <span className="text-sm font-medium text-foreground truncate">{activeView.name}</span>
                  <Badge variant="secondary" className="text-[10px] shrink-0">saved view</Badge>
                </>
              ) : (
                <span className="text-sm text-muted-foreground">Unsaved query</span>
              )}
            </div>

            <Button
              variant="ghost"
              size="sm"
              onClick={handleFormat}
              title="Format SQL"
            >
              <WandSparkles className="h-3.5 w-3.5" />
              Format
            </Button>

            <Button
              variant="outline"
              size="sm"
              onClick={handleSave}
              isLoading={updateMutation.isPending}
            >
              <Save className="h-3.5 w-3.5" />
              {activeViewId ? 'Update' : 'Save View'}
            </Button>

            <Button
              size="sm"
              onClick={() => runMutation.mutate()}
              isLoading={runMutation.isPending}
            >
              <Play className="h-3.5 w-3.5" />
              Run
            </Button>
          </div>

          {/* Format error */}
          {formatError && (
            <div className="flex items-center gap-2 px-3 py-2 rounded-md bg-warning/10 border border-warning/30 text-xs text-warning shrink-0">
              <AlertCircle className="h-3.5 w-3.5 shrink-0" />
              {formatError}
            </div>
          )}

          {/* CodeMirror SQL editor */}
          <div className="rounded-lg overflow-hidden border border-border shrink-0" style={{ height: '280px' }}>
            <CodeMirror
              value={sqlValue}
              height="280px"
              theme={!['light', 'lavender', 'sky', 'sage', 'blush', 'sand'].includes(resolvedTheme ?? '') ? dracula : 'light'}
              extensions={editorExtensions}
              onChange={setSqlValue}
              basicSetup={{
                lineNumbers: true,
                highlightActiveLineGutter: true,
                highlightActiveLine: true,
                foldGutter: false,
                dropCursor: false,
                allowMultipleSelections: false,
                indentOnInput: true,
                bracketMatching: true,
                closeBrackets: true,
                autocompletion: true,
                rectangularSelection: false,
                crosshairCursor: false,
                highlightSelectionMatches: true,
              }}
            />
          </div>

          {/* Hint */}
          <p className="text-[11px] text-muted-foreground shrink-0">
            Only SELECT queries are allowed. Click a table name on the left to insert it.
          </p>

          {/* Results */}
          {result && <ResultsGrid result={result} />}
        </div>
      </div>

      {/* Save modal */}
      <Modal open={showSaveModal} onClose={() => { setShowSaveModal(false); setCreateError(null) }} title="Save View" size="sm">
        <form onSubmit={handleSubmit((d) => createMutation.mutate(d))} className="space-y-4">
          <Input
            label="View Name"
            placeholder="e.g. Active Users"
            required
            {...register('name')}
          />
          <div className="rounded-md border border-border bg-surface p-3">
            <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/60 mb-1.5">
              SQL Preview
            </p>
            <pre className="text-xs font-mono text-foreground whitespace-pre-wrap line-clamp-6 overflow-hidden">
              {sqlValue}
            </pre>
          </div>
          {createError && <p className="text-sm text-destructive">{createError}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={() => { setShowSaveModal(false); setCreateError(null) }}>
              Cancel
            </Button>
            <Button type="submit" isLoading={createMutation.isPending}>
              Save
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
