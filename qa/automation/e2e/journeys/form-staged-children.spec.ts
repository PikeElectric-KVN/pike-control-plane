import { test, expect, request as pwRequest, type APIRequestContext, type Page } from '@playwright/test'
import { expectToast } from '../fixtures/toast'

/**
 * Journey: entering a parent record and its child rows in one pass.
 *
 * A form's embedded child grids are scoped by `<fk> === <parent id>`, so in
 * create mode there is no parent to scope by. The grids run in `deferCreate`
 * mode instead: they stage rows and hand them to the form, which POSTs them
 * once its own save returns an id.
 *
 * Two paths matter and neither is observable from a unit test:
 *  - happy: parent + every child land, each child carrying the right FK;
 *  - partial failure: the parent is already committed when a child POST
 *    fails, so the failed rows must come back as staged rows on a now-edit-mode
 *    grid — with the FK seeded — and retrying must save only those.
 *
 * Seeding mirrors `data-grid-editing.spec.ts`: API-first as the super admin the
 * e2e phase boots the backend with (qa/run.ps1), auth injected into
 * localStorage before the first navigation.
 */

const API = 'http://127.0.0.1:8000/api/v1'
const SUPER_EMAIL = 'superadmin@test.com'
const SUPER_PASSWORD = 'Password123!'

interface Seed {
  token: string
  orgId: string
  appId: string
  parentTableId: string
  childTableId: string
  formId: string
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

async function patch(ctx: APIRequestContext, path: string, token: string, data: unknown) {
  const res = await ctx.patch(`${API}${path}`, { data, headers: { Authorization: `Bearer ${token}` } })
  expect(res.ok(), `PATCH ${path} → ${res.status()}: ${await res.text().catch(() => '')}`).toBeTruthy()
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
  const org = await post(ctx, '/orgs', token, { name: `QA Child Org ${uniq}`, slug: `qa-child-${uniq}` })
  const app = await post(ctx, `/orgs/${org.id}/apps`, token, { name: `QA Child App ${uniq}` })

  const parent = await post(ctx, `/apps/${app.id}/tables`, token, { name: `projects_${uniq}` })
  const parentName = await post(ctx, `/tables/${parent.id}/fields`, token, {
    name: 'name', label: 'Project Name', field_type: 'text', is_required: true, display_order: 1,
  })

  const child = await post(ctx, `/apps/${app.id}/tables`, token, { name: `tasks_${uniq}` })
  await post(ctx, `/tables/${child.id}/fields`, token, {
    name: 'task_title', label: 'Task Title', field_type: 'text', is_required: true, display_order: 1,
  })
  // `code` is unique — the lever the partial-failure test pulls. The grid's own
  // pre-check can't catch it under deferCreate (the records query is off), so
  // the conflict surfaces exactly where it matters: the server, after the
  // parent has already been committed.
  await post(ctx, `/tables/${child.id}/fields`, token, {
    name: 'code', label: 'Code', field_type: 'text', is_unique: true, display_order: 2,
  })
  const fkField = await post(ctx, `/tables/${child.id}/fields`, token, {
    name: 'project_id', label: 'Project', field_type: 'relation', related_table_id: parent.id, display_order: 3,
  })

  // One-to-many: the FK lives on the "many" side, so it's `to_field_id` the
  // service reads the column name off.
  const rel = await post(ctx, `/apps/${app.id}/relationships`, token, {
    from_table_id: parent.id,
    to_table_id: child.id,
    relationship_type: 'one_to_many',
    to_field_id: fkField.id,
  })
  expect(rel.fk_column_name, 'relationship must resolve the FK column').toBe('project_id')

  const hidden = { hidden: true }
  const grid = await post(ctx, `/apps/${app.id}/data-grids`, token, {
    table_id: child.id,
    name: 'Tasks Grid',
    save_mode: 'batch',
    is_editable: true,
    column_overrides: {
      id: hidden, created_at: hidden, updated_at: hidden,
      created_by: hidden, updated_by: hidden, created_on: hidden, updated_on: hidden,
      // The form owns the FK; showing it in the child grid would only invite
      // someone to point a row at the wrong parent.
      project_id: hidden,
    },
  })

  const form = await post(ctx, `/apps/${app.id}/forms`, token, { table_id: parent.id, name: `Project Form ${uniq}` })
  await post(ctx, `/forms/${form.id}/fields`, token, {
    field_id: parentName.id, display_order: 1, is_required: true, label: 'Project Name',
  })
  await patch(ctx, `/forms/${form.id}`, token, {
    // 'stay' keeps the user on the form after a successful submit — the
    // partial-failure path below needs the form still on screen either way,
    // and it makes the happy path's edit-mode switch observable.
    success_config: { type: 'stay', message: '', redirect_url: '' },
    data_grid_attachments: [{
      id: 'att-tasks', relationship_id: rel.id, data_grid_id: grid.id, label: 'Tasks', tab_index: null,
    }],
  })

  seed = {
    token, orgId: org.id, appId: app.id,
    parentTableId: parent.id, childTableId: child.id, formId: form.id,
  }
  await ctx.dispose()
})

