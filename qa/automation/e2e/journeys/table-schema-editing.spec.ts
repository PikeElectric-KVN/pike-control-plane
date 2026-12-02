import { test, expect, request as pwRequest, type APIRequestContext, type Page } from '@playwright/test'

/**
 * Journey: table schema editor — the Edit Field modal is STAGE-ONLY. Modal
 * "Save Changes" must never fire HTTP (the old direct PATCH 404'd on staged
 * new fields with temp `__new_*` ids); only the Schema tab's "Save changes"
 * bar button commits the batch. Also covers discarding staged modal edits.
 *
 * Seeding is API-first (same recipe as data-grid-editing.spec.ts): the e2e
 * phase boots the backend with SUPER_ADMIN_EMAILS=superadmin@test.com, so this
 * spec registers/logs in as that user and provisions a fresh org → app →
 * table with two text fields per worker. Auth is injected via localStorage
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
}

let seed: Seed

async function post(ctx: APIRequestContext, path: string, token: string | null, data: unknown) {
  // The backend commits in get_db teardown, which runs AFTER the response is
  // sent — a fast client can POST a child resource before its parent's commit
  // lands (FK violation). Nothing was created on failure, so retrying the
  // create after a short wait is safe.
  let res
  for (let attempt = 0; attempt < 3; attempt++) {
    res = await ctx.post(`${API}${path}`, {
      data,
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
    if (res.ok()) return res.json()
    await new Promise((r) => setTimeout(r, 300))
  }
  expect(res!.ok(), `POST ${path} → ${res!.status()}: ${await res!.text().catch(() => '')}`).toBeTruthy()
  return res!.json()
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
  const org = await post(ctx, '/orgs', token, { name: `QA Schema Org ${uniq}`, slug: `qa-schema-${uniq}` })
  const app = await post(ctx, `/orgs/${org.id}/apps`, token, { name: `QA Schema App ${uniq}` })
  const table = await post(ctx, `/apps/${app.id}/tables`, token, { name: `schema_items_${uniq}` })
  await post(ctx, `/tables/${table.id}/fields`, token, { name: 'alpha_col', field_type: 'text', display_order: 1 })
  await post(ctx, `/tables/${table.id}/fields`, token, { name: 'beta_col', field_type: 'text', display_order: 2 })
  seed = { token, orgId: org.id, appId: app.id, tableId: table.id }
  await ctx.dispose()
})

/** Open the table page (Schema tab is the default) and wait for the columns table. */
async function openSchema(page: Page) {
  await page.addInitScript(([token, orgId]) => {
    localStorage.setItem('pike_token', token)
    localStorage.setItem('pike-auth', JSON.stringify({ state: { token, orgId }, version: 0 }))
  }, [seed.token, seed.orgId] as const)
  await page.goto(`/orgs/${seed.orgId}/apps/${seed.appId}/tables/${seed.tableId}`)
  await expect(fieldRow(page, 'alpha_col')).toBeVisible({ timeout: 15_000 })
}

const fieldRow = (page: Page, name: string) =>
  page.getByRole('row').filter({ hasText: name }).first()
const pencilIn = (page: Page, name: string) =>
  fieldRow(page, name).locator('button[title^="Edit field"]')
/** The Edit/Add Field modal (Radix dialog). Scoping matters: the bar button
 *  "Save changes" and the modal button "Save Changes" collide in Playwright's
 *  case-insensitive name matching. */
const dialog = (page: Page) => page.getByRole('dialog')
/** Edit-modal inputs are positional (their labels are sibling elements, not
 *  htmlFor-associated): [0]=Label, [1]=Field Name. Checkboxes are excluded
 *  (FieldCheckbox renders an sr-only input inside a wrapping label). */
const modalNameInput = (page: Page) => dialog(page).locator('input:not([type="checkbox"])').nth(1)
/** A FieldCheckbox toggle in the modal, targeted by its unique hint text.
 *  Click the label (the input is sr-only, 1×1px). */
const modalToggle = (page: Page, hint: string) => dialog(page).locator('label').filter({ hasText: hint })
const UNIQUE_HINT = 'No two records can share the same value'
const REQUIRED_HINT = 'This column cannot be null'
/** Schema-row td order: [0]=name, [1]=type, [2]=NOT NULL, [3]=UNIQUE, [4]=INDEX. */
const rowUniqueBox = (page: Page, name: string) =>
  fieldRow(page, name).locator('td').nth(3).locator('input[type="checkbox"]')
const dirtyBadge = (page: Page) => page.getByText('Unsaved schema changes')
const cleanBadge = (page: Page) => page.getByText('No unsaved changes.')
const barSave = (page: Page) => page.getByRole('button', { name: 'Save changes', exact: true })
const barDiscard = (page: Page) => page.getByRole('button', { name: 'Discard', exact: true })

/** Record every request touching a /fields endpoint (GET list, POST create,
 *  PATCH/DELETE /fields/{id}) as "METHOD url" strings. */
