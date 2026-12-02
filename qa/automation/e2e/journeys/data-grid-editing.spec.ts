import { test, expect, request as pwRequest, type APIRequestContext, type Page } from '@playwright/test'

/**
 * Journey: data-grid editing UX — select-then-edit, typeable date editor,
 * staged-value persistence (draft-wipe regression), record staging (no more
 * empty-stub POSTs), required-field block, duplicate, unsaved-changes guard,
 * and search retention (pinned rows). Covers qa/test-cases/17-data-grids.md.
 *
 * Seeding is API-first: the e2e phase boots the backend with
 * SUPER_ADMIN_EMAILS=superadmin@test.com (qa/run.ps1), so this spec registers/
 * logs in as that user (org creation is super-admin-only) and provisions a
 * fresh org → app → table (title*, qty, due_date) → records → two grids
 * (batch + cell save modes) per worker. Auth is injected via localStorage
 * (pike_token + the pike-auth zustand persist blob) before first navigation.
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
  // Register the super admin (idempotent — ignore "already exists" on re-runs).
  await ctx.post(`${API}/auth/register`, {
    data: { email: SUPER_EMAIL, password: SUPER_PASSWORD, full_name: 'QA Super Admin' },
  })
  const login = await post(ctx, '/auth/login', null, { email: SUPER_EMAIL, password: SUPER_PASSWORD })
  const token = login.access_token as string

  const uniq = Date.now().toString(36)
  const org = await post(ctx, '/orgs', token, { name: `QA Grid Org ${uniq}`, slug: `qa-grid-${uniq}` })
  const app = await post(ctx, `/orgs/${org.id}/apps`, token, { name: `QA Grid App ${uniq}` })
  const table = await post(ctx, `/apps/${app.id}/tables`, token, { name: `grid_items_${uniq}` })
  // Explicit display_order: the fields endpoint sorts by it alone (ties break
  // non-deterministically), and the tests below address columns by position.
  await post(ctx, `/tables/${table.id}/fields`, token, { name: 'title', field_type: 'text', is_required: true, display_order: 1 })
  await post(ctx, `/tables/${table.id}/fields`, token, { name: 'qty', field_type: 'number', display_order: 2 })
  await post(ctx, `/tables/${table.id}/fields`, token, { name: 'due_date', field_type: 'date', display_order: 3 })
  await post(ctx, `/tables/${table.id}/fields`, token, { name: 'sku', field_type: 'text', is_unique: true, display_order: 4 })
  await post(ctx, `/tables/${table.id}/records`, token, { title: 'Alpha', qty: 1, due_date: '2026-01-15', sku: 'SKU-A' })
  await post(ctx, `/tables/${table.id}/records`, token, { title: 'Beta', qty: 2, due_date: '2026-02-20', sku: 'SKU-B' })
  await post(ctx, `/tables/${table.id}/records`, token, { title: 'Gamma', qty: 3, due_date: '2026-03-25', sku: 'SKU-C' })

  // Hide system/audit columns so td positions are deterministic:
  // [0]=select checkbox, [1]=title, [2]=qty, [3]=due_date, [4]=sku, [last]=actions.
  const hidden = { hidden: true }
  const overrides = {
    id: hidden, created_at: hidden, updated_at: hidden,
    created_by: hidden, updated_by: hidden, created_on: hidden, updated_on: hidden,
  }
  const gridBatch = await post(ctx, `/apps/${app.id}/data-grids`, token, {
    table_id: table.id, name: 'QA Batch Grid', save_mode: 'batch', is_editable: true, column_overrides: overrides,
  })
  const gridCell = await post(ctx, `/apps/${app.id}/data-grids`, token, {
    table_id: table.id, name: 'QA Cell Grid', save_mode: 'cell', is_editable: true, column_overrides: overrides,
  })
  seed = {
    token, orgId: org.id, appId: app.id, tableId: table.id,
    gridBatchId: gridBatch.id, gridCellId: gridCell.id,
  }
  await ctx.dispose()
})

async function openGrid(page: Page, gridId: string) {
  await page.addInitScript(([token, orgId]) => {
    localStorage.setItem('pike_token', token)
    localStorage.setItem('pike-auth', JSON.stringify({ state: { token, orgId }, version: 0 }))
  }, [seed.token, seed.orgId] as const)
  await page.goto(`/orgs/${seed.orgId}/apps/${seed.appId}/data-grids/${gridId}`)
  await expect(page.locator('tbody tr').filter({ hasText: 'Alpha' }).first()).toBeVisible({ timeout: 15_000 })
}

const titleCell = (page: Page, rowText: string) =>
  page.locator('tbody tr').filter({ hasText: rowText }).first().locator('td').nth(1)

/** The unsaved-changes bar's discard button.
 *
 *  Its label is mode-dependent — "Discard all" in batch mode, plain "Discard"
 *  everywhere else (DataGridViewPage.tsx:3626) — so neither a fixed string nor
 *  a bare `/^Discard/` works: the latter also matches the per-row
 *  "Discard this unsaved row" button, which is a strict-mode violation the
 *  moment a row is staged. */
