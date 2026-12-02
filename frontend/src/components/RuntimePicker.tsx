import { useQuery } from '@tanstack/react-query'
import { Select } from '@/components/ui/select'
import { runtimesApi } from '@/api/runtimes'

const AUTO_VALUE = '__auto__'

interface RuntimePickerProps {
  orgId: string | undefined
  value: string | null
  onChange: (id: string | null) => void
  label?: string
  disabled?: boolean
  /** Optional helper text shown under the label */
  description?: string
}

export function RuntimePicker({ orgId, value, onChange, label = 'Runtime', disabled, description }: RuntimePickerProps) {
  const { data: runtimes = [] } = useQuery({
    queryKey: ['runtimes', orgId],
    queryFn: () => runtimesApi.list(orgId!),
    enabled: !!orgId,
    staleTime: 60_000,
  })

  const options = [
    { value: AUTO_VALUE, label: 'Auto' },
    ...runtimes.map((r) => ({
      value: r.id,
      label: `${r.name}${r.is_default ? ' · default' : ''}${r.status === 'offline' ? ' · offline' : ''}`,
    })),
  ]

  return (
    <div className="space-y-1">
      <Select
        label={label}
        value={value ?? AUTO_VALUE}
        onValueChange={(v) => onChange(v === AUTO_VALUE ? null : v)}
        options={options}
        disabled={disabled}
      />
      {description && <p className="text-[11px] text-muted-foreground">{description}</p>}
    </div>
  )
}