function captureFieldRequests(page: Page): string[] {
  const captured: string[] = []
  page.on('request', (req) => {
    if (req.url().includes('/fields')) captured.push(`${req.method()} ${req.url()}`)
  })
  return captured
}
const mutating = (reqs: string[]) => reqs.filter((r) => /^(POST|PATCH|DELETE) /.test(r))

async function apiFields(page: Page): Promise<Array<Record<string, unknown>>> {
  const res = await page.request.get(`${API}/tables/${seed.tableId}/fields?page_size=100`, {
    headers: { Authorization: `Bearer ${seed.token}` },
  })
  expect(res.ok()).toBeTruthy()
  return (await res.json()).items
}

test.describe('Journey: table schema editor — stage-only Edit Field modal', () => {
  test('bug repro: modal-editing a staged new field fires no HTTP; bar Save creates it with the edit applied', async ({ page }) => {
    await openSchema(page)
    const requests = captureFieldRequests(page)

    // Stage a new column via Add Field.
    await page.getByRole('button', { name: 'Add Field' }).click()
    await dialog(page).getByLabel('Field Name').fill('staged_col')
    await dialog(page).getByRole('button', { name: 'Add column' }).click()
    await expect(dialog(page)).toBeHidden()
    await expect(dirtyBadge(page)).toBeVisible()
    await expect(fieldRow(page, 'staged_col')).toBeVisible()

    // Pencil-edit the staged field and toggle Unique.
    await pencilIn(page, 'staged_col').click()
    await expect(dialog(page)).toContainText('Edit Field: staged_col')
    await modalToggle(page, UNIQUE_HINT).click()

    // Modal Save must stage only — no /fields traffic (the old code PATCHed
    // the temp id and 404'd).
    const before = requests.length
    await dialog(page).getByRole('button', { name: 'Save Changes' }).click()
    await expect(dialog(page)).toBeHidden()
    await page.waitForTimeout(300)
    expect(requests.slice(before)).toEqual([])
    await expect(dirtyBadge(page)).toBeVisible()
    // The staged row reflects the modal edit.
    await expect(rowUniqueBox(page, 'staged_col')).toBeChecked()

    // Bar Save commits: exactly one POST, and never a temp-id URL.
    const [res] = await Promise.all([
      page.waitForResponse((r) => r.request().method() === 'POST' && r.url().includes(`/tables/${seed.tableId}/fields`)),
      barSave(page).click(),
    ])
    expect(res.ok()).toBeTruthy()
    await expect(cleanBadge(page)).toBeVisible()
    expect(requests.filter((r) => r.includes('__new_'))).toEqual([])
    expect(mutating(requests)).toHaveLength(1)

    const created = (await apiFields(page)).find((f) => f.name === 'staged_col')
    expect(created, 'staged_col created on commit').toBeTruthy()
    expect(created!.is_unique).toBe(true)
  })

  test('existing field: modal Save stages (no PATCH); bar Save sends exactly one PATCH', async ({ page }) => {
    await openSchema(page)
    const requests = captureFieldRequests(page)

    await pencilIn(page, 'alpha_col').click()
    await modalNameInput(page).fill('alpha_col_renamed')
    await modalToggle(page, REQUIRED_HINT).click()

    const before = requests.length
    await dialog(page).getByRole('button', { name: 'Save Changes' }).click()
    await expect(dialog(page)).toBeHidden()
    await page.waitForTimeout(300)
    expect(mutating(requests.slice(before))).toEqual([])
    await expect(dirtyBadge(page)).toBeVisible()
    // The row renders the staged rename before any commit.
    await expect(fieldRow(page, 'alpha_col_renamed')).toBeVisible()

    await barSave(page).click()
    await expect(cleanBadge(page)).toBeVisible()
    expect(mutating(requests).filter((r) => r.startsWith('PATCH'))).toHaveLength(1)

    const fields = await apiFields(page)
    const renamed = fields.find((f) => f.name === 'alpha_col_renamed')
    expect(renamed, 'rename committed').toBeTruthy()
    expect(renamed!.is_required).toBe(true)
    expect(fields.find((f) => f.name === 'alpha_col')).toBeFalsy()
  })

  test('discard: staged modal edits are dropped; reopening shows original server values', async ({ page }) => {
    await openSchema(page)
    const requests = captureFieldRequests(page)

    await pencilIn(page, 'beta_col').click()
    await modalToggle(page, UNIQUE_HINT).click()
    await dialog(page).getByRole('button', { name: 'Save Changes' }).click()
    await expect(dialog(page)).toBeHidden()
    await expect(dirtyBadge(page)).toBeVisible()

    await barDiscard(page).click()
    await expect(cleanBadge(page)).toBeVisible()

    // Reopen: the modal seeds from server values again (Unique back off).
    await pencilIn(page, 'beta_col').click()
    await expect(modalToggle(page, UNIQUE_HINT).locator('input')).not.toBeChecked()
    await dialog(page).getByRole('button', { name: 'Cancel' }).click()

    expect(mutating(requests)).toEqual([])
    const beta = (await apiFields(page)).find((f) => f.name === 'beta_col')
    expect(beta!.is_unique).toBe(false)
  })
})
