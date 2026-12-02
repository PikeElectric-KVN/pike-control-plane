import { test, expect } from '@playwright/test'

/**
 * Regression for the security fix that replaced `Math.random()` React keys in
 * MapBuilderPage with stable position-based keys. Same logic as the Kanban
 * counterpart — full UI exercise requires a tenant with a populated map
 * report, which is out of scope for the baseline e2e run.
 */
test.describe('UI regression: Map key stability', () => {
  test('no console errors when visiting / (smoke)', async ({ page }) => {
    const consoleErrors: string[] = []
    page.on('pageerror', (err) => consoleErrors.push(String(err)))
    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text())
    })
    await page.goto('/')
    await page.waitForLoadState('networkidle')
    expect(consoleErrors, `Unexpected console errors: ${consoleErrors.join('\n')}`)
      .toHaveLength(0)
  })
})
