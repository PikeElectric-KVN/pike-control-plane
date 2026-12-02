import { test, expect } from '@playwright/test'

test.describe('Authentication', () => {
  test('login page shows key elements', async ({ page }) => {
    await page.goto('/login')
    await page.waitForLoadState('networkidle')
    await expect(page.getByRole('button', { name: 'Sign in', exact: true })).toBeVisible()
    await expect(page.getByPlaceholder('you@example.com')).toBeVisible()
    await expect(page.getByRole('button', { name: /sign in with microsoft/i })).toBeVisible()
  })

  test('register then login redirects to home', async ({ page }) => {
    const email = `e2e_${Date.now()}@test.com`
    const password = 'Password123!'

    // Register
    await page.goto('/register')
    await page.waitForLoadState('networkidle')
    await page.getByPlaceholder('Jane Smith').fill('E2E User')
    await page.getByPlaceholder('you@example.com').fill(email)
    await page.locator('input[type="password"]').fill(password)

    await page.getByRole('button', { name: /create account/i }).click()
    await expect(page).toHaveURL('/login', { timeout: 10_000 })

    // Login
    await page.getByPlaceholder('you@example.com').fill(email)
    await page.locator('input[type="password"]').fill(password)
    await page.getByRole('button', { name: 'Sign in', exact: true }).click()
    await expect(page).toHaveURL(/\/home/, { timeout: 10_000 })
  })

  test('wrong credentials shows error message', async ({ page }) => {
    await page.goto('/login')
    await page.waitForLoadState('networkidle')
    await page.getByPlaceholder('you@example.com').fill('nobody@nowhere.com')
    await page.locator('input[type="password"]').fill('wrongpassword')
    await page.getByRole('button', { name: 'Sign in', exact: true }).click()
    await expect(page.getByText(/invalid credentials/i)).toBeVisible({ timeout: 10_000 })
  })

  test('microsoft sso button is visible', async ({ page }) => {
    await page.goto('/login')
    await expect(page.getByRole('button', { name: /sign in with microsoft/i })).toBeVisible()
  })
})
