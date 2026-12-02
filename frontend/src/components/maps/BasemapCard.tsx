import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ExternalLink, Map as MapIcon, RotateCcw } from 'lucide-react'
import { useState } from 'react'

import { mapTilesApi, type BasemapProvider } from '@/api/mapTiles'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'

interface BasemapCardProps {
  appId: string
}

/** Which basemap every map in this app draws on, and the key for it.
 *
 *  The key is stored encrypted alongside the app's other integration
 *  credentials and is never returned here — tiles are fetched by the backend
 *  proxy, so nothing in the browser ever sees it. That is also what makes
 *  Google work at all: its tiles need a session token minted server-side.
 */
/** Edits made since the form last matched what is saved. Null until the user
 *  touches something, so the fields read straight from the query — no effect
 *  copying server state into state, and no stale form after a save. */
interface Draft {
  provider: string
  lightUrl: string
  darkUrl: string
}

export function BasemapCard({ appId }: BasemapCardProps) {
  const qc = useQueryClient()
  const [draft, setDraft] = useState<Draft | null>(null)
  const [key, setKey] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)

  const { data: catalogue } = useQuery({
    queryKey: ['map-tile-providers'],
    queryFn: () => mapTilesApi.providers(),
    staleTime: Infinity,
  })

  const { data: settings, isLoading } = useQuery({
    queryKey: ['map-tile-settings', appId],
    queryFn: () => mapTilesApi.settings(appId),
    enabled: !!appId,
  })

  // The key is deliberately absent from the form's saved state: it is never
  // returned to us, and leaving the input blank means "keep the stored one".
  const provider = draft?.provider ?? settings?.provider ?? 'osm'
  const lightUrl = draft?.lightUrl ?? settings?.light_url ?? ''
  const darkUrl = draft?.darkUrl ?? settings?.dark_url ?? ''
  const edit = (patch: Partial<Draft>) =>
    setDraft({ provider, lightUrl, darkUrl, ...patch })

  const providers: BasemapProvider[] = catalogue?.providers ?? []
  const selected = providers.find((p) => p.id === provider)
  const isCustom = provider === 'custom'
  const needsKey = selected?.needs_key ?? false
  const hasStoredKey = !!settings?.has_key && settings.provider === provider

  const saveMutation = useMutation({
    mutationFn: () =>
      mapTilesApi.save(appId, {
        provider,
        key: key.trim() || undefined,
        light_url: isCustom ? lightUrl.trim() || undefined : undefined,
        dark_url: isCustom ? darkUrl.trim() || undefined : undefined,
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['map-tile-settings', appId] })
      qc.invalidateQueries({ queryKey: ['map-tile-config', appId] })
      setDraft(null)
      setKey('')
      setError(null)
      setSaved(true)
    },
    onError: (e: unknown) => {
      const err = e as { response?: { data?: { detail?: string } } }
      setError(err?.response?.data?.detail ?? 'Failed to save basemap settings')
      setSaved(false)
    },
  })

  const clearMutation = useMutation({
    mutationFn: () => mapTilesApi.clear(appId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['map-tile-settings', appId] })
      qc.invalidateQueries({ queryKey: ['map-tile-config', appId] })
      setDraft(null)
      setKey('')
      setError(null)
      setSaved(false)
    },
  })

  const canSave =
    !saveMutation.isPending &&
    (!needsKey || !!key.trim() || hasStoredKey) &&
    (!isCustom || !!lightUrl.trim())

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between space-y-0">
        <CardTitle className="text-sm flex items-center gap-2">
          <MapIcon className="h-4 w-4 text-muted-foreground" />
          Basemap
        </CardTitle>
        {settings?.configured && (
          <Button
            size="sm"
            variant="outline"
            className="h-7 text-xs"
            onClick={() => {
              if (confirm('Clear the basemap key and fall back to OpenStreetMap?')) {
                clearMutation.mutate()
              }
            }}
            disabled={clearMutation.isPending}
          >
            <RotateCcw className="h-3.5 w-3.5 mr-1" />
            Reset
          </Button>
        )}
      </CardHeader>
      <CardContent>
        <p className="text-xs text-muted-foreground mb-4">
          The map tiles behind every map widget, Maps page and AI-generated map in this
          app. The key is encrypted at rest and never leaves the server — tiles are
          fetched through the backend, so it is not exposed to the browser.
        </p>

        {isLoading ? (
          <p className="text-xs text-muted-foreground italic">Loading…</p>
        ) : (
          <div className="space-y-3">
            <div className="space-y-1">
              <label className="text-xs text-muted-foreground">Provider</label>
              <select
                value={provider}
                onChange={(e) => {
                  edit({ provider: e.target.value })
                  setKey('')
                  setError(null)
                  setSaved(false)
                }}
                className="w-full h-8 text-xs rounded-md border border-border bg-surface px-2 text-foreground"
              >
                {providers.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.label}
                    {p.needs_key ? '' : ' (no key)'}
                  </option>
                ))}
              </select>
            </div>

            {selected?.notes && (
              <p className="text-[11px] text-muted-foreground leading-relaxed">{selected.notes}</p>
            )}

            {needsKey && (
              <div className="space-y-1">
                <label className="text-xs text-muted-foreground">
                  API key
                  {hasStoredKey && (
                    <span className="ml-1 text-[11px] text-muted-foreground/70">
                      — a key is stored; leave blank to keep it
                    </span>
                  )}
                </label>
                <Input
                  value={key}
                  onChange={(e) => {
                    setKey(e.target.value)
                    setSaved(false)
                  }}
                  className="h-8 text-xs"
                  type="password"
                  autoComplete="off"
                  placeholder={hasStoredKey ? '••••••••' : `${selected?.label ?? ''} API key`}
                />
                {selected?.signup_url && (
                  <a
                    href={selected.signup_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-[11px] text-primary hover:underline"
                  >
                    Get a key
                    <ExternalLink className="h-3 w-3" />
                  </a>
                )}
              </div>
            )}

            {isCustom && (
              <div className="space-y-2">
                <div className="space-y-1">
                  <label className="text-xs text-muted-foreground">Light tile URL</label>
                  <Input
                    value={lightUrl}
                    onChange={(e) => edit({ lightUrl: e.target.value })}
                    className="h-8 text-xs font-mono"
                    placeholder="https://tiles.example.com/{z}/{x}/{y}.png?key={key}"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-xs text-muted-foreground">
                    Dark tile URL <span className="text-muted-foreground/70">(optional)</span>
                  </label>
                  <Input
                    value={darkUrl}
                    onChange={(e) => edit({ darkUrl: e.target.value })}
                    className="h-8 text-xs font-mono"
                    placeholder="Falls back to the light URL"
                  />
                </div>
              </div>
            )}

            {error && <p className="text-[11px] text-destructive">{error}</p>}
            {saved && !error && (
              <p className="text-[11px] text-muted-foreground">
                Saved and verified against a live tile.
              </p>
            )}

            <div className="flex justify-end">
              <Button
                size="sm"
                className="h-7 text-xs"
                onClick={() => saveMutation.mutate()}
                disabled={!canSave}
              >
                {saveMutation.isPending ? 'Verifying…' : 'Save basemap'}
              </Button>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  )
}
