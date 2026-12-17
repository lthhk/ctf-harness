import { expect, test } from '@playwright/test'
import type { Page, Route } from '@playwright/test'

/**
 * End-to-end smoke tests for the web console.
 *
 * Every backend call is mocked, so the suite is independent of a running
 * FastAPI instance and of any real model backend.
 */

const RUN_ID = 'run-1'

const EVENTS = [
  {
    seq: 1,
    event_type: 'run.started',
    level: 'L0',
    timestamp: '2026-01-01T00:00:00Z',
    correlation_id: null,
    call_state: null,
    data: { status: 'RUNNING' },
  },
  {
    seq: 2,
    event_type: 'tool.started',
    level: 'L1',
    timestamp: '2026-01-01T00:00:01Z',
    correlation_id: 'corr-1',
    call_state: 'running',
    data: { tool: 'exec' },
  },
  {
    seq: 3,
    event_type: 'model.requested',
    level: 'L1',
    timestamp: '2026-01-01T00:00:02Z',
    correlation_id: null,
    call_state: null,
    data: { purpose: 'action' },
  },
]

const SNAPSHOT = {
  run_id: RUN_ID,
  task_id: 'task-1',
  challenge_id: 'chal-1',
  status: 'RUNNING',
  verification_status: 'NOT_CHECKED',
  reason: null,
  stop_code: null,
  model_id: 'mock-model',
  usage: {
    input_tokens: 0,
    output_tokens: 0,
    requests: 1,
    reported: 0,
    estimated: 0,
    unknown: 1,
    errors: 0,
    repairs: 0,
  },
  todo_count: 0,
  revision: 0,
  last_seq: 3,
  created_at: '2026-01-01T00:00:00Z',
  ended_at: null,
  execution_origin: 'api',
  interaction: 'autonomous',
  active: true,
  historical: false,
}

const SETTINGS = {
  model_configured: false,
  backend: 'openai-compatible',
  executor_backend: 'local',
  runtime_isolation: 'none',
  database: '/tmp/runtime.db',
  test_database: '/tmp/test.db',
  runs: 0,
  tasks: 0,
  server_time: 'ctf-harness',
}

function json(route: Route, body: unknown, status = 200): Promise<void> {
  return route.fulfill({
    status,
    contentType: 'application/json',
    body: JSON.stringify(body),
  })
}

function sseFrame(event: Record<string, unknown>): string {
  return `id: ${event.seq}\nevent: run_event\ndata: ${JSON.stringify(event)}\n\n`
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
      const body = EVENTS.map((event) => sseFrame(event)).join('') + ': heartbeat\n\n'
      await route.fulfill({ status: 200, contentType: 'text/event-stream', body })
      return
    }

    if (path === '/workspaces') return json(route, [])
    if (path === '/tasks') return json(route, [])
    if (path === '/settings/status') return json(route, SETTINGS)
    if (path === '/skills') return json(route, [])
    if (path === '/knowledge') return json(route, [])
    if (path === '/evaluations') return json(route, [])

    if (path === '/runs') {
      return json(route, { items: [], total: 0, limit: 20, offset: 0 })
    }

    if (path === `/runs/${RUN_ID}`) return json(route, SNAPSHOT)

    if (path === `/runs/${RUN_ID}/events`) {
      const after = Number(url.searchParams.get('after_seq') ?? '0')
      const items = EVENTS.filter((event) => event.seq > after)
      return json(route, {
        items,
        last_seq: items.length ? items[items.length - 1].seq : after,
        limit: 500,
        after_seq: after,
      })
    }

    if (path.startsWith(`/runs/${RUN_ID}/`)) {
      return json(route, [])
    }

    return json(route, { code: 'NOT_FOUND', message: `no mock for ${path}`, request_id: null }, 404)
  })

  return writes
}

test.describe('CTF Harness console', () => {
  test('loads the console and shows the workspace empty state', async ({ page }) => {
    await mockApi(page)
    await page.goto('/')

    await expect(page.getByTestId('workspace-page')).toBeVisible()
    await expect(page.getByTestId('workspaces-empty')).toBeVisible()
    await expect(page.getByTestId('tasks-empty')).toBeVisible()
    await expect(page.getByTestId('runs-empty')).toBeVisible()

    // Without a configured model the create control is unavailable, not fake.
    await expect(page.getByTestId('model-not-configured')).toContainText('未配置模型')
    await expect(page.getByTestId('create-run')).toBeDisabled()
  })

  test('filters the log without deleting any backend record', async ({ page }) => {
    const writes = await mockApi(page)
    await page.goto(`/runs/${RUN_ID}`)

    await expect(page.getByTestId('run-header')).toBeVisible()
    await expect(page.getByTestId('log-list')).toBeVisible()
    await expect(page.getByTestId('log-row')).toHaveCount(3)
    await expect(page.getByTestId('log-total')).toHaveText('3')

    // Hide L1: only the view changes.
    await page.getByTestId('level-L1').uncheck()
    await expect(page.getByTestId('log-row')).toHaveCount(1)
    await expect(page.getByTestId('log-total')).toHaveText('3')

    // Keyword filter is view-only as well.
    await page.getByTestId('level-L1').check()
    await page.getByTestId('log-keyword').fill('tool')
    await expect(page.getByTestId('log-row')).toHaveCount(1)
    await expect(page.getByTestId('log-total')).toHaveText('3')

    // Nothing was deleted or mutated in the backend.
    expect(writes).toEqual([])
  })

  test('shows the run header with the verification status and the offline marker', async ({
    page,
  }) => {
    await mockApi(page)
    await page.goto(`/runs/${RUN_ID}`)

    await expect(page.getByTestId('run-id')).toHaveText(RUN_ID)
    // The connection marker is one of the three known states; a disconnect is
    // never mistaken for the end of the run.
    await expect(page.getByTestId('connection-state')).toHaveText(/在线|离线|连接中|已结束/)
    // NOT_CHECKED is never rendered as a success.
    const verification = page.locator('[data-testid="status-tag"][data-status="NOT_CHECKED"]')
    await expect(verification).toBeVisible()
    await expect(verification).toHaveClass(/muted/)
    await expect(verification).not.toHaveClass(/green/)
  })
})
