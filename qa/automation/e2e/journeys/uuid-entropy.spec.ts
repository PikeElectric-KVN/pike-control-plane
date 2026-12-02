import { test, expect } from '@playwright/test'

/**
 * Security regression: the frontend's `{{uuid}}` default must come from a
 * CSPRNG, never `Math.random`. CodeQL's `js/insecure-randomness` flagged the
 * original implementation, and the fix in `frontend/src/utils/defaults.ts`
 * has three branches — `crypto.randomUUID`, a `crypto.getRandomValues`
 * fallback, and a constant last-resort placeholder.
 *
 * This lives in the e2e tier rather than with the other security tests
 * because it needs a real browser's `crypto` object, and this is the only
 * tier that has one. The security tier's Python version of this test could
 * never run (the `playwright` *Python* package is not a QA dependency, and
 * the security phase runs inside the backend's venv), and worse, it asserted
 * against an inlined *copy* of `uuidv4` pasted into the test file — so it was
 * measuring Chromium's RNG, not the app's code. Here the real module is
 * imported from the dev server, so an edit to `defaults.ts` is what these
 * assertions actually see.
 *
 * The source-level half of the guard — "`defaults.ts` must not call
 * Math.random" — stays in `qa/automation/security/test_uuid_entropy.py`,
 * where it runs on every security phase without needing a browser.
 */

/** Shannon entropy in bits per character. */
function shannonEntropy(s: string): number {
  const counts = new Map<string, number>()
  for (const ch of s) counts.set(ch, (counts.get(ch) ?? 0) + 1)
  let h = 0
  for (const c of counts.values()) {
    const p = c / s.length
    h -= p * Math.log2(p)
  }
  return h
}

/**
 * Generate ids through the real `resolveDefaultValue('{{uuid}}')`.
 *
 * `uuidv4` itself is module-private, so the public token resolver is the way
 * in — which is also the only way the app ever reaches it. `dropRandomUUID`
 * deletes `crypto.randomUUID` first, forcing the `getRandomValues` branch;
 * the function re-checks `crypto.*` on every call, so this needs no module
 * cache busting.
 */
async function generate(page: import('@playwright/test').Page, n: number, dropRandomUUID = false) {
  return page.evaluate(
    async ([count, drop]) => {
      if (drop) {
        // @ts-expect-error — deliberately removing a built-in for this probe.
        delete (crypto as Record<string, unknown>).randomUUID
      }
      const mod = await import('/src/utils/defaults.ts')
      const out: string[] = []
      for (let i = 0; i < (count as number); i++) {
        out.push(mod.resolveDefaultValue('{{uuid}}') as string)
      }
      return out
    },
    [n, dropRandomUUID] as const,
  )
}

const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/

/** 4.0 bits/char is the theoretical maximum over 16 hex symbols. A CSPRNG
 *  sampled across 32k characters lands just under it; the `Math.random`
 *  implementation this replaced measured below 3.5 because of its bias. */
const MIN_ENTROPY = 3.9

test.describe('Security: {{uuid}} defaults come from a CSPRNG', () => {
  test('crypto.randomUUID path: 1000 ids are unique, well-formed and high-entropy', async ({ page }) => {
    await page.goto('/')
    const ids = await generate(page, 1000)

    expect(ids).toHaveLength(1000)
    expect(new Set(ids).size, 'every generated id must be unique').toBe(1000)
    expect(ids.every((id) => UUID_V4.test(id)), 'every id must be a well-formed v4').toBe(true)

    const entropy = shannonEntropy(ids.join('').replaceAll('-', ''))
    expect(entropy, `entropy ${entropy.toFixed(3)} bits/char`).toBeGreaterThan(MIN_ENTROPY)
  })

  test('getRandomValues fallback is used when crypto.randomUUID is missing', async ({ page }) => {
    await page.goto('/')
    const ids = await generate(page, 1000, true)

    // The placeholder is a single constant, so hitting the last-resort branch
    // would collapse this to one distinct value — the deliberate "visible
    // breakage" the fallback is designed to cause.
    expect(ids).not.toContain('00000000-0000-4000-8000-000000000000')
    expect(new Set(ids).size, 'the fallback must not repeat').toBe(1000)
    expect(ids.every((id) => UUID_V4.test(id)), 'the fallback must still emit v4').toBe(true)

    const entropy = shannonEntropy(ids.join('').replaceAll('-', ''))
    expect(entropy, `entropy ${entropy.toFixed(3)} bits/char`).toBeGreaterThan(MIN_ENTROPY)
  })
})
