import { test, expect } from '@playwright/test'

test.describe('Smoke tests', () => {
  test('root redirects to /home or /login', async ({ page }) => {
    await page.goto('/')
    await expect(page).toHaveURL(/\/(home|login)/)
  })

  test('login page renders without errors', async ({ page }) => {
    await page.goto('/login')
    await expect(page).toHaveURL('/login')
    await expect(page.locator('body')).not.toContainText('500')
    await expect(page.locator('body')).not.toContainText('Internal Server Error')
  })

  test('register page renders without errors', async ({ page }) => {
    await page.goto('/register')
    await expect(page).toHaveURL('/register')
    await expect(page.locator('body')).not.toContainText('500')
    await expect(page.locator('body')).not.toContainText('Internal Server Error')
  })
})
