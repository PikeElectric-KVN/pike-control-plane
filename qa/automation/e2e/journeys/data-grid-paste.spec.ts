import { test, expect, request as pwRequest, type APIRequestContext, type Page } from '@playwright/test'
import { expectToast } from '../fixtures/toast'

/**
 * Journey: data-grid block editing — range selection, Ctrl+C as TSV, Ctrl+V
 * from a spreadsheet, single-value range fill, read-only/uncoercible skips,
 * and Ctrl+D fill-down.
 *
 * These are the interactions most likely to regress silently: a paste that
 * drops cells looks exactly like a paste that worked, and the clipboard format
 * is only observable from outside the app.
 *
 * Seeding mirrors `data-grid-editing.spec.ts` — API-first as the super admin
 * the e2e phase boots the backend with (qa/run.ps1), auth injected into
 * localStorage before the first navigation.
 *
 * Row order is pinned by sorting on `notes`, which no test writes to. Sorting
 * on `title` would reshuffle the grid the moment a paste committed.
 */

const API = 'http://127.0.0.1:8000/api/v1'
const SUPER_EMAIL = 'superadmin@test.com'
const SUPER_PASSWORD = 'Password123!'

interface Seed {
  token: string
  orgId: string
  appId: string
  tableId: string
  gridBatchId: string
  gridCellId: string
}

let seed: Seed

// Reading the clipboard is a permission, not an API, in Chromium.
test.use({ permissions: ['clipboard-read', 'clipboard-write'] })

async function post(ctx: APIRequestContext, path: string, token: string | null, data: unknown) {
  const res = await ctx.post(`${API}${path}`, {
    data,
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  })
  expect(res.ok(), `POST ${path} → ${res.status()}: ${await res.text().catch(() => '')}`).toBeTruthy()
  return res.json()
}

test.beforeAll(async () => {
  const ctx = await pwRequest.newContext()
  await ctx.post(`${API}/auth/register`, {
    data: { email: SUPER_EMAIL, password: SUPER_PASSWORD, full_name: 'QA Super Admin' },
  })
  const login = await post(ctx, '/auth/login', null, { email: SUPER_EMAIL, password: SUPER_PASSWORD })
  const token = login.access_token as string

  const uniq = Date.now().toString(36)
  const org = await post(ctx, '/orgs', token, { name: `QA Paste Org ${uniq}`, slug: `qa-paste-${uniq}` })
  const app = await post(ctx, `/orgs/${org.id}/apps`, token, { name: `QA Paste App ${uniq}` })
  const table = await post(ctx, `/apps/${app.id}/tables`, token, { name: `paste_items_${uniq}` })
  // Explicit labels: the column-index helper below matches header text, and an
  // unlabelled field would be humanized ("due_date" → "Due Date").
  await post(ctx, `/tables/${table.id}/fields`, token, { name: 'title', label: 'Title', field_type: 'text', is_required: true, display_order: 1 })
  await post(ctx, `/tables/${table.id}/fields`, token, { name: 'qty', label: 'Qty', field_type: 'number', display_order: 2 })
  await post(ctx, `/tables/${table.id}/fields`, token, { name: 'notes', label: 'Notes', field_type: 'text', display_order: 3 })
  for (const [i, title] of ['R1', 'R2', 'R3', 'R4'].entries()) {
    await post(ctx, `/tables/${table.id}/records`, token, { title, qty: i + 1, notes: `n${i + 1}` })
  }

  const hidden = { hidden: true }
  const overrides = {
    id: hidden, created_at: hidden, updated_at: hidden,
    created_by: hidden, updated_by: hidden, created_on: hidden, updated_on: hidden,
    // A read-only column is one of the two reasons a pasted cell is skipped.
    notes: { read_only: true },
  }
  const gridBatch = await post(ctx, `/apps/${app.id}/data-grids`, token, {
    table_id: table.id, name: 'QA Paste Batch Grid', save_mode: 'batch', is_editable: true, column_overrides: overrides,
  })
  const gridCell = await post(ctx, `/apps/${app.id}/data-grids`, token, {
    table_id: table.id, name: 'QA Paste Cell Grid', save_mode: 'cell', is_editable: true, column_overrides: overrides,
  })
  seed = {
    token, orgId: org.id, appId: app.id, tableId: table.id,
    gridBatchId: gridBatch.id, gridCellId: gridCell.id,
  }
  await ctx.dispose()
})

