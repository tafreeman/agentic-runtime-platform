import { expect, test } from '@playwright/test';

const RUN_ID = 'code_review-e2e-approval-01';
const FUTURE_EXPIRY = new Date(Date.now() + 28 * 60 * 1000).toISOString();

const SAMPLE_DAG = {
  workflow_name: 'code_review',
  description: 'Code review workflow',
  nodes: [
    { id: 'parse_code', agent: 'tier0_parser', description: 'Parse source', depends_on: [], tier: 'T0' },
    { id: 'review_code', agent: 'reviewer', description: 'Review diff', depends_on: ['parse_code'], tier: 'T2' },
    { id: 'apply_patch', agent: 'coder', description: 'Apply approved edits', depends_on: ['review_code'], tier: 'T2' },
    { id: 'generate_summary', agent: 'summarizer', description: 'Summarize', depends_on: ['apply_patch'], tier: 'T1' },
  ],
  edges: [
    { source: 'parse_code', target: 'review_code' },
    { source: 'review_code', target: 'apply_patch' },
    { source: 'apply_patch', target: 'generate_summary' },
  ],
};

test.describe('live approval gate', () => {
  test('renders waiting approval gate, approves pending queue, and recovers across reload', async ({
    page,
  }) => {
    const pending = [
      {
        approval_id: 'apr-001',
        run_id: RUN_ID,
        tool_name: 'file_write',
        call_id: 'call-001',
        step_name: 'apply_patch',
        arguments: {
          path: 'agentic_v2/server/approval_queue.py',
          content: 'API_KEY=[REDACTED:generic_secret]\n# updated handler ... [truncated]',
        },
        arguments_truncated: true,
        truncated_keys: ['content'],
        created_at: new Date().toISOString(),
        expires_at: FUTURE_EXPIRY,
      },
      {
        approval_id: 'apr-002',
        run_id: RUN_ID,
        tool_name: 'shell_exec',
        call_id: 'call-002',
        step_name: 'apply_patch',
        arguments: {
          command: 'pytest tests/server/test_approval_queue.py',
        },
        arguments_truncated: false,
        truncated_keys: [],
        created_at: new Date().toISOString(),
        expires_at: FUTURE_EXPIRY,
      },
    ];

    const decidedPayloads: Array<{ approvalId: string; decision: string }> = [];

    await page.route(`**/api/workflows/code_review/dag`, (route) =>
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
        body: JSON.stringify({ run_id: RUN_ID, approvals: pending }),
      }),
    );

    await page.route(`**/api/runs/${RUN_ID}/approvals/*`, async (route) => {
      const url = route.request().url();
      const approvalId = url.split('/').pop() ?? '';
      const body = route.request().postDataJSON() as { decision: string };
      decidedPayloads.push({ approvalId, decision: body.decision });

      const idx = pending.findIndex((item) => item.approval_id === approvalId);
      if (idx === -1) {
        await route.fulfill({
          status: 409,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'Approval already decided or timed out' }),
        });
        return;
      }
      const [removed] = pending.splice(idx, 1);
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          approval_id: removed.approval_id,
          run_id: RUN_ID,
          tool_name: removed.tool_name,
          step_name: removed.step_name,
          decision: body.decision,
        }),
      });
    });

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
          step: 'parse_code',
          timestamp: now,
        }),
      );
      ws.send(
        JSON.stringify({
          type: 'step_end',
          run_id: RUN_ID,
          step: 'parse_code',
          status: 'success',
          duration_ms: 420,
          timestamp: now,
        }),
      );
      ws.send(
        JSON.stringify({
          type: 'step_start',
          run_id: RUN_ID,
          step: 'review_code',
          timestamp: now,
        }),
      );
      ws.send(
        JSON.stringify({
          type: 'step_end',
          run_id: RUN_ID,
          step: 'review_code',
          status: 'success',
          duration_ms: 1180,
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
      if (pending.length > 0) {
        ws.send(
          JSON.stringify({
            type: 'approval_required',
            run_id: RUN_ID,
            approval_id: pending[0].approval_id,
            call_id: pending[0].call_id,
            tool_name: pending[0].tool_name,
            agent_or_step: pending[0].step_name,
            expires_at: pending[0].expires_at,
            timestamp: now,
          }),
        );
      }
    });

    await page.setViewportSize({ width: 1366, height: 900 });
    await page.goto(`/live/${RUN_ID}`);

    const gate = page.getByTestId('approval-gate');
    await expect(gate).toBeVisible();
    await expect(gate).toHaveAttribute('data-state', 'waiting');
    await expect(gate).toContainText('file_write');
    await expect(gate.getByTestId('approval-badge')).toContainText('1 of 2 pending');
    await expect(gate.getByTestId('approval-arguments')).toContainText('[REDACTED:generic_secret]');
    await expect(gate.getByTestId('approval-truncation-warning')).toContainText('content');
    await expect(page.getByTestId('dag-node-apply_patch')).toContainText('Needs approval');

    if (process.env.CAPTURE_APPROVAL_SCREENSHOTS === '1') {
      await page.screenshot({ path: '/tmp/approval-gate-waiting.png', fullPage: false });
    }

    // Reload while pending and verify GET /api/runs/{run_id}/approvals recovers the gate
    await page.reload();
    await expect(page.getByTestId('approval-gate')).toBeVisible();
    await expect(page.getByTestId('approval-gate')).toContainText('file_write');

    // Approve first request -> second request appears immediately
    await page.getByTestId('approval-approve-btn').click();
    await expect(page.getByTestId('approval-gate')).toContainText('shell_exec');
    await expect(page.getByTestId('approval-arguments')).toContainText(
      'pytest tests/server/test_approval_queue.py',
    );

    // Approve second request -> gate dismisses
    await page.getByTestId('approval-approve-btn').click();
    await expect(page.getByTestId('approval-gate')).toHaveCount(0);
    expect(decidedPayloads).toEqual([
      { approvalId: 'apr-001', decision: 'approved' },
      { approvalId: 'apr-002', decision: 'approved' },
    ]);
  });

  test('denying a pending tool call collapses the gate to Denied state', async ({
    page,
  }) => {
    const pending = [
      {
        approval_id: 'apr-deny-1',
        run_id: RUN_ID,
        tool_name: 'shell_exec',
        call_id: 'call-deny-1',
        step_name: 'apply_patch',
        arguments: { command: 'rm -rf /tmp/staging' },
        arguments_truncated: false,
        truncated_keys: [],
        created_at: new Date().toISOString(),
        expires_at: FUTURE_EXPIRY,
      },
    ];

    await page.route(`**/api/workflows/code_review/dag`, (route) =>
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
        body: JSON.stringify({ run_id: RUN_ID, approvals: pending }),
      }),
    );

    await page.route(`**/api/runs/${RUN_ID}/approvals/*`, async (route) => {
      const [removed] = pending.splice(0, 1);
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          approval_id: removed.approval_id,
          run_id: RUN_ID,
          tool_name: removed.tool_name,
          step_name: removed.step_name,
          decision: 'denied',
        }),
      });
    });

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
    });

    await page.setViewportSize({ width: 1366, height: 900 });
    await page.goto(`/live/${RUN_ID}`);

    const gate = page.getByTestId('approval-gate');
    await expect(gate).toBeVisible();
    await expect(gate).toContainText('shell_exec');

    await page.getByTestId('approval-deny-btn').click();
    await expect(gate).toHaveAttribute('data-state', 'denied');
    await expect(gate).toContainText('Denied');
    await expect(gate).toContainText('shell_exec');
    await expect(gate).toContainText('did not run');

    if (process.env.CAPTURE_APPROVAL_SCREENSHOTS === '1') {
      await page.screenshot({ path: '/tmp/approval-gate-denied.png', fullPage: false });
    }
  });
});
