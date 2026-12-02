import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, ChevronDown, Loader2 } from 'lucide-react'
import { aiApi, type BuilderModel } from '@/api/ai'
import { cn } from '@/utils/cn'

/** The App Builder's model, as a header dropdown.
 *
 *  The App Builder is a *system* agent: one row shared by every app, so its
 *  `model` column is neither editable nor app-specific — the header used to
 *  print it and was wrong on every Azure Foundry app, where requests route by
 *  deployment name instead. This reads the server's resolved answer (the same
 *  call the agent loop makes) and writes the choice to `apps.config`.
 *
 *  The strings are provider-shaped: model ids on Anthropic, deployment names on
 *  Foundry. Foundry exposes no API that lists a resource's deployments, so its
 *  options are whatever the user registered under Integrations → AI Provider.
 */
export function BuilderModelPicker({ appId }: { appId: string }) {
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)

  const { data, isError } = useQuery({
    queryKey: ['builder-model', appId],
    queryFn: () => aiApi.getBuilderModel(appId),
    // 403 for a portal-only member and 503 for an unconfigured provider are
    // both permanent for this session — retrying just delays the fallback.
    retry: false,
    staleTime: 60_000,
  })

  const mutation = useMutation({
    mutationFn: (model: string | null) => aiApi.setBuilderModel(appId, model),
    onSuccess: (next: BuilderModel) => {
      qc.setQueryData(['builder-model', appId], next)
      setOpen(false)
    },
  })

  // No provider configured, or no permission to see it: say nothing rather
  // than render an empty control. The chat itself reports the real error.
  if (isError || !data) return null

  // One option and it's already selected — a dropdown would be a lie.
  const fixed = data.choices.length < 2

  return (
    <div className="relative">
      <button
        type="button"
        disabled={fixed || mutation.isPending}
        onClick={() => setOpen((v) => !v)}
        title={
          fixed
            ? `The App Builder uses ${data.current}. Add more deployments under App Settings → Integrations → AI Provider to choose.`
            : 'Change the model the App Builder uses for this app'
        }
        className={cn(
          'flex items-center gap-0.5 max-w-[14rem] rounded px-1 py-0.5 text-[10px] text-muted-foreground transition-colors',
          !fixed && 'hover:bg-muted/50 hover:text-foreground',
        )}
      >
        <span className="truncate">{data.current}</span>
        {mutation.isPending
          ? <Loader2 className="h-3 w-3 shrink-0 animate-spin" />
          : !fixed && <ChevronDown className="h-3 w-3 shrink-0" />}
      </button>

      {open && (
        <>
          <div className="fixed inset-0 z-10" onClick={() => setOpen(false)} />
          <div className="absolute left-0 top-full mt-1 z-20 w-64 rounded-md border border-border bg-popover shadow-lg p-1">
            <p className="px-2 py-1 text-[10px] font-semibold uppercase tracking-widest text-muted-foreground">
              {data.provider === 'anthropic' ? 'Model' : 'Deployment'}
            </p>
            {data.choices.map((m) => (
              <button
                key={m}
                onClick={() => mutation.mutate(m)}
                className="w-full flex items-center gap-2 rounded px-2 py-1.5 text-left hover:bg-accent hover:text-accent-foreground transition-colors"
              >
                <Check
                  className={cn('h-3 w-3 shrink-0', m === data.current ? 'opacity-100' : 'opacity-0')}
                />
                <span className="text-xs truncate">{m}</span>
              </button>
            ))}
            {/* Only offered once a choice has actually been made — otherwise
                it would sit there as a no-op. */}
            {data.is_override && (
              <button
                onClick={() => mutation.mutate(null)}
                className="w-full rounded px-2 py-1.5 pl-7 text-left text-[11px] text-muted-foreground hover:bg-accent hover:text-accent-foreground transition-colors"
              >
                Reset to provider default
              </button>
            )}
            <p className="px-2 py-1.5 text-[10px] leading-snug text-muted-foreground border-t border-border mt-1">
              Applies to the App Builder in this app, for everyone.
            </p>
          </div>
        </>
      )}
    </div>
  )
}
