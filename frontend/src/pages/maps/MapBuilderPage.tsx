import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { useState, useEffect, useMemo, useRef } from 'react'
import { AlertTriangle, ArrowLeft, Save, Map as MapIcon } from 'lucide-react'
import 'leaflet/dist/leaflet.css'
import '@/leaflet-dark.css'
import L from 'leaflet'
import { MapContainer, TileLayer, Marker, Popup, Polyline, useMap } from 'react-leaflet'
import markerIcon2x from 'leaflet/dist/images/marker-icon-2x.png'
import markerIcon from 'leaflet/dist/images/marker-icon.png'
import markerShadow from 'leaflet/dist/images/marker-shadow.png'
import { reportsApi } from '@/api/reports'
import { tablesApi } from '@/api/tables'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/select'
import { Input } from '@/components/ui/input'
import { cn } from '@/utils/cn'
import type { MapConfig } from '@/types/report'
import type { ScopeChainEntry } from '@/components/ui/GlobalFilterPanel'
import type { ColumnFilter } from '@/types/savedView'
import { applyColumnFilters } from '@/utils/crossFilter'
import { useBasemap, FALLBACK_TILES } from '@/lib/basemap'
import { useAllRecordsOfflineAware } from '@/lib/offlineRecords'

// Fix Leaflet default marker icons for Vite
// eslint-disable-next-line @typescript-eslint/no-explicit-any
delete (L.Icon.Default.prototype as any)._getIconUrl
L.Icon.Default.mergeOptions({
  iconUrl: markerIcon,
  iconRetinaUrl: markerIcon2x,
  shadowUrl: markerShadow,
})

// ── Theme-aware tile layer ────────────────────────────────────────────────────

/** How many failed tiles before we give up on the configured provider. Leaflet
 *  requests a screenful at a time, so a handful of errors is noise (one dead
 *  tile at the edge of the world) while a dozen means the source is down. */
const TILE_ERROR_LIMIT = 12

/** Basemap tiles for the app, in the light or dark style the theme calls for.
 *
 *  The provider and its key live in App Settings → Basemap; `useBasemap`
 *  resolves them to a proxy URL so the key stays server-side. With no app in
 *  scope (or nothing configured) this falls back to keyless OpenStreetMap.
 *
 *  A basemap that 401s or rate-limits used to render as an empty rectangle with
 *  nothing to say why, because `useBasemap`'s fallback only covers a failed
 *  CONFIG call — not failed tiles. So count `tileerror`s and swap to direct
 *  OpenStreetMap once, which is always better than a blank map.
 *
 *  `onDegrade` lets the host say so out loud; the swap itself is one-way and
 *  guarded, so a dead network can't oscillate between the two sources. */
function ThemedTileLayer({ appId, onDegrade }: { appId?: string; onDegrade?: () => void }) {
  const configured = useBasemap(appId)
  const [degraded, setDegraded] = useState(false)
  const errorsRef = useRef(0)

  // A new source gets its own error budget — otherwise a provider change after
  // a bad run would inherit the old one and degrade immediately.
  useEffect(() => {
    errorsRef.current = 0
  }, [configured.url])

  // The fallback is light OSM, so it keeps `hasDarkStyle: false` — but it has to
  // inherit the live theme, or degrading would also silently un-darken the map.
  const tiles = degraded ? { ...FALLBACK_TILES, isDark: configured.isDark } : configured
  const alreadyFallback = configured.url === FALLBACK_TILES.url

  // Dark theme, provider with no dark cartography: darken the tiles ourselves.
  //
  // Driven through a class on the map CONTAINER rather than Leaflet's own
  // `className` tile-layer option, because that option is read once at layer
  // init — toggling the app theme doesn't re-create the layer (the url is
  // unchanged, so `key` holds), and the class would never update. The container
  // is owned by MapContainer and outlives every theme switch.
  const map = useMap()
  const synthDark = tiles.isDark && !tiles.hasDarkStyle
  useEffect(() => {
    const el = map.getContainer()
    el.classList.toggle('pk-map-synth-dark', synthDark)
    return () => el.classList.remove('pk-map-synth-dark')
  }, [map, synthDark])

  return (
    <TileLayer
      key={tiles.url}
      url={tiles.url}
      attribution={tiles.attribution}
      maxZoom={tiles.maxZoom}
      // Omit the prop entirely when we have no subdomains — passing `undefined`
      // is NOT the same thing. react-leaflet forwards its rest props straight
      // into the layer options, and Leaflet's setOptions copies them with a
      // `for...in`, so an explicit `subdomains: undefined` overwrites Leaflet's
      // own 'abc' default with undefined. getTileUrl then computes `s` for
      // every tile whether or not the template contains {s}, and dies on
      // `undefined.length` before a single tile is drawn.
      {...(tiles.subdomains ? { subdomains: tiles.subdomains } : {})}
      eventHandlers={{
        tileerror: () => {
          // Nothing to fall back TO when the fallback is what's failing.
          if (degraded || alreadyFallback) return
          errorsRef.current += 1
          if (errorsRef.current < TILE_ERROR_LIMIT) return
          setDegraded(true)
          onDegrade?.()
        },
      }}
    />
  )
}

