/**
 * Minimal toast system built on @radix-ui/react-toast.
 *
 * Exposes an imperative `toast(...)` that works from anywhere — including
 * non-React code such as the offline outbox drain — via a module-level
 * subscriber list. Mount <Toaster /> once inside the published portal.
 */
import { useEffect, useState } from 'react'
import * as ToastPrimitive from '@radix-ui/react-toast'
import { X } from 'lucide-react'
import { cn } from '@/utils/cn'

export type ToastVariant = 'default' | 'success' | 'destructive' | 'warning'

export interface ToastOptions {
  title: string
  description?: string
  variant?: ToastVariant
  duration?: number
  /** Optional action button. */
  action?: { label: string; onClick: () => void }
}

interface ToastItem extends ToastOptions {
  id: number
}

let counter = 0
const listeners = new Set<(t: ToastItem) => void>()

/** Fire a toast from anywhere. No-op visually until <Toaster /> is mounted. */
export function toast(opts: ToastOptions): void {
  const item: ToastItem = { id: ++counter, duration: 5000, variant: 'default', ...opts }
  listeners.forEach((l) => l(item))
}

const variantClasses: Record<ToastVariant, string> = {
  default: 'border-border bg-popover text-popover-foreground',
  success: 'border-success/40 bg-popover text-foreground',
  destructive: 'border-destructive/40 bg-popover text-foreground',
  warning: 'border-warning/40 bg-popover text-foreground',
}

export function Toaster() {
  const [items, setItems] = useState<ToastItem[]>([])

  useEffect(() => {
    const onToast = (t: ToastItem) => setItems((prev) => [...prev, t])
    listeners.add(onToast)
    return () => {
      listeners.delete(onToast)
    }
  }, [])

  const remove = (id: number) => setItems((prev) => prev.filter((t) => t.id !== id))

  return (
    <ToastPrimitive.Provider swipeDirection="right">
      {items.map((t) => (
        <ToastPrimitive.Root
          key={t.id}
          // Radix renders every toast twice: this visible one, and an
          // off-screen `role="status" aria-live="assertive"` copy for screen
          // readers, whose text content is "Notification <title> <description>".
          // A bare text query matches both, so the e2e suite scopes toast
          // assertions to this hook (qa/automation/e2e/fixtures/toast.ts).
          data-testid="toast"
          duration={t.duration}
          onOpenChange={(open) => { if (!open) remove(t.id) }}
          className={cn(
            'pointer-events-auto relative flex w-full items-start gap-3 rounded-lg border p-4 shadow-lg',
            'data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-80 data-[swipe=end]:animate-out',
            variantClasses[t.variant ?? 'default'],
          )}
        >
          <div className="flex-1 min-w-0">
            <ToastPrimitive.Title className="text-sm font-medium">{t.title}</ToastPrimitive.Title>
            {t.description && (
              <ToastPrimitive.Description className="mt-0.5 text-xs text-muted-foreground">
                {t.description}
              </ToastPrimitive.Description>
            )}
          </div>
          {t.action && (
            <ToastPrimitive.Action altText={t.action.label} asChild>
              <button
                onClick={t.action.onClick}
                className="shrink-0 rounded-md border border-border px-2.5 py-1 text-xs font-medium text-foreground hover:bg-secondary"
              >
                {t.action.label}
              </button>
            </ToastPrimitive.Action>
          )}
          <ToastPrimitive.Close
            className="shrink-0 text-muted-foreground/60 hover:text-foreground"
            aria-label="Close"
          >
            <X className="h-3.5 w-3.5" />
          </ToastPrimitive.Close>
        </ToastPrimitive.Root>
      ))}
      <ToastPrimitive.Viewport className="fixed bottom-4 left-1/2 z-[100] flex w-[380px] max-w-[calc(100vw-2rem)] -translate-x-1/2 flex-col gap-2 outline-none sm:left-auto sm:right-4 sm:translate-x-0" />
    </ToastPrimitive.Provider>
  )
}
