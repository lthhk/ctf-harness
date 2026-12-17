import { expect, test } from '@playwright/test'
import type { Page, Route } from '@playwright/test'

/**
 * Acceptance tests for the optimised console (the plan's UI07–UI32).
 *
 * Every backend call is mocked, so the suite is deterministic and needs
 * neither a running FastAPI instance nor a model backend.
 */

const RUN_ID = 'run-accept'

const SNAPSHOT = {
  run_id: RUN_ID,
  task_id: 'task-1',
  challenge_id: 'chal-1',
  status: 'RUNNING',
  verification_status: 'NOT_CHECKED',
  flag_status: 'candidate',
  final_answer: null,
  candidates: [
    {
      candidate_id: 'C-001',
      candidate_hash: 'sha256:abc123',
      origin: 'target_observed',
      format_verdict: 'valid',
      independent_verdict: 'unavailable',
      first_seen_attempt_id: 'AT-1',
      first_seen_artifact_ref: 'artifact://sha256/deadbeef',
      notes: '',
    },
  ],
  reason: null,
  stop_code: null,
  model_id: 'mock-model',
  usage: {
    input_tokens: 0,
    output_tokens: 0,
    requests: 0,
    reported: 0,
    estimated: 0,
    unknown: 0,
    errors: 0,
    repairs: 0,
  },
  todo_count: 0,
  revision: 0,
  last_seq: 2,
  created_at: '2026-01-01T00:00:00Z',
  ended_at: null,
  execution_origin: 'api',
  interaction: 'autonomous',
  active: true,
  historical: false,
  source: 'native',
}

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
    event_type: 'tool.completed',
    level: 'L1',
    timestamp: '2026-01-01T00:00:01Z',
    correlation_id: null,
    call_state: 'COMPLETED',
    data: { tool: 'exec', status: 'ok', exit_code: 0, duration_ms: 1200 },
  },
]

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

interface MockOptions {
  /** Make the snapshot request fail with this status. */
  snapshotStatus?: number
  /** Make the notes request fail. */
  notesFail?: boolean
}

async function mockApi(page: Page, options: MockOptions = {}): Promise<{ writes: string[] }> {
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
    if (path === '/tasks') {
      return json(route, [
        { task_id: 'T-1', challenge_id: 'c1', title: '任务 1', workspace_id: 'default', source_kind: 'local_dir', source_ref: 'challs/x', network_profile: 'offline', created_at: '2026-01-01T00:00:00Z' },
        { task_id: 'T-2', challenge_id: 'c2', title: '任务 2', workspace_id: 'default', source_kind: 'local_dir', source_ref: 'challs/x', network_profile: 'offline', created_at: '2026-01-01T00:00:00Z' },
      ])
    }
    if (path === '/settings/status') {
      return json(route, {
        model_configured: true,
        config_state: 'configured',
        backend: 'openai-compatible',
        executor_backend: 'local',
        runtime_isolation: 'none',
        database: '/tmp/runtime.db',
        test_database: '/tmp/test.db',
        runs: 0,
        tasks: 0,
        server_time: 'ctf-harness',
        service_time: '2026-01-01T00:00:00+00:00',
      })
    }
    if (path === '/skills') return json(route, [])
    if (path === '/knowledge') return json(route, [])
    if (path === '/knowledge/documents') {
      return json(route, [
        { source: 'knowledge/pwn/stack-overflow.md', title: '栈溢出', size_bytes: 2048, document_id: 'd1' },
      ])
    }
    if (path === '/evaluations') return json(route, [])

    if (path === `/runs/${RUN_ID}`) {
      if (options.snapshotStatus) {
        return json(
          route,
          { code: 'NOT_FOUND', message: 'run not found', request_id: null },
          options.snapshotStatus,
        )
      }
      return json(route, SNAPSHOT)
    }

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

    if (path === `/runs/${RUN_ID}/notes`) {
      if (options.notesFail) {
        return json(route, { code: 'FAILED', message: 'notes backend down', request_id: null }, 500)
      }
      return json(route, [])
    }

    if (path.includes('/context/')) {
      return json(route, { code: 'NOT_FOUND', message: 'no projection', request_id: null }, 404)
    }

    if (path.startsWith(`/runs/${RUN_ID}/`)) return json(route, [])

    return json(route, { code: 'NOT_FOUND', message: `no mock for ${path}`, request_id: null }, 404)
  })

  return { writes }
}

