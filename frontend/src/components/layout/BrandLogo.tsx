import { useTheme } from 'next-themes'
import { cn } from '@/utils/cn'
import { isLightTheme } from '@/lib/themes'

// The KBase brand: the "KBASE" wordmark, or the "K" mark alone where space is
// tight. Both are badges with their own blue background, so they read the same
// on the light and dark themes. Files in public/brand/.
export function BrandLogo({ variant = 'wordmark', className }: {
  variant?: 'wordmark' | 'mark'
  className?: string
}) {
  return variant === 'mark'
    ? <img src="/brand/kbase-mark.png" alt="KBase" className={cn('h-7 w-7 shrink-0', className)} />
    : <img src="/brand/kbase-wordmark.png" alt="KBase" className={cn('h-7 w-auto shrink-0', className)} />
}

/** The class that puts a subtree on the brand palette — the default Light or
 *  Dark theme, matching the user's mode — whatever theme they picked. For the
 *  sign-in pages, which should look like KBase rather than like a preference
 *  (a saved "Rose" made the login page pink). */
export function useBrandThemeClass(): string {
  const { resolvedTheme } = useTheme()
  return isLightTheme(resolvedTheme) ? 'light' : 'dark'
}
