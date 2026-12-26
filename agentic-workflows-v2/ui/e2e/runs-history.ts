import { expect, type APIRequestContext, type Page } from '@playwright/test';

/**
 * Open /runs and report whether it lists any run.
 *
 * Other specs persist runs in parallel and the page refetches, so a history that
 * was empty when the API was read can be populated by the time the page renders.
 * Nothing deletes runs, so the reverse cannot happen: history read before the
 * page loads must show up on it.
 */
export async function openRunsHistory(
  page: Page,
  request: APIRequestContext,
): Promise<boolean> {
  const res = await request.get('/api/runs?limit=50');
  expect(res.ok(), `GET /api/runs?limit=50 -> ${res.status()}`).toBe(true);
  const runs = (await res.json()) as unknown[];
  expect(Array.isArray(runs), 'GET /api/runs must return an array').toBe(true);

  await page.goto('/runs');

  const rows = page.getByRole('button', { name: /^Inspect run / });
  const settled =
    runs.length > 0 ? rows.first() : rows.first().or(page.getByText(/no runs yet/i));
  await expect(settled.first()).toBeVisible({ timeout: 30_000 });
  return rows.first().isVisible();
}
