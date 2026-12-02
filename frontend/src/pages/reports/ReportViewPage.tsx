import { useQuery, useQueryClient, useQueries } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { ArrowLeft, Table2, Code2, Settings, Filter, ChevronDown, ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, Download, ScrollText } from 'lucide-react'
import React, { useState, useMemo } from 'react'
import { reportsApi } from '@/api/reports'
import { tablesApi } from '@/api/tables'
import { formsApi } from '@/api/forms'
import { lookupsApi } from '@/api/lookups'
import { designerApi } from '@/api/designer'
import { FormPopupModal } from '@/components/tables/FormPopupModal'
import { Badge } from '@/components/ui/badge'
import type { ReportFilter, ReportColumnOverride, RowColorCoding } from './reportEditShared'
import { computeLookupMatches } from '@/utils/lookupSearch'
import { TableReport, SummaryReport, ChartReport, ReportSearchBar } from '@/components/reports/reportRenderers'

// ── Page ──────────────────────────────────────────────────────────────────────

export function ReportViewPage() {
  const { orgId, appId, reportId } = useParams<{ orgId: string; appId: string; reportId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(0)
  const [pageSize, setPageSize] = useState(50)
  const [showFilters, setShowFilters] = useState(false)
  const [formPopup, setFormPopup] = useState<{ formId: string; recordId: string } | null>(null)

  const { data: report } = useQuery({
    queryKey: ['report', reportId],
    queryFn: () => reportsApi.get(orgId!, appId!, reportId!),
    enabled: !!reportId,
  })

  // Resolve lookup options for all lookup columns so we can compute label-matching search values.
  const reportColumnOverrides = (report?.config as { column_overrides?: Record<string, ReportColumnOverride> } | undefined)?.column_overrides ?? {}
  const reportLookupIds = useMemo(() => {
    const ids = new Set<string>()
    for (const ov of Object.values(reportColumnOverrides)) {
      if (ov.field_type_override === 'lookup' && ov.lookup_id) ids.add(ov.lookup_id)
    }
    return Array.from(ids)
  }, [report?.id, JSON.stringify(reportColumnOverrides)])   // eslint-disable-line react-hooks/exhaustive-deps

  const reportLookupResults = useQueries({
    queries: reportLookupIds.map((id) => ({
      queryKey: ['lookup-options', id],
      queryFn: () => lookupsApi.resolve(id),
      staleTime: 60_000,
    })),
  })

  const reportResolvedLookups = useMemo(() => {
    const m: Record<string, Array<{ value: unknown; label: string; extras?: Record<string, unknown> }>> = {}
    reportLookupIds.forEach((id, i) => { m[id] = (reportLookupResults[i].data as typeof m[string]) ?? [] })
    return m
  }, [reportLookupIds, reportLookupResults])

  const lookupMatches = useMemo(
    () => computeLookupMatches(reportColumnOverrides, reportResolvedLookups, search),
    [search, reportResolvedLookups],   // eslint-disable-line react-hooks/exhaustive-deps
  )

  const { data: reportData, isLoading, isFetching, isError, error } = useQuery({
    queryKey: ['report-data', reportId, search, page, pageSize, lookupMatches],
    queryFn: () => reportsApi.getData(reportId!, pageSize, page * pageSize, search, undefined, lookupMatches.length ? lookupMatches : undefined),
    enabled: !!reportId,
    staleTime: 30_000,
    placeholderData: (prev) => prev,
  })

  const reportTableId = report?.table_id
  const { data: reportTableInfo } = useQuery({
    queryKey: ['table', reportTableId],
    queryFn: () => tablesApi.get(orgId!, reportTableId!),
    enabled: !!reportTableId,
    staleTime: 60_000,
  })

  const { data: appForms = [] } = useQuery({
    queryKey: ['forms', orgId, appId],
    queryFn: () => formsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 60_000,
  })

  const { data: appRelationships = [] } = useQuery({
    queryKey: ['relationships', orgId, appId],
    queryFn: () => designerApi.listRelationships(orgId!, appId!),
    enabled: !!orgId && !!appId && !!reportTableId,
    staleTime: 120_000,
  })

  // Map field name → field (for linked_form_id lookup in cells)
  const fieldByName = React.useMemo(
    () => Object.fromEntries((reportTableInfo?.fields ?? []).map((f: any) => [f.name, f])),
    [reportTableInfo],
  )

  // Map column name → related table id (for relation cells that don't carry related_table_id)
  const relatedTableByColName = React.useMemo(() => {
    const fields: Array<{ id: string; name: string }> = reportTableInfo?.fields ?? []
    const nameById = new Map(fields.map((f) => [f.id, f.name]))
    const m: Record<string, string> = {}
    for (const r of appRelationships) {
      if (r.from_field_id && r.to_table_id) {
        const n = nameById.get(r.from_field_id); if (n) m[n] = r.to_table_id
      }
      if (r.to_field_id && r.from_table_id) {
        const n = nameById.get(r.to_field_id); if (n) m[n] = r.from_table_id
      }
    }
    return m
  }, [reportTableInfo, appRelationships])

  const config = (report?.config ?? {}) as { group_by?: string; chart_type?: string; filters?: ReportFilter[]; columns?: string[]; column_overrides?: Record<string, ReportColumnOverride>; row_color_coding?: RowColorCoding }
  const groupByCol = config.group_by ?? reportData?.columns[0] ?? ''
  const chartType = (config.chart_type as 'bar' | 'line' | 'pie') ?? 'bar'
  const reportType = report?.report_type ?? 'table'
  const isViewBased = !!report?.view_id

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="flex items-center gap-3 mb-6 shrink-0">
        <button
          onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/reports`)}
          className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        <div className="min-w-0">
          <h1 className="text-xl font-semibold text-foreground flex items-center gap-2">
            <ScrollText className="h-5 w-5 text-muted-foreground shrink-0" />
            {report?.name ?? 'Report'}
          </h1>
          <p className="text-xs text-muted-foreground mt-0.5 flex items-center gap-2">
            {isLoading ? 'Loading…' : `${reportData?.total ?? 0} records`}
            {(config.filters?.length ?? 0) > 0 && (
              <span className="inline-flex items-center gap-1 text-[10px] px-1.5 py-0.5 rounded-full bg-accent/10 text-accent border border-accent/20">
                <Filter className="h-2.5 w-2.5" />
                {config.filters!.length} filter{config.filters!.length !== 1 ? 's' : ''}
              </span>
            )}
          </p>
        </div>
        <Badge variant="secondary" className="ml-2">{reportType}</Badge>
        {isViewBased ? (
          <Badge variant="outline" className="gap-1">
            <Code2 className="h-3 w-3" /> SQL View
          </Badge>
        ) : (
          <Badge variant="outline" className="gap-1">
            <Table2 className="h-3 w-3" /> Table
          </Badge>
        )}
        <div className="ml-auto flex items-center gap-2">
          <button
            onClick={async () => {
              try {
                const payload = await reportsApi.exportReport(reportId!)
                const json = JSON.stringify(payload, null, 2)
                const blob = new Blob([json], { type: 'application/json' })
                const url = URL.createObjectURL(blob)
                const safeName = (report?.name || 'report').replace(/[^a-z0-9_-]+/gi, '_').replace(/^_+|_+$/g, '') || 'report'
                const a = document.createElement('a')
                a.href = url
                a.download = `${safeName}.report.json`
                document.body.appendChild(a)
                a.click()
                document.body.removeChild(a)
                URL.revokeObjectURL(url)
              } catch (err) {
                alert('Export failed: ' + ((err as Error)?.message ?? 'unknown error'))
              }
            }}
            title="Export report as JSON"
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-border text-sm text-foreground hover:bg-muted/50 transition-colors"
          >
            <Download className="h-3.5 w-3.5" />
            Export
          </button>
          <button
            onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/reports/${reportId}/edit`)}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-border text-sm text-foreground hover:bg-muted/50 transition-colors"
          >
            <Settings className="h-3.5 w-3.5" />
            Configure
          </button>
        </div>
      </div>

      {/* Toolbar: search + filter toggle */}
      <div className="mb-4 shrink-0">
        <ReportSearchBar
          onSearch={(term) => { setSearch(term); setPage(0) }}
          showFilters={showFilters}
          onToggleFilters={reportType === 'table' ? () => setShowFilters((v) => !v) : undefined}
        />
      </div>

      {/* Report content */}
      <div className="flex-1 min-h-0 flex flex-col gap-3">
        {isLoading && !reportData ? (
          <p className="text-sm text-muted-foreground text-center py-12">Loading data…</p>
        ) : isError ? (
          <p className="text-sm text-destructive text-center py-12">
            Failed to load report data: {(error as Error)?.message ?? 'Unknown error'}
          </p>
        ) : !reportData ? null : (
          <>
            <div className={`${reportType === 'table' ? 'flex-1 min-h-0' : ''} transition-opacity ${isFetching && !isLoading ? 'opacity-60' : 'opacity-100'}`}>
              {reportType === 'table' && <TableReport data={reportData} visibleColumns={config.columns?.length ? config.columns : undefined} columnOverrides={config.column_overrides} rowColorCoding={config.row_color_coding} fieldByName={fieldByName} orgId={orgId} relatedTableByColName={relatedTableByColName} onOpenForm={(formId, recordId) => setFormPopup({ formId, recordId })} showFilters={showFilters} />}
              {reportType === 'summary' && <SummaryReport data={reportData} groupByCol={groupByCol} />}
              {reportType === 'chart' && (
                <div>
                  <ChartReport data={reportData} groupByCol={groupByCol} chartType={chartType} />
                  {groupByCol && (
                    <p className="text-xs text-muted-foreground mt-3 text-center">
                      Grouped by <span className="font-medium text-foreground">{groupByCol}</span>
                    </p>
                  )}
                </div>
              )}
            </div>

            {/* Pagination bar — only for table report */}
            {reportType === 'table' && (() => {
              const total = reportData.total ?? 0
              const totalPages = Math.max(1, Math.ceil(total / pageSize))
              const from = total === 0 ? 0 : page * pageSize + 1
              const to = Math.min((page + 1) * pageSize, total)
              return (
                <div className="flex items-center justify-between gap-4 shrink-0 border-t border-border pt-3">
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
                    {total === 0 ? 'No records' : `${from}–${to} of ${total}`}
                  </span>

                  {/* Right: page navigation */}
                  <div className="flex items-center gap-1">
                    <button
                      onClick={() => setPage(0)}
                      disabled={page === 0}
                      className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted disabled:opacity-30 disabled:pointer-events-none transition-colors"
                      title="First page"
                    >
                      <ChevronsLeft className="h-3.5 w-3.5" />
                    </button>
                    <button
                      onClick={() => setPage((p) => Math.max(0, p - 1))}
                      disabled={page === 0}
                      className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted disabled:opacity-30 disabled:pointer-events-none transition-colors"
                      title="Previous page"
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                    </button>
                    <span className="text-xs text-muted-foreground px-2">
                      Page {page + 1} of {totalPages}
                    </span>
                    <button
                      onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
                      disabled={page >= totalPages - 1}
                      className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted disabled:opacity-30 disabled:pointer-events-none transition-colors"
                      title="Next page"
                    >
                      <ChevronRight className="h-3.5 w-3.5" />
                    </button>
                    <button
                      onClick={() => setPage(totalPages - 1)}
                      disabled={page >= totalPages - 1}
                      className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted disabled:opacity-30 disabled:pointer-events-none transition-colors"
                      title="Last page"
                    >
                      <ChevronsRight className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              )
            })()}
          </>
        )}
      </div>

      {formPopup && reportTableId && (
        <FormPopupModal
          formId={formPopup.formId}
          tableId={reportTableId}
          recordId={formPopup.recordId}
          orgId={orgId!}
          appId={appId!}
          onClose={() => setFormPopup(null)}
          onSuccess={() => {
            qc.invalidateQueries({ queryKey: ['report-data', reportId] })
            setFormPopup(null)
          }}
        />
      )}
    </div>
  )
}
