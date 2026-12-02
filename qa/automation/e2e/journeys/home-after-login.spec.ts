import { test, expect } from '../fixtures/auth'

test.describe('Journey: home after login', () => {
  test('lands on home with the user logged in', async ({ page, registeredUser }) => {
    // The fixture handles register + login. Just confirm we're on a logged-in surface.
    await expect(page).toHaveURL(/\/(home|onboarding|apps)/, { timeout: 10_000 })
    await expect(page.locator('body')).not.toContainText('500')
    await expect(page.locator('body')).not.toContainText('Internal Server Error')
    expect(registeredUser.email).toMatch(/@test\.com$/)
  })

  test('logged-in user can visit /apps without 500', async ({ page, registeredUser: _ }) => {
    await page.goto('/apps')
    await page.waitForLoadState('networkidle')
    await expect(page.locator('body')).not.toContainText('500')
    await expect(page.locator('body')).not.toContainText('Internal Server Error')
  })
})
