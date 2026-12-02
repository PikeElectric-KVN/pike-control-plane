import * as SelectPrimitive from '@radix-ui/react-select'
import { Check, ChevronDown, ChevronUp } from 'lucide-react'
import { cn } from '@/utils/cn'

export interface SelectOption {
  value: string
  label: string
  disabled?: boolean
}

export interface SelectOptionGroup {
  label: string
  options: SelectOption[]
}

export interface SelectProps {
  value?: string
  onValueChange?: (value: string) => void
  /** Flat option list. Ignored when `groups` is provided. */
  options?: SelectOption[]
  /** Grouped options — renders a label header above each group's items. */
  groups?: SelectOptionGroup[]
  placeholder?: string
  label?: string
  error?: string
  disabled?: boolean
  className?: string
}

export function Select({
  value,
  onValueChange,
  options,
  groups,
  placeholder = 'Select...',
  label,
  error,
  disabled,
  className,
}: SelectProps) {
  return (
    <div className="flex flex-col gap-1.5">
      {label && <label className="text-sm font-medium text-foreground">{label}</label>}
      <SelectPrimitive.Root value={value} onValueChange={onValueChange} disabled={disabled}>
        <SelectPrimitive.Trigger
          className={cn(
            'flex h-9 w-full items-center justify-between gap-2 rounded-md border border-input bg-transparent px-3 py-2 text-sm',
            'text-foreground placeholder:text-muted-foreground overflow-hidden whitespace-nowrap',
            'focus:outline-none focus:ring-2 focus:ring-ring',
            'disabled:cursor-not-allowed disabled:opacity-50',
            error && 'border-destructive',
            className,
          )}
        >
          <SelectPrimitive.Value placeholder={placeholder} className="truncate" />
          <SelectPrimitive.Icon className="shrink-0">
            <ChevronDown className="h-4 w-4 text-muted-foreground" />
          </SelectPrimitive.Icon>
        </SelectPrimitive.Trigger>
        <SelectPrimitive.Portal>
          <SelectPrimitive.Content
            className="relative z-50 min-w-[8rem] overflow-hidden rounded-md border border-border bg-popover text-popover-foreground shadow-md"
            position="popper"
            sideOffset={4}
            avoidCollisions
            collisionPadding={8}
          >
            <SelectPrimitive.ScrollUpButton className="flex items-center justify-center py-1 text-muted-foreground">
              <ChevronUp className="h-3.5 w-3.5" />
            </SelectPrimitive.ScrollUpButton>
            <SelectPrimitive.Viewport
              className="p-1"
              style={{ maxHeight: 'min(var(--radix-select-content-available-height, 300px), 300px)', overflowY: 'auto' }}
            >
              {groups
                ? groups.map((group) => (
                    <SelectPrimitive.Group key={group.label}>
                      <SelectPrimitive.Label className="px-2 py-1 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                        {group.label}
                      </SelectPrimitive.Label>
                      {group.options.map((opt) => (
                        <SelectItem key={opt.value} opt={opt} />
                      ))}
                    </SelectPrimitive.Group>
                  ))
                : (options ?? []).map((opt) => <SelectItem key={opt.value} opt={opt} />)}
            </SelectPrimitive.Viewport>
            <SelectPrimitive.ScrollDownButton className="flex items-center justify-center py-1 text-muted-foreground">
              <ChevronDown className="h-3.5 w-3.5" />
            </SelectPrimitive.ScrollDownButton>
          </SelectPrimitive.Content>
        </SelectPrimitive.Portal>
      </SelectPrimitive.Root>
      {error && <p className="text-xs text-destructive">{error}</p>}
    </div>
  )
}

function SelectItem({ opt }: { opt: SelectOption }) {
  return (
    <SelectPrimitive.Item
      value={opt.value}
      disabled={opt.disabled}
      className={cn(
        'relative flex cursor-pointer select-none items-center rounded px-2 py-1.5 text-sm outline-none',
        'data-[highlighted]:bg-accent data-[highlighted]:text-accent-foreground',
        'data-[disabled]:pointer-events-none data-[disabled]:opacity-50',
      )}
    >
      <SelectPrimitive.ItemText>{opt.label}</SelectPrimitive.ItemText>
      <SelectPrimitive.ItemIndicator className="ml-auto">
        <Check className="h-3.5 w-3.5" />
      </SelectPrimitive.ItemIndicator>
    </SelectPrimitive.Item>
  )
}
