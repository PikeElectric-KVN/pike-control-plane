import { useEffect, useState, type CSSProperties } from 'react'
import { statusHue, stringToBadgeStyle } from '@/pages/tables/views/viewUtils'

/**
 * Shared helpers for rendering a data value as a colored status chip.
 *
 * Two sources of color, in priority order:
 *   1. A configured `color` on the Lookup option (authored in the Lookups page).
 *   2. For values with no configured color: a meaning color when the words
 *      say what it is (Success green, Failed red, Pending amber — statusHue),
 *      else a stable hash of the value so a column still gets *some* color.
 */

/** Tracks the `dark` class on <html>. Theme is toggled by adding/removing that
 *  class, so a MutationObserver is the only way to react to it. */
export function useIsDarkMode(): boolean {
  const [isDark, setIsDark] = useState(
    () => document.documentElement.classList.contains('dark'),
  )
  useEffect(() => {
    const observer = new MutationObserver(() =>
      setIsDark(document.documentElement.classList.contains('dark')),
    )
    observer.observe(document.documentElement, { attributeFilter: ['class'] })
    return () => observer.disconnect()
  }, [])
  return isDark
}

/**
 * Turn a palette hex into a chip background by appending an alpha suffix, so
 * the same stored color reads correctly on both themes: a heavier tint on dark
 * (where the pale palette would otherwise glare) and a light wash on light.
 *
 * Text stays `currentColor` rather than a computed contrast color — a tint this
 * weak keeps the normal foreground readable, which is what the report row
 * color-coding has done since it shipped.
 */
export function tintStyle(hex: string, isDark: boolean): CSSProperties {
  return { backgroundColor: hex + (isDark ? '7a' : '2a') }
}

/**
 * Zero-config fallback for values with no configured color. Reuses the stable
 * hue hash the card views (Kanban / Calendar / Gallery) already use, so the
 * same value gets the same color across the whole product.
 *
 * `stringToBadgeStyle` only produces the dark-theme pair (dark bg / light text),
 * so the light-theme pair is derived from the same hue here.
 */
export function fallbackTint(value: string, isDark: boolean): CSSProperties {
  if (isDark) return stringToBadgeStyle(value)
  // Status words get their meaning colour (green / red / amber / blue / grey)
  // before any hash — see statusHue.
  const meaning = statusHue(value)
  if (meaning === -1) return { background: 'hsl(220, 14%, 93%)', color: 'hsl(220, 9%, 35%)' }
  let hue: number
  if (meaning != null) {
    hue = meaning
  } else {
    let hash = 0
    for (let i = 0; i < value.length; i++) hash = value.charCodeAt(i) + ((hash << 5) - hash)
    hue = Math.abs(hash) % 360
  }
  return { background: `hsl(${hue}, 70%, 92%)`, color: `hsl(${hue}, 45%, 28%)` }
}

/** Resolve the chip style for one value: configured color wins, hash otherwise. */
export function chipStyle(
  value: string,
  color: string | null | undefined,
  isDark: boolean,
): CSSProperties {
  return color ? tintStyle(color, isDark) : fallbackTint(value, isDark)
}