// ── Map view updater (syncs center/zoom when config changes) ──────────────────

function MapViewSync({ center, zoom }: { center: [number, number]; zoom: number }) {
  const map = useMap()
  useEffect(() => {
    map.setView(center, zoom)
  }, [map, center, zoom])
  return null
}

// ── Map pins renderer ─────────────────────────────────────────────────────────

interface Pin {
  id: string
  lat: number
  lng: number
  title: string
  record: Record<string, unknown>
}

// Fields rendered in the map popup below the title
const POPUP_SKIP = new Set([
  'id', 'created_at', 'updated_at', 'created_by', 'updated_by',
  'lat', 'long', 'lng', 'latitude', 'longitude',
  'kml_source', 'photos',
])

function PinPopup({ pin }: { pin: Pin }) {
  const r = pin.record
  const photoUrls = r['photos'] ? String(r['photos']).split('\n').filter(Boolean) : []
  const fields = Object.entries(r).filter(
    ([k, v]) => !POPUP_SKIP.has(k) && v != null && v !== ''
  )
  return (
    <div style={{ minWidth: 200, maxWidth: 300, fontSize: 12 }}>
      <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 6 }}>{pin.title}</div>
      {photoUrls.length > 0 && (
        <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', marginBottom: 8 }}>
          {photoUrls.map((url) => (
            <a key={url} href={url.replace('_thumbnail', '_composite_feet')} target="_blank" rel="noopener noreferrer">
              <img src={url} alt="" style={{ width: 72, height: 72, objectFit: 'cover', borderRadius: 4, border: '1px solid #444' }} />
            </a>
          ))}
        </div>
      )}
      <table style={{ borderCollapse: 'collapse', width: '100%' }}>
        <tbody>
          {fields.map(([k, v]) => (
            <tr key={k}>
              <td style={{ color: '#888', paddingRight: 6, paddingBottom: 2, whiteSpace: 'nowrap', verticalAlign: 'top' }}>
                {k.replace(/_/g, ' ')}
              </td>
              <td style={{ paddingBottom: 2 }}>{String(v)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function MapFitBounds({ pins }: { pins: Pin[] }) {
  const map = useMap()
  useEffect(() => {
    if (pins.length === 0) return
    const bounds = L.latLngBounds(pins.map((p) => [p.lat, p.lng]))
    map.fitBounds(bounds, { padding: [40, 40], maxZoom: 14 })
  }, [map, pins])
  return null
}

/**
 * Leaflet caches the map container's size at init time. If the container is
 * hidden or zero-height when MapContainer first mounts (common in dashboards
 * during data load, tab switches, or sidebar toggles), tiles render against
 * the wrong viewport and the map looks blank. Re-invalidate on mount and
 * whenever the container resizes.
 */
function MapAutoResize() {
  const map = useMap()
  useEffect(() => {
    // Initial nudge after layout settles — covers the "container was 0px at
    // mount" case in published portals and freshly-rendered dashboards.
    const t1 = setTimeout(() => map.invalidateSize(), 0)
    const t2 = setTimeout(() => map.invalidateSize(), 200)

    const container = map.getContainer()
    const ro = new ResizeObserver(() => map.invalidateSize())
    ro.observe(container)

    return () => {
      clearTimeout(t1)
      clearTimeout(t2)
      ro.disconnect()
    }
  }, [map])
  return null
}

function MapPins({ pins }: { pins: Pin[] }) {
  return (
    <>
      <MapFitBounds pins={pins} />
      {pins.map((pin) => (
        <Marker key={pin.id} position={[pin.lat, pin.lng]}>
          <Popup maxWidth={320}>
            <PinPopup pin={pin} />
          </Popup>
        </Marker>
      ))}
    </>
  )
}

function useMapPins(
  config: MapConfig,
  orgId: string,
  scopeChain?: ScopeChainEntry[] | null,
  filters?: ColumnFilter[],
) {
  // Offline-aware: online fetches from the server (honoring scope_chain),
  // offline serves the prewarmed corpus. Degrades to normal online behavior in
  // the authoring app where nothing is prewarmed.
  const { records: allRecords, isLoading } = useAllRecordsOfflineAware(orgId, config.table_id, {
    pageSize: 2000,
    scopeChain,
    enabled: !!config.table_id && !!config.lat_field && !!config.lng_field,
  })
  // Host-supplied conditions (a dashboard chart cross-filter) narrow the pins.
  const records = useMemo(() => applyColumnFilters(allRecords, filters), [allRecords, filters])

  const derived = useMemo((): { pins: Pin[]; invalidCount: number; pinByKey: Map<string, [number, number]> } => {
    if (!config.lat_field || !config.lng_field) return { pins: [], invalidCount: 0, pinByKey: new Map() }
    const valid: Pin[] = []
    const pinByKey = new Map<string, [number, number]>()
    let invalidCount = 0
    records.forEach((r, idx) => {
      const lat = parseFloat(String(r[config.lat_field] ?? ''))
      const lng = parseFloat(String(r[config.lng_field] ?? ''))
      if (isNaN(lat) || isNaN(lng)) return
      if (lat < -90 || lat > 90 || lng < -180 || lng > 180) {
        invalidCount++
        return
      }
      const title = config.title_field && r[config.title_field] != null
        ? String(r[config.title_field])
        : '(no title)'
      // Use the record's stable id when present, otherwise its position in
      // the source list — never Math.random, which CodeQL flags as
      // js/insecure-randomness and which would also change every render.
      valid.push({ id: String(r['id'] ?? `__no_id_${idx}`), lat, lng, title, record: r })
      if (config.span_key_field && r[config.span_key_field] != null) {
        pinByKey.set(String(r[config.span_key_field]), [lat, lng])
      }
    })
    return { pins: valid, invalidCount, pinByKey }
  }, [records, config])

  // `recordCount` separates "the table is empty" from "the table has rows but
  // none carry coordinates" — two very different fixes that otherwise render
  // as the same blank map.
  return { ...derived, isLoading, recordCount: records.length }
}

function useMapSpans(
  config: MapConfig,
  orgId: string,
  pinByKey: Map<string, [number, number]>,
) {
  const { records: spanRecords } = useAllRecordsOfflineAware(orgId, config.spans_table_id ?? '', {
    // The records endpoint rejects limit > 2000 (records.py: le=2000), so
    // asking for more 422s and silently drops every span line.
    pageSize: 2000,
    enabled: !!config.spans_table_id && !!config.span_from_field && !!config.span_to_field && pinByKey.size > 0,
  })

  return useMemo((): Array<[[number, number], [number, number]]> => {
    if (!config.span_from_field || !config.span_to_field) return []
    const lines: Array<[[number, number], [number, number]]> = []
    spanRecords.forEach((r) => {
      const fromKey = String(r[config.span_from_field!] ?? '')
      const toKey = String(r[config.span_to_field!] ?? '')
      const from = pinByKey.get(fromKey)
      const to = pinByKey.get(toKey)
      if (from && to) lines.push([from, to])
    })
    return lines
  }, [spanRecords, config, pinByKey])
}

function MapSpans({ lines, color }: { lines: Array<[[number, number], [number, number]]>; color: string }) {
  return (
    <>
      {lines.map((positions, i) => (
        <Polyline key={i} positions={positions} color={color} weight={2} opacity={0.75} />
      ))}
    </>
  )
}

// ── Embeddable map widget (used by dashboard) ─────────────────────────────────

export function MapWidget({ config, orgId, appId, scopeChain, filters }: {
  config: MapConfig
  orgId: string
  /** Scopes the basemap lookup — the provider and key are per app. */
  appId?: string
  scopeChain?: ScopeChainEntry[] | null
  /** Conditions injected by the host — a chart cross-filter on a dashboard. */
  filters?: ColumnFilter[]
}) {
  const center: [number, number] = [config.center_lat ?? 20, config.center_lng ?? 0]
  const { pins, invalidCount, pinByKey, isLoading, recordCount } =
    useMapPins(config, orgId, scopeChain, filters)
  const spanLines = useMapSpans(config, orgId, pinByKey)
  const spanColor = (config.span_color as string | undefined) ?? '#60a5fa'
  const [tilesDegraded, setTilesDegraded] = useState(false)

  // A map with nothing on it must say which nothing. Three blanks that look
  // identical and need completely different fixes: still loading, no rows at
  // all, rows but no coordinates on any of them.
  const notice = isLoading
    ? null
    : recordCount === 0
      ? 'No records to map.'
      : pins.length === 0
        ? `No records have values in ‘${config.lat_field}’ / ‘${config.lng_field}’.`
        : null

  return (
    <div className="relative h-full w-full">
      {invalidCount > 0 && (
        <div className="absolute top-2 left-1/2 -translate-x-1/2 z-[1000] flex items-center gap-2 rounded-md bg-destructive/90 px-3 py-1.5 text-xs text-destructive-foreground shadow">
          <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
          {invalidCount} record{invalidCount !== 1 ? 's' : ''} skipped — latitude must be −90 to 90, longitude −180 to 180
        </div>
      )}
      {notice && (
        <div className="absolute top-2 left-1/2 -translate-x-1/2 z-[1000] flex items-center gap-2 rounded-md bg-card/95 border border-border px-3 py-1.5 text-xs text-muted-foreground shadow">
          <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
          {notice}
        </div>
      )}
      {tilesDegraded && (
        <div className="absolute bottom-2 left-1/2 -translate-x-1/2 z-[1000] flex items-center gap-2 rounded-md bg-card/95 border border-border px-3 py-1.5 text-xs text-muted-foreground shadow">
          <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
          Basemap unavailable — showing OpenStreetMap. Check App Settings → Basemap.
        </div>
      )}
      <MapContainer
        center={center}
        zoom={config.zoom ?? 4}
        style={{ height: '100%', width: '100%' }}
        className="z-0"
      >
        <MapAutoResize />
        <ThemedTileLayer appId={appId} onDegrade={() => setTilesDegraded(true)} />
        {spanLines.length > 0 && <MapSpans lines={spanLines} color={spanColor} />}
        {config.table_id && config.lat_field && config.lng_field && (
          <MapPins pins={pins} />
        )}
      </MapContainer>
    </div>
  )
}

// ── Main page ─────────────────────────────────────────────────────────────────

export function MapBuilderPage() {
  const { orgId, appId, mapId } = useParams<{ orgId: string; appId: string; mapId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()

  const { data: report, isLoading } = useQuery({
    queryKey: ['report', mapId],
    queryFn: () => reportsApi.get(orgId!, appId!, mapId!),
    enabled: !!mapId,
  })

  const { data: tables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const [name, setName] = useState('')
  const [config, setConfig] = useState<MapConfig>({
    table_id: '',
    lat_field: '',
    lng_field: '',
    title_field: '',
    zoom: 4,
    center_lat: 20,
    center_lng: 0,
  })

  useEffect(() => {
    if (!report) return
    setName(report.name)
    const cfg = report.config as Partial<MapConfig>
    setConfig({
      table_id: cfg.table_id ?? '',
      lat_field: cfg.lat_field ?? '',
      lng_field: cfg.lng_field ?? '',
      title_field: cfg.title_field ?? '',
      color_field: cfg.color_field,
      zoom: cfg.zoom ?? 4,
      center_lat: cfg.center_lat ?? 20,
      center_lng: cfg.center_lng ?? 0,
    })
  }, [report])

  const saveMutation = useMutation({
    mutationFn: () => reportsApi.update(orgId!, appId!, mapId!, { name, config }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['report', mapId] }),
  })

  // Fields for selected table
  const { data: tableInfo } = useQuery({
    queryKey: ['table', config.table_id],
    queryFn: () => tablesApi.get(orgId!, config.table_id),
    enabled: !!orgId && !!config.table_id,
    staleTime: 60_000,
  })
  const fields = tableInfo?.fields ?? []
  const fieldOptions = fields.map((f) => ({ value: f.name, label: f.name }))

  const tableOptions = tables.map((t) => ({ value: t.id, label: t.name }))

  const set = <K extends keyof MapConfig>(key: K, value: MapConfig[K]) =>
    setConfig((prev) => ({ ...prev, [key]: value }))

  const center: [number, number] = [config.center_lat ?? 20, config.center_lng ?? 0]
  const { pins: previewPins, invalidCount: previewInvalidCount } = useMapPins(config, orgId!)

  if (isLoading) {
    return <div className="flex items-center justify-center h-40 text-sm text-muted-foreground">Loading…</div>
  }

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="flex items-center gap-3 px-4 py-2 border-b border-border bg-surface shrink-0">
        <button
          onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/maps`)}
          className="p-1.5 rounded text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        <MapIcon className="h-4 w-4 text-info shrink-0" />
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          className="flex-1 bg-transparent text-sm font-medium text-foreground outline-none placeholder:text-muted-foreground"
          placeholder="Map name…"
        />
        <Button size="sm" onClick={() => saveMutation.mutate()} isLoading={saveMutation.isPending}>
          <Save className="h-3.5 w-3.5" />
          Save
        </Button>
      </div>

      {/* Body */}
      <div className="flex flex-1 min-h-0 overflow-hidden">
        {/* Config panel */}
        <aside className="w-72 shrink-0 border-r border-border bg-surface overflow-y-auto p-4 space-y-4">
          <div>
            <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/60 mb-3">
              Data Source
            </p>
            <Select
              label="Table"
              value={config.table_id}
              onValueChange={(v) => set('table_id', v)}
              options={tableOptions}
              placeholder="Select a table…"
            />
          </div>

          {config.table_id && (
            <div className="space-y-3">
              <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/60">
                Fields
              </p>
              <Select
                label="Latitude field"
                value={config.lat_field}
                onValueChange={(v) => set('lat_field', v)}
                options={fieldOptions}
                placeholder="Select field…"
              />
              <Select
                label="Longitude field"
                value={config.lng_field}
                onValueChange={(v) => set('lng_field', v)}
                options={fieldOptions}
                placeholder="Select field…"
              />
              <Select
                label="Title field"
                value={config.title_field}
                onValueChange={(v) => set('title_field', v)}
                options={fieldOptions}
                placeholder="Select field…"
              />
              <Select
                label="Color field (optional)"
                value={config.color_field ?? '__none__'}
                onValueChange={(v) => set('color_field', v === '__none__' ? undefined : v)}
                options={[{ value: '__none__', label: 'None' }, ...fieldOptions]}
                placeholder="None"
              />
            </div>
          )}

          <div className="space-y-3">
            <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/60">
              Default View
            </p>
            <div>
              <label className="block text-xs font-medium text-foreground mb-1">
                Zoom <span className="text-muted-foreground font-normal">({config.zoom})</span>
              </label>
              <input
                type="range"
                min={1}
                max={18}
                value={config.zoom ?? 4}
                onChange={(e) => set('zoom', Number(e.target.value))}
                className="w-full accent-info"
              />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <Input
                label="Center lat"
                type="number"
                step="any"
                value={config.center_lat ?? 20}
                onChange={(e) => set('center_lat', Number(e.target.value))}
              />
              <Input
                label="Center lng"
                type="number"
                step="any"
                value={config.center_lng ?? 0}
                onChange={(e) => set('center_lng', Number(e.target.value))}
              />
            </div>
          </div>

          {(!config.lat_field || !config.lng_field) && config.table_id && (
            <p className={cn('text-xs text-muted-foreground bg-muted/40 rounded-md p-3')}>
              Select Latitude and Longitude fields to see pins on the map.
            </p>
          )}
        </aside>

        {/* Map */}
        <main className="relative flex-1 overflow-hidden">
          {previewInvalidCount > 0 && (
            <div className="absolute top-2 left-1/2 -translate-x-1/2 z-[1000] flex items-center gap-2 rounded-md bg-destructive/90 px-3 py-1.5 text-xs text-destructive-foreground shadow">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
              {previewInvalidCount} record{previewInvalidCount !== 1 ? 's' : ''} skipped — latitude must be −90 to 90, longitude −180 to 180
            </div>
          )}
          <MapContainer
            center={center}
            zoom={config.zoom ?? 4}
            style={{ height: '100%', width: '100%' }}
            className="z-0"
          >
            <MapAutoResize />
            <ThemedTileLayer appId={appId} />
            <MapViewSync center={center} zoom={config.zoom ?? 4} />
            {config.table_id && config.lat_field && config.lng_field && (
              <MapPins pins={previewPins} />
            )}
          </MapContainer>
        </main>
      </div>
    </div>
  )
}
