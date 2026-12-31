import { expect, test } from '@playwright/test';

/**
 * Settings route (`/settings`) and Model Router tiers (`/models?tab=tiers`).
 *
 * Settings hosts ProviderPanel (GET/PUT /api/settings/providers) alongside
 * ProviderProbeList on the Providers tab, plus Hardware overrides on the
 * Hardware tab. TierBoard (GET/PUT /api/settings/tiers) lives on the Model
 * Router's Tiers tab (`/models?tab=tiers`).
 *
 * Neither panel exposes `data-testid`s, so the anchors here are the tablist,
 * section landmarks (`<section aria-label>` → role=region), headings, and the
 * stable aria-labels the controls attach.
 *
 * Robust to an empty OR populated surface: the DOM assertions are grounded in
 * the live API payload and branch on it — the no-LLM baseline ships zero user
 * providers (so the empty-state strip renders) yet a non-empty env-configured
 * set and a full config-driven tier table, so this spec stays green either way.
 * Where the surface is populated it reconciles the rendered DOM against the
 * payload (the env-provider strip echoes the id list; one routing row renders
 * per model in each tier's effective chain) so a dropped or duplicated entry
 * fails rather than passing on mere presence.
 */
test.describe('settings', () => {
  test('renders the provider-endpoint and tier controls', async ({ page }) => {
    await page.goto('/settings');

    // Dedicated Settings route stays on /settings with Providers active.
    await expect(page).toHaveURL(/\/settings$/);
    await expect(page.getByRole('heading', { level: 1, name: /^providers$/i })).toBeVisible();

    // The sidebar marks Settings active.
    const settingsLink = page
      .getByRole('navigation')
      .getByRole('link', { name: /settings/i });
    await expect(settingsLink).toHaveAttribute('aria-current', 'page');

    // ── Provider endpoints panel ── (static chrome, independent of the fetch)
    const providerRegion = page.getByRole('region', { name: 'provider endpoints' });
    await expect(providerRegion).toBeVisible();
    await expect(providerRegion.getByText(/endpoints the router can send model requests to/i)).toBeVisible();
    // The add-provider type picker is built from a fixed preset list, so these
    // buttons render regardless of how many providers are configured.
    await expect(
      providerRegion.getByRole('button', { name: 'Add OpenAI provider' }),
    ).toBeVisible();
    await expect(
      providerRegion.getByRole('button', { name: 'Add Custom endpoint provider' }),
    ).toBeVisible();

    // ── Tier routing panel ── lives under Model Router → Tiers.
    await page.goto('/models?tab=tiers');
    await expect(page).toHaveURL(/\/models\?tab=tiers$/);
    const tierRegion = page.getByRole('region', { name: 'tier routing' });
    await expect(tierRegion).toBeVisible();
    await expect(
      tierRegion.getByRole('heading', { level: 1, name: /^model tiers$/i }),
    ).toBeVisible();
  });

  test('settings endpoints expose the provider and tier shapes the page renders', async ({
    page,
    request,
  }) => {
    await page.goto('/settings');

    await expect(page).toHaveURL(/\/settings$/);
    await expect(
      page.getByRole('heading', { level: 1, name: /^providers$/i }),
    ).toBeVisible();

    // ── Providers ── the list the panel maps into cards, the closed
    // provider-type enum that drives the "add provider" buttons, and the
    // env-configured strip. GET /api/settings/providers is proxied via Vite.
    const providersRes = await request.get('/api/settings/providers');
    expect(
      providersRes.ok(),
      `GET /api/settings/providers -> ${providersRes.status()}`,
    ).toBe(true);
    const providers = await providersRes.json();
    expect(Array.isArray(providers.providers)).toBe(true);
    expect(Array.isArray(providers.provider_types)).toBe(true);
    expect(Array.isArray(providers.env_configured_providers)).toBe(true);
    // provider_types is a closed enum; "custom" is a stable member.
    expect(providers.provider_types).toContain('custom');

    const providerRegion = page.getByRole('region', { name: 'provider endpoints' });
    if (providers.providers.length > 0) {
      // Populated: one on/off switch per configured provider, and no empty copy.
      // Tie the rendered switch count to the API rather than pinning a number.
      await expect(providerRegion.getByRole('switch')).toHaveCount(
        providers.providers.length,
        { timeout: 15_000 },
      );
      await expect(
        providerRegion.getByText(/no provider endpoints configured/i),
      ).toHaveCount(0);
    } else {
      // Empty: the panel shows its terminal-style empty-state strip.
      await expect(
        providerRegion.getByText(/no provider endpoints configured/i),
      ).toBeVisible({ timeout: 15_000 });
    }

    // ── Env-configured strip ── distinct from user providers: the panel echoes
    // the provider ids discovered from environment credentials. The no-LLM
    // baseline reports a non-empty, sorted set, so the strip renders and must
    // list exactly what the API returns (reconciled against the payload); an
    // empty set hides the strip entirely.
    if (providers.env_configured_providers.length > 0) {
      const envStrip = providerRegion.getByText(/configured via environment/i);
      await expect(envStrip).toBeVisible({ timeout: 15_000 });
      await expect(envStrip).toContainText(
        providers.env_configured_providers.join(', '),
      );
    } else {
      await expect(
        providerRegion.getByText(/configured via environment/i),
      ).toHaveCount(0);
    }

    // ── Tiers ── the routing table the board renders, the model capability
    // catalog, and the known capability tags.
    const tiersRes = await request.get('/api/settings/tiers');
    expect(tiersRes.ok(), `GET /api/settings/tiers -> ${tiersRes.status()}`).toBe(true);
    const tiers = await tiersRes.json();
    expect(Array.isArray(tiers.tiers)).toBe(true);
    expect(Array.isArray(tiers.models)).toBe(true);
    expect(Array.isArray(tiers.known_capabilities)).toBe(true);
    // Every tier chain carries a numeric tier and the three routing arrays the
    // board reads (default / override / effective). Loop is empty-safe; sum the
    // effective-chain lengths so the rendered routing rows can be reconciled.
    let effectiveRows = 0;
    for (const tier of tiers.tiers) {
      expect(typeof tier.tier).toBe('number');
      expect(Array.isArray(tier.default_chain)).toBe(true);
      expect(Array.isArray(tier.override)).toBe(true);
      expect(Array.isArray(tier.effective)).toBe(true);
      effectiveRows += tier.effective.length;
    }

    await page.goto('/models?tab=tiers');
    const tierRegion = page.getByRole('region', { name: 'tier routing' });
    if (tiers.tiers.length > 0) {
      // Populated: one card per tier, each showing a "T<n>" label. Count tracks
      // the API payload so it adapts if the tier set changes.
      await expect(tierRegion.getByText(/^T\d+$/)).toHaveCount(tiers.tiers.length, {
        timeout: 15_000,
      });
      // Each model in a tier's effective chain renders exactly one capability-
      // editor row (`<model> ..., tier <n>, edit capabilities`).
      // Reconcile the rendered row count against the summed effective chains so
      // the board can't silently drop or duplicate a routed model. Empty-safe:
      // resolves to 0 rows when every chain is empty (e.g. a bare tier 0).
      await expect(
        tierRegion.getByRole('button', {
          name: /, tier \d+, edit capabilities$/,
        }),
      ).toHaveCount(effectiveRows, { timeout: 15_000 });
    } else {
      // No tiers configured — only the panel header renders.
      await expect(
        tierRegion.getByRole('heading', { level: 1, name: /^model tiers$/i }),
      ).toBeVisible();
    }
  });

  test('guards unsaved Hardware override edits when switching tabs', async ({ page }) => {
    await page.goto('/settings?tab=hardware');

    const form = page.getByTestId('hardware-override-form');
    await expect(form).toBeVisible({ timeout: 15_000 });

    const saveBtn = page.getByTestId('save-specs');
    const cancelBtn = page.getByRole('button', { name: 'Cancel editing hardware specs' });
    await expect(saveBtn).toBeDisabled();
    await expect(cancelBtn).toBeDisabled();
    await expect(form.getByText('Unsaved changes')).toHaveCount(0);

    // Editing RAM marks the form dirty without mutating server state.
    const ramInput = page.getByTestId('spec-ram-gb');
    const originalRam = await ramInput.inputValue();
    const editedRam = originalRam === '128' ? '96' : '128';
    await ramInput.fill(editedRam);

    await expect(saveBtn).toBeEnabled();
    await expect(cancelBtn).toBeEnabled();
    await expect(form.getByText('Unsaved changes')).toBeVisible();

    // Attempting to switch to Providers opens the confirmation modal.
    await page.getByRole('tab', { name: 'Providers' }).click();
    const dialog = page.getByRole('alertdialog');
    await expect(dialog).toBeVisible();
    await expect(dialog).toContainText(/Hardware override/i);

    // Keep editing preserves the draft and stays on Hardware.
    await dialog.getByRole('button', { name: 'Keep editing' }).click();
    await expect(dialog).toHaveCount(0);
    await expect(ramInput).toHaveValue(editedRam);
    await expect(page.getByRole('tab', { name: 'Hardware' })).toHaveAttribute(
      'aria-selected',
      'true',
    );

    // Discard and leave switches cleanly to Providers.
    await page.getByRole('tab', { name: 'Providers' }).click();
    await expect(dialog).toBeVisible();
    await dialog.getByRole('button', { name: 'Discard and leave' }).click();
    await expect(dialog).toHaveCount(0);
    await expect(page.getByRole('tab', { name: 'Providers' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });

  test('ProviderPanel restores focus to Edit provider button on cancel and save', async ({
    page,
  }) => {
    let providers = [
      {
        id: 'anthropic-main',
        type: 'anthropic',
        label: 'Anthropic',
        base_url: null,
        api_key_env: 'ANTHROPIC_API_KEY',
        default_model: 'claude-sonnet-4-6',
        enabled: true,
        options: {},
      },
    ];

    await page.route('**/api/settings/providers', async (route) => {
      const method = route.request().method();
      if (method === 'GET') {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            providers,
            provider_types: [
              'openai',
              'anthropic',
              'gh',
              'ollama',
              'foundry_local',
              'custom',
            ],
            env_configured_providers: [],
          }),
        });
        return;
      }
      if (method === 'PUT') {
        const body = route.request().postDataJSON();
        if (Array.isArray(body?.providers)) {
          providers = body.providers;
        }
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            providers,
            provider_types: [
              'openai',
              'anthropic',
              'gh',
              'ollama',
              'foundry_local',
              'custom',
            ],
            env_configured_providers: [],
          }),
        });
        return;
      }
      await route.continue();
    });

    await page.goto('/settings');

    const providerRegion = page.getByRole('region', { name: 'provider endpoints' });
    const editButton = providerRegion.getByRole('button', {
      name: 'Edit provider anthropic-main',
    });
    await expect(editButton).toBeVisible();

    // Cancel returns focus to the matching Edit provider button.
    await editButton.click();
    const labelInput = providerRegion.getByLabel(/^label$/i);
    await expect(labelInput).toBeFocused();
    await providerRegion.getByRole('button', { name: 'cancel' }).click();
    await expect(editButton).toBeFocused();

    // Save changes returns focus to the matching Edit provider button.
    await editButton.click();
    await expect(labelInput).toBeFocused();
    await labelInput.fill('Anthropic Primary');
    await providerRegion.getByRole('button', { name: 'save changes' }).click();
    await expect(editButton).toBeFocused();

    // Switching directly to the add-provider form does not steal focus back to Edit provider.
    await editButton.click();
    await expect(labelInput).toBeFocused();
    await providerRegion.getByRole('button', { name: 'Add Ollama provider' }).click();
    await expect(
      providerRegion.getByRole('button', { name: 'save provider' }),
    ).toBeVisible();
    await expect(editButton).not.toBeFocused();
  });
});
