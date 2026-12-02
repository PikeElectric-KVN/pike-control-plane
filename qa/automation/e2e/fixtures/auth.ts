import { test as base, expect } from '@playwright/test'

type AuthFixtures = {
  registeredUser: { email: string; password: string }
}

/**
 * Registers a fresh user via the UI and returns the credentials.
 * Use this fixture in tests that need to start from a logged-in state.
 */
export const test = base.extend<AuthFixtures>({
  registeredUser: async ({ page }, use) => {
    const email = `qa_${Date.now()}_${Math.floor(Math.random() * 1000)}@test.com`
    const password = 'Password123!'

    await page.goto('/register')
    await page.waitForLoadState('networkidle')
    await page.getByPlaceholder('Jane Smith').fill('QA Journey User')
    await page.getByPlaceholder('you@example.com').fill(email)
    await page.locator('input[type="password"]').fill(password)
    await page.getByRole('button', { name: /create account/i }).click()
    await expect(page).toHaveURL('/login', { timeout: 10_000 })

    await page.getByPlaceholder('you@example.com').fill(email)
    await page.locator('input[type="password"]').fill(password)
    await page.getByRole('button', { name: 'Sign in', exact: true }).click()
    await expect(page).toHaveURL(/\/(home|onboarding)/, { timeout: 10_000 })

    await use({ email, password })
  },
})

export { expect } from '@playwright/test'
