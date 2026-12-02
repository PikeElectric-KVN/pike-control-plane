import { defineConfig, devices } from '@playwright/test'
import path from 'node:path'

const reportDir = process.env.PLAYWRIGHT_HTML_REPORT ?? path.resolve(__dirname, '../../results/latest/e2e-report')

// Machine-readable counts alongside the HTML. `summarize.py` reads this; without
// it the run summary can only link to the report, so an e2e phase that failed —
// or never started, which is what a port collision looks like — still renders as
// an innocuous line of prose next to the suites that really did pass.
const jsonReport = process.env.PLAYWRIGHT_JSON_REPORT ?? path.resolve(__dirname, '../../results/latest/e2e-results.json')

// Vite's dev port, overridable because 3000 is a popular port and something
// else on the machine may already hold it. `--strictPort` matters more than the
// number: without it vite silently falls back to 3001, Playwright's readiness
// probe gets a 200 from whatever *is* on 3000, and the whole suite runs against
// an unrelated application.
const port = Number(process.env.PLAYWRIGHT_PORT ?? 3000)

export default defineConfig({
  testDir: '.',
  timeout: 30_000,
  retries: process.env.CI ? 2 : 0,
  workers: process.env.CI ? 1 : undefined,
  reporter: [
    ['html', { outputFolder: reportDir, open: 'never' }],
    ['json', { outputFile: jsonReport }],
    ['list'],
  ],
  use: {
    baseURL: process.env.PLAYWRIGHT_BASE_URL ?? `http://localhost:${port}`,
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
      testMatch: ['smoke/**/*.spec.ts', 'journeys/**/*.spec.ts', 'ui-regression/**/*.spec.ts'],
    },
  ],
  webServer: {
    command: `npm --prefix ../../../frontend run dev -- --port ${port} --strictPort`,
    url: `http://localhost:${port}`,
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
  },
})