/** Column positions depend on which gutters render (open / select / actions),
 *  so resolve them from the header rather than hard-coding indices. */
async function colIndex(page: Page, label: string): Promise<number> {
  const texts = await page.locator('thead tr').first().locator('th').allTextContents()
  const i = texts.findIndex((t) => t.trim() === label)
  expect(i, `column header "${label}" (got ${JSON.stringify(texts)})`).toBeGreaterThanOrEqual(0)
  return i
}

const cellAt = (page: Page, rowIdx: number, colIdx: number) =>
  page.locator('tbody tr').nth(rowIdx).locator('td').nth(colIdx)

async function openGrid(page: Page, gridId: string) {
  await page.addInitScript(([token, orgId]) => {
    localStorage.setItem('pike_token', token)
    localStorage.setItem('pike-auth', JSON.stringify({ state: { token, orgId }, version: 0 }))
  }, [seed.token, seed.orgId] as const)
  await page.goto(`/orgs/${seed.orgId}/apps/${seed.appId}/data-grids/${gridId}`)
  await expect(page.locator('tbody tr').filter({ hasText: 'R1' }).first()).toBeVisible({ timeout: 15_000 })
  // Server-side sort on the one column no test writes → a fixed row order.
  await page.locator('thead th').filter({ hasText: 'Notes' }).getByTitle('Click to sort').click()
  await expect(page.locator('tbody tr').nth(0)).toContainText('n1')
  await expect(page.locator('tbody tr').nth(3)).toContainText('n4')
}

/** Read the clipboard with line endings normalised to `\n`.
 *
 *  The app writes rows joined by `\n`, but on Windows the system clipboard
 *  stores plain text as CF_UNICODETEXT, which is CRLF-delimited — so what
 *  `readText()` hands back here is `R1\t1\r\nR2\t2` even though the page wrote
 *  `R1\t1\nR2\t2`. That is the OS, not the grid: the same code read back on
 *  Linux CI gives bare `\n`. Asserting on the raw string would make this test
 *  pass or fail depending on which machine ran it, so normalise and keep the
 *  assertion about the thing that actually matters — tab between columns,
 *  one line per row. */
const readClipboard = (page: Page) =>
  page.evaluate(() => navigator.clipboard.readText()).then((t) => t.replace(/\r\n/g, '\n'))
const writeClipboard = (page: Page, text: string) =>
  page.evaluate((t) => navigator.clipboard.writeText(t), text)

/** The unsaved-changes bar's discard button.
 *
 *  Its label is mode-dependent — "Discard all" in batch mode, plain "Discard"
 *  everywhere else (DataGridViewPage.tsx:3626) — so neither a fixed string nor
 *  a bare `/^Discard/` works: the latter also matches the per-row
 *  "Discard this unsaved row" button, which is a strict-mode violation the
 *  moment a row is staged. */
const barDiscard = (page: Page) => page.getByRole('button', { name: /^Discard( all)?$/ })

/** Extend the selection to a second cell — the Shift+Click half of 2.1. */
async function shiftClick(page: Page, rowIdx: number, colIdx: number) {
  await cellAt(page, rowIdx, colIdx).click({ modifiers: ['Shift'] })
}

