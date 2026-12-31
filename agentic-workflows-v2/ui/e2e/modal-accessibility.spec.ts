import { expect, test } from '@playwright/test';

/**
 * Modal accessibility E2E suite for CommandPalette (Radix Dialog + cmdk).
 *
 * Verifies real browser focus trapping (Tab / Shift+Tab), background inertness,
 * focus restoration on Escape / close button / backdrop click, route-navigation
 * focus handoff to <main>, combobox ARIA attributes, and empty-state status
 * announcements.
 */
test.describe('modal accessibility', () => {
  test('CommandPalette traps focus, exposes combobox ARIA, announces empty state, and restores focus', async ({
    page,
  }) => {
    await page.goto('/');

    const headerTrigger = page.getByRole('button', {
      name: /^Search pages and actions/i,
    });
    await expect(headerTrigger).toBeVisible();

    // Open via header search button (dispatches custom open-command-palette event).
    await headerTrigger.click();

    const dialog = page.getByRole('dialog', { name: 'Command palette' });
    await expect(dialog).toBeVisible();
    await expect(dialog).toHaveAttribute('aria-labelledby', /.+/);
    await expect(dialog).toHaveAttribute('aria-describedby', /.+/);

    // Background chrome is hidden from assistive technology and pointer-inert while open.
    await expect(page.locator('header')).toHaveAttribute('aria-hidden', 'true');
    await expect(page.locator('body')).toHaveCSS('pointer-events', 'none');

    // Combobox ARIA attributes and active descendant.
    const combobox = dialog.getByRole('combobox', { name: 'Search commands' });
    await expect(combobox).toBeFocused();
    await expect(combobox).toHaveAttribute('aria-expanded', 'true');

    const listbox = dialog.getByRole('listbox');
    const listboxId = await listbox.getAttribute('id');
    expect(listboxId).toBeTruthy();
    await expect(combobox).toHaveAttribute('aria-controls', listboxId!);

    const options = dialog.getByRole('option');
    const optionCount = await options.count();
    expect(optionCount).toBeGreaterThan(1);

    const firstId = await options.nth(0).getAttribute('id');
    const secondId = await options.nth(1).getAttribute('id');
    expect(firstId).toBeTruthy();
    expect(secondId).toBeTruthy();
    expect(firstId).not.toBe(secondId);

    await expect(combobox).toHaveAttribute('aria-activedescendant', firstId!);

    // ArrowDown updates aria-activedescendant to the second option.
    await page.keyboard.press('ArrowDown');
    await expect(options.nth(1)).toHaveAttribute('aria-selected', 'true');
    await expect(combobox).toHaveAttribute('aria-activedescendant', secondId!);

    // Tab and Shift+Tab stay trapped inside the dialog.
    const closeButton = dialog.getByRole('button', { name: 'Close command palette' });
    await page.keyboard.press('Tab');
    await expect(closeButton).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(combobox).toBeFocused();
    await page.keyboard.press('Shift+Tab');
    await expect(closeButton).toBeFocused();
    await page.keyboard.press('Shift+Tab');
    await expect(combobox).toBeFocused();

    // Non-matching query announces zero results via role="status" outside role="listbox".
    await combobox.fill('no-such-page');
    const status = dialog.getByRole('status');
    await expect(status).toContainText('No commands match');
    await expect(status).toHaveAttribute('aria-live', 'polite');
    const statusInsideListbox = await listbox.evaluate(
      (el, statusText) => el.textContent?.includes(statusText) ?? false,
      'No commands match',
    );
    expect(statusInsideListbox).toBe(false);

    // Pressing Escape closes the dialog and restores focus to the header button.
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
    await expect(headerTrigger).toBeFocused();

    // Reopen and close via visible close button -> restores focus to trigger.
    await headerTrigger.click();
    await expect(dialog).toBeVisible();
    await closeButton.click();
    await expect(dialog).toBeHidden();
    await expect(headerTrigger).toBeFocused();

    // Reopen and close via backdrop click -> restores focus to trigger.
    await headerTrigger.click();
    await expect(dialog).toBeVisible();
    await page.mouse.click(10, 10);
    await expect(dialog).toBeHidden();
    await expect(headerTrigger).toBeFocused();

    // Reopen and navigate to a new route -> focus moves to <main id="main-content">.
    await headerTrigger.click();
    await expect(dialog).toBeVisible();
    await combobox.fill('workflows');
    await page.keyboard.press('Enter');
    await expect(dialog).toBeHidden();
    await expect(page).toHaveURL(/\/workflows$/);
    await expect(page.locator('#main-content')).toBeFocused();
  });

  test('CreateWorkflowDialog restores focus on Escape, Cancel, Close, and /workflows/new dismissal', async ({
    page,
  }) => {
    await page.goto('/workflows');

    const newWorkflowButton = page.getByTestId('new-workflow-button');
    await expect(newWorkflowButton).toBeVisible();

    const dialog = page.getByTestId('create-workflow-dialog');

    // Escape returns focus to the triggering New workflow button.
    await newWorkflowButton.click();
    await expect(dialog).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
    await expect(newWorkflowButton).toBeFocused();

    // Cancel returns focus to the triggering New workflow button.
    await newWorkflowButton.click();
    await expect(dialog).toBeVisible();
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await expect(dialog).toBeHidden();
    await expect(newWorkflowButton).toBeFocused();

    // Close modal (X) button returns focus to the triggering New workflow button.
    await newWorkflowButton.click();
    await expect(dialog).toBeVisible();
    await dialog.getByRole('button', { name: 'Close modal' }).click();
    await expect(dialog).toBeHidden();
    await expect(newWorkflowButton).toBeFocused();

    // Direct navigation to /workflows/new + Escape navigates to /workflows and focuses New workflow.
    await page.goto('/workflows/new');
    await expect(dialog).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
    await expect(page).toHaveURL(/\/workflows$/);
    await expect(page.getByTestId('new-workflow-button')).toBeFocused();
  });
});
