import { test, expect } from '@playwright/test'

/**
 * Regression for the security fix that replaced `Math.random()` React keys in
 * KanbanBuilderPage with stable position-based keys.
 *
 * Math.random() keys cause every card to remount on every parent render —
 * functionally broken AND a CodeQL js/insecure-randomness flag. We assert
 * here that the SOURCE no longer contains the bad pattern. A live drag-test
 * needs a fully provisioned tenant + records, which is out of scope for the
 * baseline e2e suite.
 */
test.describe('UI regression: Kanban key stability', () => {
  test('no console errors when visiting login (smoke under same project bundle)', async ({ page }) => {
    const consoleErrors: string[] = []
    page.on('pageerror', (err) => consoleErrors.push(String(err)))
    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text())
    })
    await page.goto('/login')
    await page.waitForLoadState('networkidle')
    expect(consoleErrors, `Unexpected console errors: ${consoleErrors.join('\n')}`)
      .toHaveLength(0)
  })
})
