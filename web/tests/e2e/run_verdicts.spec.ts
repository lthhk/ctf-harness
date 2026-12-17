import { expect, test } from '@playwright/test'
import type { Page, Route } from '@playwright/test'

/**
 * The run page shows the results apart: the terminal state, the shape result
 * and the independent verdict. A candidate that only matches the shape is
 * never presented as a solution.
 */

const RUN_ID = 'run-verdicts'

const SNAPSHOT = {
  run_id: RUN_ID,
  task_id: 'task-1',
  challenge_id: 'chal-1',
  status: 'STOPPED',
  verification_status: 'REJECTED',
  flag_status: 'rejected',
  final_answer: null,
  candidates: [
    {
      candidate_id: 'C-001',
      candidate_hash: 'sha256:abc',
      origin: 'model_proposed',
      format_verdict: 'valid',
      independent_verdict: 'unavailable',
      first_seen_attempt_id: 'A-002',
      first_seen_artifact_ref: null,
      notes: '候选没有对应的观察证据',
    },
  ],
  reason: 'candidate_rejected',
  stop_code: 'candidate_rejected',
  model_id: 'mock-model',
  usage: {
    input_tokens: 10,
    output_tokens: 5,
    requests: 2,
    reported: 2,
    estimated: 0,
    unknown: 0,
    errors: 0,
    repairs: 0,
  },
  todo_count: 0,
  revision: 1,
  last_seq: 2,
  created_at: '2026-01-01T00:00:00Z',
  ended_at: '2026-01-01T00:01:00Z',
  execution_origin: 'real_model',
  interaction: 'autonomous',
  active: false,
  historical: false,
}

const SETTINGS = {
  model_configured: true,
  backend: 'openai-compatible',
  executor_backend: 'local',
  runtime_isolation: 'none',
  database: '/tmp/runtime.db',
  test_database: '/tmp/test.db',
  runs: 1,
  tasks: 1,
  server_time: 'ctf-harness',
  model_id: 'Qwen/Qwen3-14B',
  thinking: false,
  token_limit: 200000,
  tool_call_limit: 60,
  max_steps: 60,
  wall_limit_s: 1800,
  model_requests: 2,
  repair_requests: 0,
  retried_requests: 0,
  unknown_usage_calls: 0,
  planned_slots: 10,
  failed_slots: 1,
}

function json(route: Route, body: unknown, status = 200): Promise<void> {
  return route.fulfill({
    status,
    contentType: 'application/json',
    body: JSON.stringify(body),
  })
}

async function mockApi(page: Page): Promise<string[]> {
  const writes: string[] = []
  page.on('request', (request) => {
    const method = request.method()
    if (method !== 'GET' && method !== 'HEAD' && request.url().includes('/api/v1/')) {
      writes.push(`${method} ${request.url()}`)
    }
  })

  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url())
    const path = url.pathname.replace(/^\/api\/v1/, '')

    if (path.endsWith('/stream')) {
      await route.fulfill({
        status: 200,
        contentType: 'text/event-stream',
        body: ': heartbeat\n\n',
      })
      return
    }

    if (path === '/workspaces') return json(route, [])
    if (path === '/tasks' && route.request().method() === 'GET') {
      return json(route, [{
        task_id: 'task-1',
        challenge_id: 'chal-1',
        title: 'T',
        workspace_id: 'default',
        source_kind: 'local_dir',
        source_ref: '/tmp/chall',
        network_profile: 'offline',
        created_at: '2026-01-01T00:00:00Z',
      }])
    }
    if (path === '/runs' && route.request().method() === 'POST') {
      return json(route, { run_id: RUN_ID, status: 'QUEUED', created: true, request_id: null })
    }
    if (path === '/settings/status') return json(route, SETTINGS)
    if (path === '/skills') return json(route, [])
    if (path === '/knowledge') return json(route, [])
    if (path === '/evaluations') return json(route, [])
    if (path === '/runs') return json(route, { items: [], total: 0, limit: 20, offset: 0 })
    if (path === `/runs/${RUN_ID}`) return json(route, SNAPSHOT)
    if (path === `/runs/${RUN_ID}/events`) {
      return json(route, { items: [], last_seq: 2, limit: 500, after_seq: 0 })
    }
    if (path.startsWith(`/runs/${RUN_ID}/`)) return json(route, [])
    return json(route, { code: 'NOT_FOUND', message: `no mock for ${path}`, request_id: null }, 404)
  })

  return writes
}

test.describe('run verdicts', () => {
  test('shows the shape result, the source result and the independent verdict apart', async ({
    page,
  }) => {
    await mockApi(page)
    await page.goto(`/runs/${RUN_ID}`)

    // The shape result is its own line, not the terminal state.
    await expect(page.getByTestId('flag-status')).toHaveText('rejected')

    // The candidate carries its own source and its three verdicts.
    const verdicts = page.getByTestId('candidate-verdicts')
    await expect(verdicts).toContainText('model_proposed')
    await expect(verdicts).toContainText('insufficient')
    await expect(verdicts).toContainText('unavailable')

    // The terminal state stays the terminal state.
    const status = page.locator('[data-testid="status-tag"][data-status="STOPPED"]')
    await expect(status).toBeVisible()
    // The independent verdict is not shown as a success. The header shows the
    // run-level verdict; the candidate panel shows the per-candidate ones.
    const verification = page
      .locator('[data-testid="run-verification"] [data-testid="status-tag"][data-status="REJECTED"]')
    await expect(verification).toBeVisible()
    await expect(verification).not.toHaveClass(/green/)
  })

  test('a run can be created when the model is configured', async ({ page }) => {
    const writes = await mockApi(page)
    await page.goto('/')

    // The control is available with a configured model.
    await expect(page.getByTestId('model-not-configured')).toHaveCount(0)

    // A task has to be selected before the run can start.
    const select = page.getByTestId('create-task-select')
    await expect(select).toBeVisible()
    await select.selectOption('task-1')

    const create = page.getByTestId('create-run')
    await expect(create).toBeEnabled()
    await create.click()
    await expect.poll(() => writes.length).toBeGreaterThan(0)
    expect(writes.some((entry) => entry.startsWith('POST'))).toBe(true)
  })

  test('the settings show the effective model, the budget and the counters', async ({ page }) => {
    await mockApi(page)
    await page.goto('/settings')

    await expect(page.getByTestId('settings-model')).toContainText('Qwen/Qwen3-14B')
    await expect(page.getByTestId('settings-budget')).toContainText('200000')
    await expect(page.getByTestId('settings-calls')).toContainText('请求 2')
    await expect(page.getByTestId('settings-slots')).toContainText('计划 10')
    await expect(page.getByTestId('settings-slots')).toContainText('失败 1')
  })
})