// ── Locators ────────────────────────────────────────────────────────────────

/** The staged-row "new" badge — present exactly while a row is unsaved. */
const stagedBadge = (page: Page) => page.locator('span[title="Unsaved new record"]')
const stagedRows = (page: Page) => page.locator('tbody tr').filter({ has: stagedBadge(page) })

/** The form body holds exactly one table (the child grid), so column
 *  positions can be resolved from its header without scoping further. */
async function colIndex(page: Page, label: string): Promise<number> {
  const texts = await page.locator('thead tr').first().locator('th').allTextContents()
  const i = texts.findIndex((t) => t.trim() === label)
  expect(i, `column header "${label}" (got ${JSON.stringify(texts)})`).toBeGreaterThanOrEqual(0)
  return i
}

async function openForm(page: Page) {
  await page.addInitScript(([token, orgId]) => {
    localStorage.setItem('pike_token', token)
    localStorage.setItem('pike-auth', JSON.stringify({ state: { token, orgId }, version: 0 }))
  }, [seed.token, seed.orgId] as const)
  await page.goto(`/orgs/${seed.orgId}/apps/${seed.appId}/forms/${seed.formId}/entry`)
  // The child section renders only once the relationship + tables resolve.
  await expect(page.getByRole('button', { name: /Tasks/ })).toBeVisible({ timeout: 15_000 })
  await expect(page.locator('thead')).toBeVisible()
}

/** Stage one child row. New rows append to the staged list and all render
 *  above the fetched records, so the row added here lands at `before`. */
async function addChildRow(page: Page, title: string, code: string) {
  const before = await stagedRows(page).count()
  await page.getByRole('button', { name: 'Add record' }).first().click()
  await expect(stagedRows(page)).toHaveCount(before + 1)
  const row = page.locator('tbody tr').nth(before)
  // Clicking a cell selects it; the first typed character opens the editor
  // with that character as a fresh draft, replacing whatever was there.
  for (const [label, value] of [['Task Title', title], ['Code', code]] as const) {
    await row.locator('td').nth(await colIndex(page, label)).click()
    await page.keyboard.type(value)
    await page.keyboard.press('Enter')
  }
}

async function childRecords(page: Page) {
  const res = await page.request.get(`${API}/tables/${seed.childTableId}/records?page_size=100`, {
    headers: { Authorization: `Bearer ${seed.token}` },
  })
  return (await res.json()).items as Array<Record<string, unknown>>
}

async function parentIdByName(page: Page, name: string): Promise<string> {
  const res = await page.request.get(`${API}/tables/${seed.parentTableId}/records?page_size=100`, {
    headers: { Authorization: `Bearer ${seed.token}` },
  })
  const rows = (await res.json()).items as Array<Record<string, unknown>>
  const row = rows.find((r) => r.name === name)
  expect(row, `parent record "${name}"`).toBeTruthy()
  return String(row!.id)
}

