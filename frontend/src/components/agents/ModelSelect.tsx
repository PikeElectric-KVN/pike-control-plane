/**
 * Model picker for agents and workflow agent steps. The options come from the
 * app's AI provider (App Settings → Integrations → AI Provider): live from
 * Anthropic, or the deployments configured for Azure AI Foundry. "App default"
 * (empty value) follows whatever the provider default is, now and later.
 */
import { useQuery } from '@tanstack/react-query'
import { aiApi } from '@/api/ai'

export function ModelSelect({
  appId, value, onChange, disabled, className, tier = 'smart',
}: {
  appId: string | undefined
  value: string
  onChange: (v: string) => void
  disabled?: boolean
  className?: string
  /** Which default an empty value means here: agents use the smart tier, raw
   *  workflow LLM steps the fast one. */
  tier?: 'smart' | 'fast'
}) {
  const { data } = useQuery({
    queryKey: ['app-models', appId],
    queryFn: () => aiApi.getAppModels(appId!),
    enabled: !!appId,
    staleTime: 5 * 60_000,
  })
  const choices = data?.choices ?? []
  const def = tier === 'fast' ? data?.fast_default : data?.default
  const known = !value || choices.some((c) => c.value === value)
  const onFoundry = data?.provider?.startsWith('azure')

  return (
    <div className="space-y-1">
      <select
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value)}
        className={className ?? 'h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-ring disabled:opacity-60'}
      >
        <option value="">App default{def ? ` (${def})` : ''}</option>
        {choices.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
        {!known && <option value={value}>{value} — not available, uses the default</option>}
      </select>
      {data?.source === 'unconfigured' && (
        <p className="text-[11px] text-warning">No AI provider is set up for this app (App Settings → Integrations → AI Provider).</p>
      )}
      {onFoundry && choices.length < 2 && (
        <p className="text-[11px] text-muted-foreground">
          Only one Foundry deployment is configured. Add more under App Settings → Integrations → AI Provider → Other deployments to choose per agent.
        </p>
      )}
      {!known && (
        <p className="text-[11px] text-warning">
          “{value}” isn't offered by this app's AI provider, so the default is used. Pick one from the list.
        </p>
      )}
    </div>
  )
}
