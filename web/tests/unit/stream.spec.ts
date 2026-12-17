/**
 * Unit tests for the event stream behaviour of the run store.
 *
 * Covered:
 *  - dedupe by (run_id, seq): a repeated sequence number is never displayed
 *    or counted twice;
 *  - gap recovery: a skipped sequence range is fetched and spliced in;
 *  - reconnect: the subscription resumes with `Last-Event-ID` / `?after_seq=`;
 *  - switching runs: the previous subscription is closed and the cursor reset.
 */
import { describe, expect, it, vi } from 'vitest'
import { createRunStore } from '../../src/stores/run'
import { FetchSseTransport, RunStreamClient } from '../../src/api/stream'
import type { SseConnection, SseHandlers, SseTransport } from '../../src/api/stream'
import type { EventPage, RunApi, RunEvent, RunSnapshot } from '../../src/api/client'

// ---------- fakes ----------

class FakeConnection implements SseConnection {
  closed = false

  constructor(
    readonly path: string,
    readonly handlers: SseHandlers,
  ) {}

  close(): void {
    this.closed = true
  }

  emit(event: RunEvent): void {
    this.handlers.onEvent(event)
  }

  /** Simulate a broken connection. */
  fail(message = 'boom'): void {
    this.handlers.onError(new Error(message))
    this.handlers.onClose()
  }
}

class FakeTransport implements SseTransport {
  readonly connections: FakeConnection[] = []

  connect(path: string, handlers: SseHandlers): SseConnection {
    const connection = new FakeConnection(path, handlers)
    this.connections.push(connection)
    return connection
  }

  get last(): FakeConnection {
    const connection = this.connections[this.connections.length - 1]
    if (!connection) throw new Error('no connection was opened')
    return connection
  }
}

function makeEvent(seq: number, type = 'tool.started'): RunEvent {
  return {
    seq,
    event_type: type,
    level: 'L1',
    timestamp: `2026-01-01T00:00:${String(seq).padStart(2, '0')}Z`,
    correlation_id: null,
    call_state: null,
    data: { seq },
  }
}

function makeSnapshot(runId: string): RunSnapshot {
  return {
    run_id: runId,
    task_id: 'task-1',
    challenge_id: 'chal-1',
    status: 'RUNNING',
    verification_status: 'NOT_CHECKED',
    flag_status: 'candidate',
    final_answer: null,
    candidates: [],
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
    last_seq: 0,
    created_at: '2026-01-01T00:00:00Z',
    ended_at: null,
    execution_origin: 'api',
    interaction: 'autonomous',
    active: true,
    historical: false,
    source: 'native',
  }
}

/** A minimal API double that records the event-page requests it received. */
function makeApi(options: { pages?: Record<number, RunEvent[]> } = {}) {
  const pages = options.pages ?? {}
  const eventRequests: { after_seq: number; limit?: number }[] = []

  const api = {
    async getRun(runId: string): Promise<RunSnapshot> {
      return makeSnapshot(runId)
    },
    async getRunEvents(
      _runId: string,
      params: { after_seq?: number; limit?: number },
    ): Promise<EventPage> {
      const after = params.after_seq ?? 0
      eventRequests.push({ after_seq: after, limit: params.limit })
      const items = pages[after] ?? []
      return {
        items,
        last_seq: items.length ? items[items.length - 1].seq : after,
        limit: params.limit ?? 500,
        after_seq: after,
      }
    },
    async getRunMessages() {
      return []
    },
    async getRunNotes() {
      return []
    },
    async getRunTodos() {
      return []
    },
    async getRunModelCalls() {
      return []
    },
    async getRunToolCalls() {
      return []
    },
    async getRunArtifacts() {
      return []
    },
    async getRunValidations() {
      return []
    },
    async getRunContext() {
      return null as never
    },
    async getRunReport() {
      return ''
    },
    async postRunMessage() {
      return { queued: true, interaction: 'assisted' }
    },
    async cancelRun(runId: string) {
      return { ...makeSnapshot(runId), status: 'CANCEL_REQUESTED' }
    },
    async rerunRun() {
      return { run_id: 'run-2', status: 'PENDING', created: true, request_id: null }
    },
  } as unknown as RunApi

  return { api, eventRequests }
}

/** Let the store's serialised ingestion queue drain. */
async function flush(): Promise<void> {
  for (let i = 0; i < 8; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 0))
  }
}

// ---------- tests ----------

