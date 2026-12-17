/**
 * UI31: the long-log performance measurement.
 *
 * Loads a run with 10 000 and 50 000 events and records the first-paint time,
 * the filter interaction time, the DOM node count and the memory used. The
 * numbers are measurements of this machine, not a design target.
 *
 * Usage: node scripts/log-performance.mjs [baseUrl]
 */
import { chromium } from 'playwright'

const BASE_URL = process.argv[2] ?? 'http://127.0.0.1:4173'
const RUN_ID = 'run-perf'

function makeEvents(count) {
  const types = ['tool.started', 'tool.completed', 'model.requested', 'model.responded',
    'note.updated', 'todo.updated', 'progress.assessed']
  const events = []
  for (let seq = 1; seq <= count; seq += 1) {
    const type = types[seq % types.length]
    events.push({
      seq,
      event_type: type,
      level: type.startsWith('tool') ? 'L1' : 'L2',
      timestamp: `2026-01-01T00:00:00Z`,
      correlation_id: null,
      call_state: null,
      data: { tool: 'exec', status: 'ok', exit_code: 0, duration_ms: 1200, seq },
    })
  }
  return events
}

const SNAPSHOT = {
  run_id: RUN_ID,
  task_id: 'task-perf',
  challenge_id: 'chal-perf',
  status: 'RUNNING',
  verification_status: 'NOT_CHECKED',
  flag_status: 'candidate',
  final_answer: null,
  candidates: [],
  reason: null,
  stop_code: null,
  model_id: 'mock-model',
  usage: { input_tokens: 0, output_tokens: 0, requests: 0, reported: 0, estimated: 0, unknown: 0, errors: 0, repairs: 0 },
  todo_count: 0,
  revision: 0,
  last_seq: 50000,
  created_at: '2026-01-01T00:00:00Z',
  ended_at: null,
  execution_origin: 'api',
  interaction: 'autonomous',
  active: true,
  historical: false,
  source: 'native',
}

async function measure(page, count) {
  const events = makeEvents(count)
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url())
    const path = url.pathname.replace(/^\/api\/v1/, '')
    const json = (body) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
    if (path.endsWith('/stream')) {
      return route.fulfill({ status: 200, contentType: 'text/event-stream', body: ': heartbeat\n\n' })
    }
    if (path === `/runs/${RUN_ID}`) return json(SNAPSHOT)
    if (path === `/runs/${RUN_ID}/events`) {
      const after = Number(url.searchParams.get('after_seq') ?? '0')
      const limit = Number(url.searchParams.get('limit') ?? '500')
      const items = events.filter((event) => event.seq > after).slice(0, limit)
      return json({
        items,
        last_seq: items.length ? items[items.length - 1].seq : after,
        limit,
        after_seq: after,
      })
    }
    return json([])
  })

  const started = Date.now()
  await page.goto(`${BASE_URL}/runs/${RUN_ID}`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('[data-testid="log-row"]', { timeout: 120000 })
  const firstPaintMs = Date.now() - started

  const domNodes = await page.evaluate(() => document.querySelectorAll('*').length)
  const rows = await page.locator('[data-testid="log-row"]').count()
  const memory = await page.evaluate(() =>
    performance.memory ? Math.round(performance.memory.usedJSHeapSize / 1024 / 1024) : null)

  // The filter interaction: type a keyword and wait for the visible rows to settle.
  const filterStart = Date.now()
  await page.getByTestId('log-keyword').fill('tool')
  await page.waitForTimeout(300)
  const filterMs = Date.now() - filterStart
  const filteredRows = await page.locator('[data-testid="log-row"]').count()

  return {
    events: count,
    firstPaintMs,
    filterMs,
    domNodes,
    renderedRows: rows,
    filteredRows,
    heapMB: memory,
  }
}

const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
const results = []
for (const count of [10000, 50000]) {
  results.push(await measure(page, count))
}
await browser.close()
console.log(JSON.stringify(results, null, 2))