test.describe('Journey: data-grid paste & block edits', () => {
  test('Ctrl+C on a range copies TSV a spreadsheet can read back as a grid', async ({ page }) => {
    await openGrid(page, seed.gridBatchId)
    const title = await colIndex(page, 'Title')
    const qty = await colIndex(page, 'Qty')

    await cellAt(page, 0, title).click()
    await shiftClick(page, 1, qty)
    await page.keyboard.press('Control+c')

    // Tab between columns, newline between rows — the format Excel and Sheets
    // both paste back as a rectangle rather than as one blob.
    await expect.poll(() => readClipboard(page)).toBe('R1\t1\nR2\t2')
  })

  test('Ctrl+V writes a TSV block anchored at the selected cell', async ({ page }) => {
    await openGrid(page, seed.gridBatchId)
    const title = await colIndex(page, 'Title')
    const qty = await colIndex(page, 'Qty')

    await cellAt(page, 0, title).click()
    await writeClipboard(page, 'P1\t11\nP2\t22')
    await page.keyboard.press('Control+v')

    await expect(cellAt(page, 0, title)).toContainText('P1')
    await expect(cellAt(page, 0, qty)).toContainText('11')
    await expect(cellAt(page, 1, title)).toContainText('P2')
    await expect(cellAt(page, 1, qty)).toContainText('22')
    // Batch mode: four cells pending across two rows, nothing written yet.
    await expect(page.locator('text=4 unsaved changes across 2 rows')).toBeVisible()
    await expectToast(page, 'Pasted 4 cells')

    await barDiscard(page).click()
    await expect(cellAt(page, 0, title)).toContainText('R1')
  })

  test('a single copied value fills the whole selected range', async ({ page }) => {
    await openGrid(page, seed.gridBatchId)
    const title = await colIndex(page, 'Title')

    await cellAt(page, 0, title).click()
    await shiftClick(page, 2, title)
    await writeClipboard(page, 'ZZ')
    await page.keyboard.press('Control+v')

    for (const row of [0, 1, 2]) await expect(cellAt(page, row, title)).toContainText('ZZ')
    // The 4th row was outside the range — a paste never invents rows.
    await expect(cellAt(page, 3, title)).toContainText('R4')

    await barDiscard(page).click()
    await expect(cellAt(page, 0, title)).toContainText('R1')
  })

  test('paste skips read-only columns and values the column cannot hold', async ({ page }) => {
    await openGrid(page, seed.gridBatchId)
    const qty = await colIndex(page, 'Qty')
    const notes = await colIndex(page, 'Notes')
    expect(notes).toBe(qty + 1) // the block below must span both columns

    await cellAt(page, 0, qty).click()
    // "abc" can't be a number and `notes` is read-only — both cells are
    // skipped rather than silently coerced or overwritten.
    await writeClipboard(page, 'abc\tclobbered')
    await page.keyboard.press('Control+v')

    await expectToast(page, 'Nothing to paste')
    await expectToast(page, /2 cells skipped/)
    await expect(cellAt(page, 0, qty)).toContainText('1')
    await expect(cellAt(page, 0, notes)).toContainText('n1')
    // Nothing was written, so the grid stays clean.
    await expect(barDiscard(page)).toHaveCount(0)
  })

  test('Ctrl+D fills the selected cell down the rest of the page', async ({ page }) => {
    await openGrid(page, seed.gridBatchId)
    const title = await colIndex(page, 'Title')

    await cellAt(page, 0, title).click()
    await page.keyboard.press('Control+d')

    await expectToast(page, 'Filled 3 cells')
    for (const row of [1, 2, 3]) await expect(cellAt(page, row, title)).toContainText('R1')

    await barDiscard(page).click()
    await expect(cellAt(page, 1, title)).toContainText('R2')
  })

  test('cell mode: a two-row paste issues one PATCH per row, not one per cell', async ({ page }) => {
    await openGrid(page, seed.gridCellId)
    const title = await colIndex(page, 'Title')
    const qty = await colIndex(page, 'Qty')

    const patches: string[] = []
    page.on('request', (req) => {
      if (req.method() === 'PATCH' && req.url().includes('/records/')) patches.push(req.url())
    })

    await cellAt(page, 0, title).click()
    await writeClipboard(page, 'C1\t91\nC2\t92')
    await page.keyboard.press('Control+v')

    await expect(cellAt(page, 0, title)).toContainText('C1')
    await expect(cellAt(page, 1, qty)).toContainText('92')
    // Four cells, two rows, two requests — the per-row batching in applyBlock.
    await expect.poll(() => patches.length).toBe(2)

    // Committed, not staged: the values survive a reload.
    await page.reload()
    await expect(page.locator('tbody tr').filter({ hasText: 'C1' }).first()).toBeVisible({ timeout: 15_000 })
    await expect(page.locator('tbody tr').filter({ hasText: 'C2' }).first()).toBeVisible()
  })
})