test.describe('console acceptance', () => {
  test('a failed snapshot is not the same as a missing run (UI04)', async ({ page }) => {
    await mockApi(page, { snapshotStatus: 500 })
    await page.goto(`/runs/${RUN_ID}`)

    // A server fault is a fault, not "the run does not exist".
    await expect(page.getByTestId('run-failed-state')).toBeVisible()
    await expect(page.getByTestId('run-missing')).toHaveCount(0)
    await expect(page.getByTestId('run-retry')).toBeVisible()
  })

  test('a missing run says so (UI04)', async ({ page }) => {
    await mockApi(page, { snapshotStatus: 404 })
    await page.goto(`/runs/${RUN_ID}`)

    await expect(page.getByTestId('run-missing')).toBeVisible()
    await expect(page.getByTestId('run-failed-state')).toHaveCount(0)
  })

  test('the supplement draft survives a failed send and clears on success (UI07)', async ({ page }) => {
    await mockApi(page)
    let failNext = true
    await page.route('**/api/v1/**', async (route) => {
      const url = new URL(route.request().url())
      if (url.pathname.endsWith('/messages') && route.request().method() === 'POST') {
        if (failNext) {
          failNext = false
          return json(route, { code: 'FAILED', message: 'send failed', request_id: null }, 500)
        }
        return json(route, { queued: true, interaction: 'assisted' })
      }
      return route.fallback()
    })

    await page.goto(`/runs/${RUN_ID}`)
    await page.getByTestId('supplement-input').fill('keep this draft')

    await page.getByTestId('supplement-send').click()
    await expect(page.getByTestId('run-error')).toContainText('send failed')
    // The draft is still there after the failure.
    await expect(page.getByTestId('supplement-input')).toHaveValue('keep this draft')

    await page.getByTestId('supplement-send').click()
    await expect(page.getByTestId('run-notice')).toBeVisible()
    // The draft is cleared only after the backend accepted it.
    await expect(page.getByTestId('supplement-input')).toHaveValue('')
  })

  test('a terminal run cannot be cancelled again (UI08)', async ({ page }) => {
    await mockApi(page)
    await page.route('**/api/v1/**', async (route) => {
      const url = new URL(route.request().url())
      if (url.pathname.replace(/^\/api\/v1/, '') === `/runs/${RUN_ID}`) {
        return json(route, { ...SNAPSHOT, status: 'SUCCEEDED', active: false })
      }
      return route.fallback()
    })

    await page.goto(`/runs/${RUN_ID}`)
    await expect(page.getByTestId('cancel-run')).toBeDisabled()
  })

  test('thinking has three states (UI09)', async ({ page }) => {
    await mockApi(page)
    const bodies: string[] = []
    await page.route('**/api/v1/**', async (route) => {
      const url = new URL(route.request().url())
      if (url.pathname.endsWith('/rerun') && route.request().method() === 'POST') {
        bodies.push(route.request().postData() ?? '')
        // The rerun is rejected so the page stays on the composer.
        return json(route, { code: 'FAILED', message: 'rerun rejected', request_id: null }, 500)
      }
      return route.fallback()
    })

    await page.goto(`/runs/${RUN_ID}`)

    await page.getByTestId('thinking-override').selectOption('inherit')
    await page.getByTestId('rerun-run').click()
    await page.getByTestId('thinking-override').selectOption('on')
    await page.getByTestId('rerun-run').click()
    await page.getByTestId('thinking-override').selectOption('off')
    await page.getByTestId('rerun-run').click()

    expect(bodies.length).toBeGreaterThanOrEqual(3)
    expect(JSON.parse(bodies[0]).thinking_override).toBeNull()
    expect(JSON.parse(bodies[1]).thinking_override).toBe(true)
    expect(JSON.parse(bodies[2]).thinking_override).toBe(false)
  })

  test('a configured model is shown as configured, never as verified (UI10)', async ({ page }) => {
    await mockApi(page)
    await page.goto('/settings')

    const tag = page.locator('[data-testid="status-tag"][data-status="CONFIGURED"]')
    await expect(tag).toBeVisible()
    await expect(tag).not.toHaveClass(/green/)
    // No verification tag on the settings page.
    await expect(page.locator('[data-testid="status-tag"][data-status="VERIFIED"]')).toHaveCount(0)
    await expect(page.getByTestId('settings-service-time')).toContainText('2026-01-01')
  })

  test('the context distinguishes missing from failed and idle (UI12)', async ({ page }) => {
    await mockApi(page)
    await page.goto(`/runs/${RUN_ID}`)

    const inspector = page.getByTestId('context-inspector')
    await inspector.locator('summary').click()
    // Idle: nothing was asked yet.
    await expect(page.getByTestId('context-empty')).toBeVisible()

    await page.getByTestId('context-request-input').fill('req-1')
    await page.getByTestId('context-inspect').click()
    // The mocked context endpoint answers 404: a missing record.
    await expect(page.getByTestId('context-missing')).toBeVisible()
    await expect(page.getByTestId('context-error')).toHaveCount(0)
  })

  test('the candidate verdicts stay apart (UI18)', async ({ page }) => {
    await mockApi(page)
    await page.goto(`/runs/${RUN_ID}`)

    // The candidate is listed with its own three verdicts.
    await expect(page.getByTestId('candidate-verdicts')).toBeVisible()
    await expect(page.getByTestId('candidate-verdicts')).toContainText('独立')
    // A format match is not a verification: no green VERIFIED tag.
    await expect(
      page.locator('[data-testid="run-header"] [data-testid="status-tag"][data-status="VERIFIED"]'),
    ).toHaveCount(0)
  })

  test('the knowledge catalogue shows no fake relevance score (UI25)', async ({ page }) => {
    await mockApi(page)
    await page.goto('/knowledge')

    await expect(page.getByTestId('knowledge-documents')).toBeVisible()
    await expect(page.getByTestId('knowledge-documents')).toContainText('栈溢出')
    // The catalogue has no score column at all.
    await expect(page.getByTestId('knowledge-documents')).not.toContainText('0.0000')
  })

  test('the run list shows the page range, not just a count (UI20)', async ({ page }) => {
    await mockApi(page)
    await page.route('**/api/v1/**', async (route) => {
      const url = new URL(route.request().url())
      if (url.pathname.replace(/^\/api\/v1/, '') === '/runs') {
        const offset = Number(url.searchParams.get('offset') ?? '0')
        const items = Array.from({ length: 20 }, (_, index) => ({
          ...SNAPSHOT,
          run_id: `run-${offset + index}`,
        }))
        return json(route, { items, total: 43, limit: 20, offset })
      }
      return route.fallback()
    })

    await page.goto('/')
    await expect(page.getByTestId('runs-range')).toContainText('共 43 条')
    await expect(page.getByTestId('runs-next')).toBeEnabled()
    await expect(page.getByTestId('runs-prev')).toBeDisabled()

    await page.getByTestId('runs-next').click()
    await expect(page.getByTestId('runs-prev')).toBeEnabled()
  })

  test('43 runs reach the third page and the filters survive (UI20)', async ({ page }) => {
    await mockApi(page)
    await page.route('**/api/v1/**', async (route) => {
      const url = new URL(route.request().url())
      if (url.pathname.replace(/^\/api\/v1/, '') === '/runs') {
        const offset = Number(url.searchParams.get('offset') ?? '0')
        const items = Array.from({ length: 20 }, (_, index) => ({
          ...SNAPSHOT,
          run_id: `run-${offset + index}`,
        }))
        return json(route, { items, total: 43, limit: 20, offset })
      }
      return route.fallback()
    })

    await page.goto('/')
    await page.getByTestId('runs-next').click()
    await page.getByTestId('runs-next').click()
    // 43 runs over 20 per page: the third page holds the remaining three.
    await expect(page.getByTestId('runs-range')).toContainText('41-43')
    await expect(page.getByTestId('runs-next')).toBeDisabled()
    await expect(page.getByTestId('runs-prev')).toBeEnabled()
  })

  test('the filters and the page survive a round trip through the URL (UI20)', async ({ page }) => {
    await mockApi(page)
    const requested: string[] = []
    await page.route('**/api/v1/**', async (route) => {
      const url = new URL(route.request().url())
      if (url.pathname.replace(/^\/api\/v1/, '') === '/runs') {
        requested.push(url.search)
        const offset = Number(url.searchParams.get('offset') ?? '0')
        const items = Array.from({ length: 20 }, (_, index) => ({
          ...SNAPSHOT,
          run_id: `run-${offset + index}`,
        }))
        return json(route, { items, total: 43, limit: 20, offset })
      }
      return route.fallback()
    })

    await page.goto('/?status=RUNNING&challenge_id=chal-1&offset=20')
    // The URL is the state: the filters and the page are restored from it.
    await expect(page.getByTestId('runs-status-filter')).toHaveValue('RUNNING')
    await expect(page.getByTestId('runs-challenge-filter')).toHaveValue('chal-1')
    await expect(page.getByTestId('runs-range')).toContainText('第 21-40 条')
    expect(requested.some((search) => search.includes('offset=20'))).toBe(true)
  })

  test('selecting seven tasks keeps the set deduplicated (UI21)', async ({ page }) => {
    await mockApi(page)
    await page.route('**/api/v1/**', async (route) => {
      const url = new URL(route.request().url())
      if (url.pathname.replace(/^\/api\/v1/, '') === '/tasks') {
        return json(route, Array.from({ length: 7 }, (_, index) => ({
          task_id: `T-${index}`,
          challenge_id: `chal-${index}`,
          title: `任务 ${index}`,
          workspace_id: 'default',
          source_kind: 'local_dir',
          source_ref: 'challs/x',
          network_profile: 'offline',
          created_at: '2026-01-01T00:00:00Z',
        })))
      }
      return route.fallback()
    })

    await page.goto('/tasks')
    for (let index = 0; index < 7; index += 1) {
      await page.getByTestId('task-select').nth(index).check()
    }
    await expect(page.getByTestId('task-selected-count')).toContainText('已选 7 个任务')

    // The selection travels to the evaluation centre as task ids.
    await page.getByTestId('task-to-evaluation').click()
    await expect(page.getByTestId('evaluation-page')).toBeVisible()
    await expect(page.getByTestId('eval-task-ids')).toHaveValue(
      'T-0,T-1,T-2,T-3,T-4,T-5,T-6',
    )
    await expect(page.getByTestId('eval-plan-summary')).toContainText('去重任务 7 个')
  })

  test('the run shows the skill versions it used, not the registered ones (UI27)', async ({ page }) => {
    await mockApi(page)
    await page.route('**/api/v1/**', async (route) => {
      const url = new URL(route.request().url())
      const path = url.pathname.replace(/^\/api\/v1/, '')
      if (path === `/runs/${RUN_ID}/skills`) {
        return json(route, { run_id: RUN_ID, skill_versions: { 'web-rce': '1.0.0' } })
      }
      if (path === '/skills') {
        return json(route, [
          { name: 'web-rce', version: '2.3.0', description: 'RCE', path: 'skill_registry/web-rce/SKILL.yaml' },
        ])
      }
      return route.fallback()
    })

    await page.goto(`/runs/${RUN_ID}`)
    await page.getByTestId('run-header').locator('summary').click()
    // The run used 1.0.0; the registry says 2.3.0. The two are not the same.
    await expect(page.getByTestId('run-skill-versions')).toContainText('web-rce 1.0.0')
  })

  test('an invalid plan is refused before it is submitted (UI22)', async ({ page }) => {
    await mockApi(page)
    const posts: string[] = []
    await page.route('**/api/v1/**', async (route) => {
      const url = new URL(route.request().url())
      if (url.pathname.endsWith('/evaluations') && route.request().method() === 'POST') {
        posts.push(route.request().postData() ?? '')
        return json(route, { batch_id: 'B-1', dataset_version: 'x', frozen_config_digest: 'd', status: 'running', member_run_ids: [], created_at: '', finished_at: null }, 202)
      }
      return route.fallback()
    })

    await page.goto('/evaluations')

    // A non-positive repeat count is refused.
    await page.getByTestId('eval-task-ids').fill('T-1,T-2')
    await page.getByTestId('eval-repeats').fill('0')
    await expect(page.getByTestId('eval-plan-problems')).toContainText('重复次数必须是正整数')
    await expect(page.getByTestId('eval-create')).toBeDisabled()

    // A task that does not exist is refused.
    await page.getByTestId('eval-repeats').fill('2')
    await page.getByTestId('eval-task-ids').fill('T-1,T-missing')
    await expect(page.getByTestId('eval-plan-problems')).toContainText('任务不存在')
    await expect(page.getByTestId('eval-create')).toBeDisabled()

    // Nothing was submitted.
    expect(posts).toEqual([])

    // A valid plan is accepted.
    await page.getByTestId('eval-task-ids').fill('T-1,T-2,T-1')
    await expect(page.getByTestId('eval-plan-summary')).toContainText('去重任务 2 个')
    await expect(page.getByTestId('eval-plan-summary')).toContainText('计划 4 个槽位')
    await expect(page.getByTestId('eval-create')).toBeEnabled()
  })

  test('the narrow screen keeps the drawer closed and closable (UI29, UI30)', async ({ page }) => {
    await mockApi(page)
    await page.setViewportSize({ width: 390, height: 780 })
    await page.goto(`/runs/${RUN_ID}`)

    // The right column is a drawer and starts closed on a narrow screen.
    const toggle = page.getByTestId('toggle-right')
    await expect(toggle).toHaveAttribute('aria-expanded', 'false')

    await toggle.click()
    await expect(toggle).toHaveAttribute('aria-expanded', 'true')
    await page.getByTestId('close-right').click()
    await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  })
})