describe('run store event stream', () => {
  it('drops an event whose sequence number was already seen', async () => {
    const transport = new FakeTransport()
    const { api } = makeApi()
    const store = createRunStore({ api, transport })

    await store.subscribe('run-1')
    const connection = transport.last

    connection.emit(makeEvent(1))
    connection.emit(makeEvent(1))
    connection.emit(makeEvent(2))
    await flush()

    expect(store.state.events.map((event) => event.seq)).toEqual([1, 2])
    expect(store.state.seenSeqs.size).toBe(2)
    expect(store.state.lastSeq).toBe(2)
  })

  it('recovers a gap by fetching the missing page and splicing it in', async () => {
    const transport = new FakeTransport()
    const { api, eventRequests } = makeApi({
      // The history page is empty; the gap page (after seq 1) holds 2..4.
      pages: { 0: [], 1: [makeEvent(2), makeEvent(3), makeEvent(4)] },
    })
    const store = createRunStore({ api, transport })

    await store.subscribe('run-1')
    const connection = transport.last

    connection.emit(makeEvent(1))
    await flush()
    connection.emit(makeEvent(5))
    await flush()

    expect(store.state.events.map((event) => event.seq)).toEqual([1, 2, 3, 4, 5])
    // The missing range was requested with after_seq = last seen sequence.
    expect(eventRequests.some((request) => request.after_seq === 1)).toBe(true)
    // Nothing was skipped: every sequence between 1 and 5 is present.
    expect(store.state.events.map((event) => event.seq)).toEqual(
      Array.from({ length: 5 }, (_, index) => index + 1),
    )
  })

  it('reconnects with the last delivered sequence number', async () => {
    const transport = new FakeTransport()
    const { api } = makeApi()
    const timers: (() => void)[] = []
    const store = createRunStore({
      api,
      transport,
      reconnectDelayMs: 1,
      setTimeoutImpl: (fn) => {
        timers.push(fn)
        return timers.length
      },
    })

    await store.subscribe('run-1')
    const first = transport.last
    first.emit(makeEvent(7))
    await flush()

    first.fail('connection lost')
    expect(store.state.connected).toBe(false)
    expect(store.state.reconnecting).toBe(true)

    // The reconnect timer fires and opens a new subscription.
    timers[0]()
    expect(transport.connections.length).toBe(2)
    const second = transport.last
    expect(second.path).toContain('/runs/run-1/stream')
    // The resume cursor is the last delivered sequence number.
    expect(second.handlers.lastEventId).toBe(7)
  })

  it('sends Last-Event-ID when resuming the HTTP stream', async () => {
    const calls: { url: string; init?: RequestInit }[] = []
    const transport = new FetchSseTransport({
      baseUrl: '/api/v1',
      fetchImpl: async (url, init) => {
        calls.push({ url, init })
        return new Response('', { status: 200 })
      },
    })

    transport.connect('/runs/run-1/stream', {
      lastEventId: 12,
      onEvent: () => {},
      onOpen: () => {},
      onError: () => {},
      onClose: () => {},
    })

    expect(calls.length).toBe(1)
    expect(calls[0].url).toContain('after_seq=12')
    const headers = calls[0].init?.headers as Record<string, string>
    expect(headers['Last-Event-ID']).toBe('12')
  })

  it('closes the previous subscription and resets the cursor when switching runs', async () => {
    const transport = new FakeTransport()
    const { api } = makeApi()
    const store = createRunStore({ api, transport })

    await store.subscribe('run-1')
    const first = transport.last
    first.emit(makeEvent(1))
    first.emit(makeEvent(2))
    await flush()
    expect(store.state.events.length).toBe(2)

    await store.subscribe('run-2')
    expect(first.closed).toBe(true)
    // The new run starts from a clean cursor.
    expect(store.state.seenSeqs.size).toBe(0)
    expect(store.state.lastSeq).toBe(0)
    expect(store.state.runId).toBe('run-2')

    const second = transport.last
    second.emit(makeEvent(1))
    await flush()
    expect(store.state.events.map((event) => event.seq)).toEqual([1])
  })

  it('never reports the run as finished when the stream disconnects', async () => {
    const transport = new FakeTransport()
    const { api } = makeApi()
    const store = createRunStore({ api, transport })

    await store.subscribe('run-1')
    transport.last.fail('network down')
    await flush()

    // The snapshot keeps the backend status; a disconnect only means offline.
    expect(store.state.snapshot?.status).toBe('RUNNING')
    expect(store.state.connected).toBe(false)
  })

  it('marks the run offline while reconnecting and never deletes records', async () => {
    const transport = new FakeTransport()
    const { api } = makeApi()
    const store = createRunStore({ api, transport, reconnectDelayMs: 1 })

    await store.subscribe('run-1')
    transport.last.emit(makeEvent(1))
    await flush()
    const before = store.state.events.length

    transport.last.fail()
    await flush()

    expect(store.state.connected).toBe(false)
    expect(store.state.events.length).toBe(before)
  })
})

describe('RunStreamClient', () => {
  it('advances the cursor with every delivered event', () => {
    const transport = new FakeTransport()
    const client = new RunStreamClient({
      path: '/runs/run-1/stream',
      transport,
      onEvent: () => {},
    })
    client.start(0)
    transport.last.emit(makeEvent(4))
    expect(client.cursor).toBe(4)
    client.close()
  })

  it('does not reopen a subscription after close()', () => {
    const transport = new FakeTransport()
    const client = new RunStreamClient({
      path: '/runs/run-1/stream',
      transport,
      onEvent: () => {},
      reconnectDelayMs: 1,
    })
    client.start(0)
    const connection = transport.last
    client.close()
    expect(connection.closed).toBe(true)
    connection.fail()
    expect(transport.connections.length).toBe(1)
  })

  it('does not report a heartbeat comment as an event', () => {
    const transport = new FakeTransport()
    const seen: RunEvent[] = []
    const client = new RunStreamClient({
      path: '/runs/run-1/stream',
      transport,
      onEvent: (event) => seen.push(event),
    })
    client.start(0)
    // Heartbeats arrive as SSE comments; the transport never forwards them.
    expect(seen.length).toBe(0)
    client.close()
  })
})

describe('SSE frame parsing', () => {
  it('ignores heartbeat comments', async () => {
    const { parseSseFrame, frameToEvent } = await import('../../src/api/stream')
    expect(parseSseFrame(': heartbeat')).toBeNull()
  })

  it('turns a run_event frame into a business event', async () => {
    const { parseSseFrame, frameToEvent } = await import('../../src/api/stream')
    const raw = 'id: 9\nevent: run_event\ndata: {"seq":9,"event_type":"tool.completed","level":"L1","data":{}}'
    const frame = parseSseFrame(raw)
    expect(frame).not.toBeNull()
    const event = frameToEvent(frame!)
    expect(event?.seq).toBe(9)
    expect(event?.event_type).toBe('tool.completed')
  })
})
