import { expect, type Page } from '@playwright/test'

/**
 * Toast assertions, scoped to the visible toast.
 *
 * Radix Toast renders each notification twice: the toast you can see, and an
 * off-screen `<span role="status" aria-live="assertive">` copy for screen
 * readers whose text is `Notification <title> <description>`. Both are in the
 * DOM and both are "visible" to Playwright, so a bare
 * `page.getByText('Record saved')` is a strict-mode violation rather than an
 * assertion — it fails whether or not the app did the right thing.
 *
 * `[data-testid="toast"]` is on the Radix Root (frontend/src/components/ui/
 * toaster.tsx), which the announce copy is not inside.
 */
export function toasts(page: Page) {
  return page.getByTestId('toast')
}

/** Assert a toast carrying `text` is on screen. */
export async function expectToast(page: Page, text: string | RegExp, timeout?: number) {
  await expect(toasts(page).filter({ hasText: text }).first()).toBeVisible(
    timeout === undefined ? undefined : { timeout },
  )
}
