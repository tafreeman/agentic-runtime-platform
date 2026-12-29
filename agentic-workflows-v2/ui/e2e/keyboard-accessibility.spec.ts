import { expect, test, type Locator, type Page } from '@playwright/test';

const RUN_ID = 'code_review-e2e-kbd-a11y-01';
const FUTURE_EXPIRY = new Date(Date.now() + 28 * 60 * 1000).toISOString();

const SAMPLE_DAG = {
  workflow_name: 'code_review',
  description: 'Code review workflow',
  nodes: [
    { id: 'parse_code', agent: 'tier0_parser', description: 'Parse source', depends_on: [], tier: 'T0' },
    { id: 'apply_patch', agent: 'coder', description: 'Apply edits', depends_on: ['parse_code'], tier: 'T2' },
  ],
  edges: [{ source: 'parse_code', target: 'apply_patch' }],
};

const LONG_ARGUMENT_CONTENT = Array.from(
  { length: 40 },
  (_, i) => `line ${String(i + 1).padStart(2, '0')}: const value_${i + 1} = "masked_payload";`,
).join('\n');

const LONG_STEP_OUTPUT = Array.from(
  { length: 60 },
  (_, i) => `[step-log ${String(i + 1).padStart(2, '0')}] streaming diagnostic trace line ${i + 1}`,
).join('\n');

async function applyTheme(page: Page, theme: 'paper' | 'dark') {
  await page.addInitScript((target) => {
    localStorage.setItem('ui_theme', target);
  }, theme);
}

async function ensureTheme(page: Page, theme: 'paper' | 'dark') {
  await expect
    .poll(() => page.evaluate(() => document.documentElement.dataset.theme ?? 'paper'))
    .toBe(theme);
}

async function waitForScrollToSettle(locator: Locator, minScrollTop = 0): Promise<number> {
  return locator.evaluate(
    (el, min) =>
      new Promise<number>((resolve) => {
        let last = el.scrollTop;
        let stableFrames = 0;
        const deadline = performance.now() + 5000;
        const tick = () => {
          const current = el.scrollTop;
          if (current > min && current === last) {
            stableFrames += 1;
            if (stableFrames >= 6) {
              resolve(current);
              return;
            }
          } else {
            stableFrames = 0;
            last = current;
          }
          if (performance.now() >= deadline) {
            resolve(current);
            return;
          }
          requestAnimationFrame(tick);
        };
        requestAnimationFrame(tick);
      }),
    minScrollTop,
  );
}

async function tabUntilFocused(page: Page, target: Locator, maxTabs = 40) {
  for (let i = 0; i < maxTabs; i++) {
    await page.keyboard.press('Tab');
    const focused = await target.evaluate((el) => document.activeElement === el);
    if (focused) return;
  }
  throw new Error(`Target element did not receive keyboard focus within ${maxTabs} Tab presses`);
}