const barDiscard = (page: Page) => page.getByRole('button', { name: /^Discard( all)?$/ })
/** The staged-row "new" badge — present exactly while a row is staged. */
const stagedBadge = (page: Page) => page.locator('span[title="Unsaved new record"]')

/** Resolve a row's index while its text is still visible. Once an inline
 *  editor opens, the cell's text is replaced by an <input> (whose value is
 *  not searchable text), so hasText row locators stop matching — anchor by
 *  position instead for any interaction that spans an open editor. */
async function rowIndexByText(page: Page, text: string): Promise<number> {
  const texts = await page.locator('tbody tr').allTextContents()
  const i = texts.findIndex((t) => t.includes(text))
  expect(i, `row containing "${text}"`).toBeGreaterThanOrEqual(0)
  return i
}
const cellAt = (page: Page, rowIdx: number, colIdx: number) =>
  page.locator('tbody tr').nth(rowIdx).locator('td').nth(colIdx)

test.describe('Journey: data-grid editing', () => {
  test('batch mode: re-entering an edited cell shows the staged value, not the server value', async ({ page }) => {
    await openGrid(page, seed.gridBatchId)
    const cell = cellAt(page, await rowIndexByText(page, 'Alpha'), 1)
    await cell.dblclick()
    const input = cell.locator('input')
    await expect(input).toHaveValue('Alpha')
    await input.fill('Alpha edited')
    await input.press('Enter')
    // Staged (not saved) — display shows the staged value.
    await expect(cell).toContainText('Alpha edited')
    // Draft-wipe regression (bug #2): re-open the editor — it must seed from
    // the staged buffer, not resurrect the stale server value.
    await cell.dblclick()
    await expect(cell.locator('input')).toHaveValue('Alpha edited')
    await page.keyboard.press('Escape')
    // Leave the grid clean: discard the pending edit via the save bar.
    await barDiscard(page).click()
  })

  test('single click selects (no editor); typing replaces; double click edits in place', async ({ page }) => {
    await openGrid(page, seed.gridCellId)
    const cell = cellAt(page, await rowIndexByText(page, 'Alpha'), 1)
    await cell.click()
    // Selected: focused td with no editor open.
    await expect(cell).toBeFocused()
    await expect(cell.locator('input')).toHaveCount(0)
    // Typing a character opens the editor with the char as the fresh draft.
    await page.keyboard.press('Z')
    await expect(cell.locator('input')).toHaveValue('Z')
    await page.keyboard.press('Escape')
    // Double click edits with the full current value.
    await cell.dblclick()
    await expect(cell.locator('input')).toHaveValue('Alpha')
    await page.keyboard.press('Escape')
  })

  test('date editor: typed ISO date parses as a LOCAL date (no off-by-one) and persists', async ({ page, request }) => {
    await openGrid(page, seed.gridCellId)
    const cell = cellAt(page, await rowIndexByText(page, 'Beta'), 3)
    await cell.dblclick()
    const input = cell.locator('input')
    await input.fill('2020-09-03')
    await input.press('Enter')
    // A UTC parse would render Sep 2 in any western timezone.
    await expect(cell).toContainText('Sep 3, 2020')
    const res = await request.get(`${API}/tables/${seed.tableId}/records?page_size=100`, {
      headers: { Authorization: `Bearer ${seed.token}` },
    })
    const body = await res.json()
    const beta = (body.items as Array<Record<string, unknown>>).find((r) => r.title === 'Beta')
    expect(String(beta?.due_date)).toContain('2020-09-03')
  })

  test('add record stages a row: save is blocked until required fields are filled, then POSTs', async ({ page }) => {
    await openGrid(page, seed.gridCellId)
    await expect(page.locator('tbody')).toContainText('Gamma')
    const totalBefore = await page.locator('tbody tr').count()
    await page.getByRole('button', { name: 'Add record' }).click()
    await expect(stagedBadge(page)).toHaveCount(1)
    const stagedRow = page.locator('tbody tr').filter({ has: stagedBadge(page) })
    // Save with the required `title` empty → blocked client-side, row stays staged.
    await page.getByRole('button', { name: 'Save all' }).click()
    await expect(stagedRow).toHaveAttribute('title', /Required: title/)
    await expect(stagedBadge(page)).toHaveCount(1)
    // Select the title cell (the Save click moved focus to the bar) and type.
    await stagedRow.locator('td').nth(1).click()
    await page.keyboard.type('Delta')
    await page.keyboard.press('Enter')
    await page.getByRole('button', { name: 'Save all' }).click()
    // Row converts to a real record: badge gone, row visible.
    await expect(stagedBadge(page)).toHaveCount(0)
    await expect(page.locator('tbody tr').filter({ hasText: 'Delta' }).first()).toBeVisible()
    expect(await page.locator('tbody tr').count()).toBe(totalBefore + 1)
  })

  test('cell/row modes: leaving a staged row commits it automatically', async ({ page }) => {
    await openGrid(page, seed.gridCellId)
    await page.getByRole('button', { name: 'Add record' }).click()
    await page.locator('tbody tr').filter({ has: stagedBadge(page) }).locator('td').nth(1).click()
    await page.keyboard.type('Echo')
    await page.keyboard.press('Enter')
    // Click a cell on a different row → row-exit commit fires.
    await titleCell(page, 'Alpha').click()
    await expect(stagedBadge(page)).toHaveCount(0)
    await expect(page.locator('tbody tr').filter({ hasText: 'Echo' }).first()).toBeVisible()
  })

  test('batch mode: staged rows wait for "Save all"', async ({ page }) => {
    await openGrid(page, seed.gridBatchId)
    await page.getByRole('button', { name: 'Add record' }).click()
    await page.locator('tbody tr').filter({ has: stagedBadge(page) }).locator('td').nth(1).click()
    await page.keyboard.type('Foxtrot')
    await page.keyboard.press('Enter')
    // Leaving the row does NOT commit in batch mode.
    await titleCell(page, 'Alpha').click()
    await expect(stagedBadge(page)).toHaveCount(1)
    await expect(page.locator('text=1 new record')).toBeVisible()
    await page.getByRole('button', { name: 'Save all' }).click()
    await expect(stagedBadge(page)).toHaveCount(0)
    await expect(page.locator('tbody tr').filter({ hasText: 'Foxtrot' }).first()).toBeVisible()
  })

  test('discarding staged rows with typed data asks for confirmation', async ({ page }) => {
    await openGrid(page, seed.gridCellId)
    await page.getByRole('button', { name: 'Add record' }).click()
    await page.locator('tbody tr').filter({ has: stagedBadge(page) }).locator('td').nth(1).click()
    await page.keyboard.type('Junk')
    await page.keyboard.press('Enter')
    page.once('dialog', (d) => {
      expect(d.message()).toContain('Discard 1 unsaved new record?')
      void d.accept()
    })
    await barDiscard(page).click()
    await expect(stagedBadge(page)).toHaveCount(0)
    await expect(page.locator('tbody tr').filter({ hasText: 'Junk' })).toHaveCount(0)
  })

  test('unsaved-changes guard: search prompts; Cancel keeps the staged row, OK discards', async ({ page }) => {
    await openGrid(page, seed.gridCellId)
    await page.getByRole('button', { name: 'Add record' }).click()
    await expect(stagedBadge(page)).toHaveCount(1)
    const search = page.getByPlaceholder('Search all columns…')
    // Cancel: the keystroke is swallowed (controlled input) and the row stays.
    page.once('dialog', (d) => {
      expect(d.message()).toContain('unsaved changes')
      void d.dismiss()
    })
    await search.fill('Al')
    await expect(search).toHaveValue('')
    await expect(stagedBadge(page)).toHaveCount(1)
    // OK: discards the staged row and the search applies.
    page.once('dialog', (d) => void d.accept())
    await search.fill('Al')
    await expect(search).toHaveValue('Al')
    await expect(stagedBadge(page)).toHaveCount(0)
  })

  test('duplicate stages an unsaved copy directly under the source row', async ({ page }) => {
    await openGrid(page, seed.gridCellId)
    const alphaRow = page.locator('tbody tr').filter({ hasText: 'Alpha' }).first()
    // Select the row via its checkbox, then Duplicate from the selection bar.
    await alphaRow.locator('td').nth(0).locator('input[type="checkbox"]').check()
    await page.getByRole('button', { name: 'Duplicate 1' }).click()
    await expect(stagedBadge(page)).toHaveCount(1)
    const texts = await page.locator('tbody tr').allTextContents()
    const i = texts.findIndex((t) => t.includes('Alpha'))
    expect(texts[i + 1]).toContain('Alpha') // copied values
    expect(texts[i + 1]).toContain('new')   // staged badge
    // Duplicate clears the selection (the bar closes).
    await expect(page.getByRole('button', { name: /Duplicate \d/ })).toHaveCount(0)
    // Clean up: discard the copy via the bar (copied data → confirm fires).
    page.once('dialog', (d) => void d.accept())
    await barDiscard(page).click()
    await expect(stagedBadge(page)).toHaveCount(0)
  })

  test('unique columns: duplicate leaves them blank; saving a conflicting value is blocked with a cell error', async ({ page }) => {
    await openGrid(page, seed.gridCellId)
    const alphaRow = page.locator('tbody tr').filter({ hasText: 'Alpha' }).first()
    await alphaRow.locator('td').nth(0).locator('input[type="checkbox"]').check()
    await page.getByRole('button', { name: 'Duplicate 1' }).click()
    const stagedRow = page.locator('tbody tr').filter({ has: stagedBadge(page) })
    // The unique sku was NOT copied — the staged cell renders empty.
    await expect(stagedRow.locator('td').nth(4)).toContainText('—')
    // Manually retyping the source's sku is blocked client-side on save.
    await stagedRow.locator('td').nth(4).click()
    await page.keyboard.type('SKU-A')
    await page.keyboard.press('Enter')
    await page.getByRole('button', { name: 'Save all' }).click()
    await expect(stagedRow).toHaveAttribute('title', /Must be unique: sku/)
    await expect(stagedBadge(page)).toHaveCount(1)
    // A fresh value saves fine.
    await stagedRow.locator('td').nth(4).click()
    await page.keyboard.type('SKU-A2')
    await page.keyboard.press('Enter')
    await page.getByRole('button', { name: 'Save all' }).click()
    await expect(stagedBadge(page)).toHaveCount(0)
    await expect(page.locator('tbody tr').filter({ hasText: 'SKU-A2' }).first()).toBeVisible()
  })

  test('a record saved under a non-matching search stays visible (pinned) until the view changes', async ({ page }) => {
    await openGrid(page, seed.gridCellId)
    const search = page.getByPlaceholder('Search all columns…')
    await search.fill('Alpha')
    await expect(page.locator('tbody tr').filter({ hasText: 'Beta' })).toHaveCount(0)
    await page.getByRole('button', { name: 'Add record' }).click()
    const stagedRow = page.locator('tbody tr').filter({ has: stagedBadge(page) })
    await stagedRow.locator('td').nth(1).click()
    await page.keyboard.type('Zulu')
    await page.keyboard.press('Enter')
    await page.getByRole('button', { name: 'Save all' }).click()
    await expect(stagedBadge(page)).toHaveCount(0)
    // "Zulu" doesn't match the active "Alpha" search, but the saved row must
    // not vanish — it renders as a pinned overlay.
    await expect(page.locator('tbody tr').filter({ hasText: 'Zulu' }).first()).toBeVisible()
    await expect(search).toHaveValue('Alpha')
  })
})