test.describe('Journey: form with staged child rows', () => {
  test('child rows staged before the parent exists all save with the right FK', async ({ page }) => {
    await openForm(page)
    const projectName = `Alpha ${Date.now().toString(36)}`

    // The section says where Save actually lives — the grid can't commit on
    // its own while there's no parent to attach rows to.
    await expect(page.getByText('saved with the form').first()).toBeVisible()

    await page.locator('form input').first().fill(projectName)
    await addChildRow(page, 'Design', `A-${Date.now().toString(36)}-1`)
    await addChildRow(page, 'Build', `A-${Date.now().toString(36)}-2`)
    await expect(page.getByText(/2 new records — saved with the form/)).toBeVisible()

    await page.getByRole('button', { name: 'Submit', exact: true }).click()

    // 'stay': the form switches into edit mode for the new record.
    await expect(page.getByRole('button', { name: 'Update', exact: true })).toBeVisible({ timeout: 15_000 })
    await expectToast(page, 'Record saved')
    // Staged rows are gone — the grid is now scoped to the saved parent.
    await expect(stagedBadge(page)).toHaveCount(0)
    await expect(page.locator('tbody tr').filter({ hasText: 'Design' }).first()).toBeVisible()

    const parentId = await parentIdByName(page, projectName)
    const children = (await childRecords(page)).filter((r) => String(r.project_id) === parentId)
    expect(children.map((r) => r.task_title).sort()).toEqual(['Build', 'Design'])
  })

  test('a child that the server rejects keeps the parent, stages the bad row back, and retries alone', async ({ page }) => {
    // This was pinned with `test.fail()` until `RecordService.create_record`
    // learned to translate a unique-constraint violation into a ConflictError.
    // It is worth knowing why a backend 500 broke the browser so completely:
    // the IntegrityError escaped to the catch-all `unhandled_exception_handler`
    // (app/main.py:206), which Starlette runs in ServerErrorMiddleware —
    // *outside* CORSMiddleware — so the 500 shipped with no
    // `access-control-allow-origin` and the fetch failed as `net::ERR_FAILED`.
    // Axios reports that as ERR_NETWORK, `offlineCreateRecord` reads it as "we
    // are offline" (lib/offlineRecords.ts:293-299), and the row went to the
    // outbox optimistically instead of raising. `commitStagedChildren` counted
    // it a success, `res.failed` stayed 0, no banner rendered, and the user was
    // told the record saved cleanly while a write retried forever against a
    // constraint it could never satisfy. A proper 409 is what makes every
    // assertion below reachable.

    // A row already owns this code; the second staged row below collides with
    // it, but only at POST time — after the parent is committed.
    const takenCode = `DUP-${Date.now().toString(36)}`
    const ctx = await pwRequest.newContext()
    await post(ctx, `/tables/${seed.childTableId}/records`, seed.token, { task_title: 'Existing', code: takenCode })
    await ctx.dispose()

    await openForm(page)
    const projectName = `Beta ${Date.now().toString(36)}`
    await page.locator('form input').first().fill(projectName)
    await addChildRow(page, 'Good Task', `B-${Date.now().toString(36)}`)
    await addChildRow(page, 'Bad Task', takenCode)

    await page.getByRole('button', { name: 'Submit', exact: true }).click()

    // The parent is committed and NOT rolled back; only the conflicting row
    // comes back, and the user is told exactly how many. Both strings are the
    // in-page banner under the child grids (FormEntryPage.tsx:1508-1515), not
    // a toast — this path deliberately does not fire one, because the message
    // has to stay on screen next to the rows the user still has to fix.
    await expect(page.getByText('Related rows not saved')).toBeVisible({ timeout: 15_000 })
    await expect(page.getByText(/1 of 2 related rows could not be saved/)).toBeVisible()
    await expect(page.getByText('1 row not saved')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Update', exact: true })).toBeVisible()

    const parentId = await parentIdByName(page, projectName)
    let children = (await childRecords(page)).filter((r) => String(r.project_id) === parentId)
    expect(children.map((r) => r.task_title)).toEqual(['Good Task'])

    // Exactly one row is still staged — the good one was saved and is now a
    // normal record in the parent-scoped grid.
    await expect(stagedRows(page)).toHaveCount(1)
    await expect(stagedRows(page).first()).toContainText('Bad Task')
    await expect(page.locator('tbody tr').filter({ hasText: 'Good Task' }).first()).toBeVisible()

    // Fix the conflict and save just that row through the grid's own Save.
    const fixedCode = `B-FIXED-${Date.now().toString(36)}`
    await stagedRows(page).first().locator('td').nth(await colIndex(page, 'Code')).click()
    await page.keyboard.type(fixedCode)
    await page.keyboard.press('Enter')
    await page.getByRole('button', { name: 'Save all' }).click()

    await expect(stagedBadge(page)).toHaveCount(0)
    children = (await childRecords(page)).filter((r) => String(r.project_id) === parentId)
    // The retry saved the failed row only — no duplicate of the good one, and
    // the re-staged row picked up the parent FK it never had while deferred.
    expect(children.map((r) => r.task_title).sort()).toEqual(['Bad Task', 'Good Task'])
    expect(children.find((r) => r.task_title === 'Bad Task')?.code).toBe(fixedCode)
  })
})