for (const theme of ['paper', 'dark'] as const) {
  test.describe(`keyboard accessibility (${theme} theme)`, () => {
    test(`ShortcutModeControl supports roving tabIndex and arrow keys in sidebar and mobile (${theme})`, async ({
      page,
    }) => {
      await applyTheme(page, theme);
      await page.setViewportSize({ width: 1280, height: 800 });
      await page.goto('/', { waitUntil: 'domcontentloaded' });
      await ensureTheme(page, theme);

      // Sidebar variant
      const sidebarControl = page.getByTestId('sidebar-shortcut-control');
      const sidebarGroup = sidebarControl.getByRole('radiogroup', {
        name: 'Character shortcut mode',
      });
      await expect(sidebarGroup).toBeVisible();

      const single = sidebarGroup.getByRole('radio', { name: 'Single' });
      const modifier = sidebarGroup.getByRole('radio', { name: 'Alt+Shift' });
      const off = sidebarGroup.getByRole('radio', { name: 'Off' });

      await expect(single).toHaveAttribute('aria-checked', 'true');
      await expect(single).toHaveAttribute('tabindex', '0');
      await expect(modifier).toHaveAttribute('tabindex', '-1');
      await expect(off).toHaveAttribute('tabindex', '-1');

      // Focus the preceding switch and Tab into the radio group (single Tab stop).
      const switchEl = sidebarControl.getByRole('switch', { name: 'Key shortcuts' });
      await switchEl.focus();
      await page.keyboard.press('Tab');
      await expect(single).toBeFocused();

      // ArrowRight -> Alt+Shift -> ArrowDown -> Off -> ArrowRight -> wraps to Single.
      await page.keyboard.press('ArrowRight');
      await expect(modifier).toBeFocused();
      await expect(modifier).toHaveAttribute('aria-checked', 'true');
      await expect(modifier).toHaveAttribute('tabindex', '0');
      await expect(single).toHaveAttribute('tabindex', '-1');

      await page.keyboard.press('ArrowDown');
      await expect(off).toBeFocused();
      await expect(off).toHaveAttribute('aria-checked', 'true');

      await page.keyboard.press('ArrowRight');
      await expect(single).toBeFocused();
      await expect(single).toHaveAttribute('aria-checked', 'true');

      // Reverse with ArrowLeft and ArrowUp.
      await page.keyboard.press('ArrowLeft');
      await expect(off).toBeFocused();
      await expect(off).toHaveAttribute('aria-checked', 'true');

      await page.keyboard.press('ArrowUp');
      await expect(modifier).toBeFocused();
      await expect(modifier).toHaveAttribute('aria-checked', 'true');

      // Tab exits the radio group cleanly.
      await page.keyboard.press('Tab');
      const stillInsideGroup = await sidebarGroup.evaluate((el) =>
        el.contains(document.activeElement),
      );
      expect(stillInsideGroup).toBe(false);

      // Reset to single and test mobile drawer variant.
      await single.click();
      await expect(single).toHaveAttribute('aria-checked', 'true');

      await page.setViewportSize({ width: 390, height: 844 });
      await page.getByRole('button', { name: /more destinations/i }).click();
      const dialog = page.getByRole('dialog', { name: 'Go to' });
      await expect(dialog).toBeVisible();

      const mobileControl = dialog.getByTestId('mobile-shortcut-control');
      const mobileGroup = mobileControl.getByRole('radiogroup', {
        name: 'Character shortcut mode',
      });
      const mobileSingle = mobileGroup.getByRole('radio', { name: 'Single' });
      const mobileModifier = mobileGroup.getByRole('radio', { name: 'Alt+Shift' });
      const mobileOff = mobileGroup.getByRole('radio', { name: 'Off' });

      await expect(mobileSingle).toHaveAttribute('tabindex', '0');
      await expect(mobileModifier).toHaveAttribute('tabindex', '-1');
      await expect(mobileOff).toHaveAttribute('tabindex', '-1');

      await mobileControl.getByRole('switch', { name: 'Character shortcuts' }).focus();
      await page.keyboard.press('Tab');
      await expect(mobileSingle).toBeFocused();

      await page.keyboard.press('ArrowRight');
      await expect(mobileModifier).toBeFocused();
      await expect(mobileModifier).toHaveAttribute('aria-checked', 'true');

      await page.keyboard.press('ArrowLeft');
      await expect(mobileSingle).toBeFocused();
      await expect(mobileSingle).toHaveAttribute('aria-checked', 'true');
    });

    test(`ApprovalGate arguments and LivePage active-step-output are keyboard-focusable and scrollable (${theme})`, async ({
      page,
    }) => {
      await applyTheme(page, theme);
      await page.setViewportSize({ width: 1280, height: 900 });

      await page.route('**/api/workflows/code_review/dag', (route) =>
        route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify(SAMPLE_DAG),
        }),
      );

      await page.route(`**/api/runs/${RUN_ID}/approvals`, (route) =>
        route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            run_id: RUN_ID,
            approvals: [
              {
                approval_id: 'apr-kbd-001',
                run_id: RUN_ID,
                tool_name: 'file_write',
                call_id: 'call-kbd-001',
                step_name: 'apply_patch',
                arguments: {
                  path: 'agentic_v2/server/approval_queue.py',
                  content: LONG_ARGUMENT_CONTENT,
                },
                arguments_truncated: false,
                truncated_keys: [],
                created_at: new Date().toISOString(),
                expires_at: FUTURE_EXPIRY,
              },
            ],
          }),
        }),
      );

      await page.routeWebSocket(`**/ws/execution/${RUN_ID}`, (ws) => {
        const now = new Date().toISOString();
        ws.send(
          JSON.stringify({
            type: 'workflow_start',
            run_id: RUN_ID,
            workflow_name: 'code_review',
            timestamp: now,
          }),
        );
        ws.send(
          JSON.stringify({
            type: 'step_start',
            run_id: RUN_ID,
            step: 'apply_patch',
            timestamp: now,
          }),
        );
        ws.send(
          JSON.stringify({
            type: 'step_complete',
            run_id: RUN_ID,
            step: 'apply_patch',
            status: 'running',
            output: LONG_STEP_OUTPUT,
            timestamp: now,
          }),
        );
        ws.send(
          JSON.stringify({
            type: 'approval_requested',
            run_id: RUN_ID,
            approval_id: 'apr-kbd-001',
            tool_name: 'file_write',
            call_id: 'call-kbd-001',
            step_name: 'apply_patch',
            arguments: {
              path: 'agentic_v2/server/approval_queue.py',
              content: LONG_ARGUMENT_CONTENT,
            },
            arguments_truncated: false,
            truncated_keys: [],
            created_at: now,
            expires_at: FUTURE_EXPIRY,
            timestamp: now,
          }),
        );
      });

      await page.goto(`/live/${RUN_ID}`, { waitUntil: 'domcontentloaded' });
      await ensureTheme(page, theme);

      // 1. ApprovalGate scrollable argument region
      const contentArg = page.getByRole('region', { name: 'content argument value' });
      await expect(contentArg).toBeVisible();
      await expect(contentArg).toHaveAttribute('tabindex', '0');

      const argScrollable = await contentArg.evaluate(
        (el) => el.scrollHeight > el.clientHeight,
      );
      expect(argScrollable).toBe(true);

      // Focus the preceding argument region, then Tab to trigger :focus-visible.
      const pathArg = page.getByRole('region', { name: 'path argument value' });
      await pathArg.focus();
      await page.keyboard.press('Tab');
      await expect(contentArg).toBeFocused();

      const argOutline = await contentArg.evaluate(
        (el) => getComputedStyle(el).outlineStyle,
      );
      expect(argOutline).not.toBe('none');

      await page.keyboard.press('ArrowDown');
      await page.keyboard.press('ArrowDown');
      await expect
        .poll(() => contentArg.evaluate((el) => el.scrollTop))
        .toBeGreaterThan(0);

      // 2. LivePage active-step-output scrollable region
      const activeOutput = page.getByTestId('active-step-output');
      await expect(activeOutput).toBeVisible();
      await expect(activeOutput).toHaveAttribute('role', 'region');
      await expect(activeOutput).toHaveAttribute('aria-label', 'Active step output');
      await expect(activeOutput).toHaveAttribute('tabindex', '0');

      const outputScrollable = await activeOutput.evaluate(
        (el) => el.scrollHeight > el.clientHeight,
      );
      expect(outputScrollable).toBe(true);

      await tabUntilFocused(page, activeOutput, 30);
      await expect(activeOutput).toBeFocused();

      const outputOutline = await activeOutput.evaluate(
        (el) => getComputedStyle(el).outlineStyle,
      );
      expect(outputOutline).not.toBe('none');

      await page.keyboard.press('PageDown');
      // Wait for Chromium's smooth PageDown scroll animation to finish before
      // sampling scrollTop and sending PageUp; otherwise an in-flight downward
      // scroll can finish after PageUp and leave scrollTop above the mid-flight sample.
      const scrolledPos = await waitForScrollToSettle(activeOutput, 0);
      expect(scrolledPos).toBeGreaterThan(0);

      await page.keyboard.press('PageUp');
      await expect
        .poll(() => activeOutput.evaluate((el) => el.scrollTop))
        .toBeLessThan(scrolledPos);
    });
  });
}
