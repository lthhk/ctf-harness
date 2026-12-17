/**
 * Unit tests for the asynchronous reliability of the run store.
 *
 * Covered (the plan's UI01–UI06):
 *  - UI01: an event invalidates only the resources it touches, and they are
 *    refreshed inside one merged window;
 *  - UI02: a terminal event reconciles everything once;
 *  - UI03: one failing resource keeps the other data and reports its own error;
 *  - UI04: a 404 and a transport failure are different facts;
 *  - UI05/UI06: a stale response of the previous run never overwrites the
 *    current one, and a response that arrives after unmount is dropped.
 */
import { describe, expect, it, vi } from 'vitest'
import { createRunStore } from '../../src/stores/run'
import type { SseConnection, SseHandlers, SseTransport } from '../../src/api/stream'
import type {
  Artifact,
  EventPage,
  Message,
  ModelCall,
  Note,
  RunApi,
  RunEvent,
  RunSnapshot,
  ToolCall,
  Todo,
  Validation,
} from '../../src/api/client'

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

function makeEvent(seq: number, type = 'tool.started', data: Record<string, unknown> = {}): RunEvent {
  return {
    seq,
    event_type: type,
    level: 'L1',
    timestamp: `2026-01-01T00:00:${String(seq).padStart(2, '0')}Z`,
    correlation_id: null,
    call_state: null,
    data,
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

interface ApiOptions {
  /** Resources that reject with this error. */
  failing?: Record<string, Error>
  /** Resolve the snapshot after this many milliseconds. */
  snapshotDelayMs?: number
}

function makeApi(options: ApiOptions = {}) {
  const failing = options.failing ?? {}
  const calls: string[] = []

  function guard(name: string): void {
    calls.push(name)
    const error = failing[name]
    if (error) throw error
  }

  const api = {
    async getRun(runId: string): Promise<RunSnapshot> {
      guard('run')
      if (options.snapshotDelayMs) {
        await new Promise((resolve) => setTimeout(resolve, options.snapshotDelayMs))
      }
      return makeSnapshot(runId)
    },
    async getRunEvents(): Promise<EventPage> {
      return { items: [], last_seq: 0, limit: 500, after_seq: 0 }
    },
    async getRunMessages(): Promise<Message[]> {
      guard('messages')
      return []
    },
    async getRunNotes(): Promise<Note[]> {
      guard('notes')
      return []
    },
    async getRunTodos(): Promise<Todo[]> {
      guard('todos')
      return []
    },
    async getRunModelCalls(): Promise<ModelCall[]> {
      guard('modelCalls')
      return []
    },
    async getRunToolCalls(): Promise<ToolCall[]> {
      guard('toolCalls')
      return []
    },
    async getRunArtifacts(): Promise<Artifact[]> {
      guard('artifacts')
      return []
    },
    async getRunValidations(): Promise<Validation[]> {
      guard('validations')
      return []
    },
    async getRunContext(): Promise<never> {
      guard('context')
      throw Object.assign(new Error('not found'), { status: 404 })
    },
    async getRunReport(): Promise<string> {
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

  return { api, calls }
}

async function flush(times = 12): Promise<void> {
  for (let i = 0; i < times; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 0))
  }
}

describe('run store detail sync', () => {
  it('refreshes only the resources an event touches (UI01)', async () => {
    const transport = new FakeTransport()
    const { api, calls } = makeApi()
    const store = createRunStore({ api, transport, refreshWindowMs: 5 })

    await store.subscribe('run-1')
    calls.length = 0

    transport.last.emit(makeEvent(1, 'note.updated', { id: 'N-1', text: 'note' }))
    await flush()

    expect(calls).toContain('notes')
    expect(calls).not.toContain('todos')
    expect(calls).not.toContain('artifacts')
    expect(store.state.resources.notes.error).toBeNull()
    expect(store.state.resources.notes.updatedAt).not.toBeNull()
  })

  it('merges several events into one refresh window (UI01)', async () => {
    const transport = new FakeTransport()
    const { api, calls } = makeApi()
    const store = createRunStore({ api, transport, refreshWindowMs: 20 })

    await store.subscribe('run-1')
    calls.length = 0

    transport.last.emit(makeEvent(1, 'note.updated', { id: 'N-1', text: 'a' }))
    transport.last.emit(makeEvent(2, 'note.updated', { id: 'N-2', text: 'b' }))
    transport.last.emit(makeEvent(3, 'todo.updated', { id: 'T-1', text: 'c' }))
    await new Promise((resolve) => setTimeout(resolve, 60))
    await flush()

    // One window, not one request per event.
    expect(calls.filter((name) => name === 'notes')).toHaveLength(1)
    expect(calls.filter((name) => name === 'todos')).toHaveLength(1)
  })

  it('reconciles everything once when the run reaches a terminal state (UI02)', async () => {
    const transport = new FakeTransport()
    const { api, calls } = makeApi()
    const store = createRunStore({ api, transport, refreshWindowMs: 5 })

    await store.subscribe('run-1')
    calls.length = 0

    transport.last.emit(makeEvent(1, 'run.succeeded', { status: 'SUCCEEDED' }))
    await flush()

    for (const resource of ['messages', 'notes', 'todos', 'modelCalls', 'toolCalls',
      'artifacts', 'validations']) {
      expect(calls).toContain(resource)
    }
    expect(store.state.lastSyncedAt).not.toBeNull()
    expect(store.state.lastAppliedSeq).toBe(1)
  })

  it('keeps the other data when one resource fails and reports its own error (UI03)', async () => {
    const transport = new FakeTransport()
    const { api } = makeApi({ failing: { notes: new Error('notes endpoint down') } })
    const store = createRunStore({ api, transport, refreshWindowMs: 5 })

    await store.subscribe('run-1')

    expect(store.state.resources.notes.error).toContain('notes endpoint down')
    expect(store.state.resources.todos.error).toBeNull()
    expect(store.state.resources.todos.updatedAt).not.toBeNull()
  })

  it('tells a missing run apart from a failed request (UI04)', async () => {
    const transport = new FakeTransport()
    const missing = Object.assign(new Error('not found'), { status: 404 })
    const { api } = makeApi({ failing: { run: missing } })
    const store = createRunStore({ api, transport })

    await store.subscribe('run-1')
    expect(store.state.errorKind).toBe('not_found')

    const broken = makeApi({ failing: { run: new Error('network down') } })
    const second = createRunStore({ api: broken.api, transport: new FakeTransport() })
    await second.subscribe('run-2')
    expect(second.state.errorKind).toBe('failed')
  })

  it('never lets the previous run overwrite the current one (UI05)', async () => {
    const transport = new FakeTransport()
    const { api } = makeApi({ snapshotDelayMs: 30 })
    const store = createRunStore({ api, transport })

    const slow = store.subscribe('run-1')
    const fast = store.subscribe('run-2')
    await Promise.all([slow, fast])
    await flush()

    expect(store.state.runId).toBe('run-2')
    expect(store.state.snapshot?.run_id).toBe('run-2')
  })

  it('drops the responses of a run that was closed (UI06)', async () => {
    const transport = new FakeTransport()
    const { api } = makeApi()
    const store = createRunStore({ api, transport })

    await store.subscribe('run-1')
    const generation = store.state.subscriptionGeneration
    store.close()

    await store.refreshSnapshot()
    await flush()

    expect(store.state.subscriptionGeneration).toBe(generation)
    expect(store.state.snapshot?.run_id).toBe('run-1')
  })

  it('reports the context as missing only for a 404', async () => {
    const transport = new FakeTransport()
    const { api } = makeApi()
    const store = createRunStore({ api, transport })
    await store.subscribe('run-1')

    await expect(store.loadContext('req-1')).resolves.toBeNull()

    const broken = makeApi({ failing: { context: new Error('gateway timeout') } })
    const second = createRunStore({ api: broken.api, transport: new FakeTransport() })
    await second.subscribe('run-2')
    await expect(second.loadContext('req-1')).rejects.toThrow('gateway timeout')
  })

  it('does not report an unused request count as a known usage (UI13)', async () => {
    const transport = new FakeTransport()
    const { api } = makeApi()
    const store = createRunStore({ api, transport })

    await store.subscribe('run-1')

    expect(store.state.snapshot?.usage.requests).toBe(0)
    expect(store.state.snapshot?.usage.unknown).toBe(0)
  })
})

describe('run store resource retry', () => {
  it('clears the error of a resource after a successful retry', async () => {
    const transport = new FakeTransport()
    let fail = true
    const api = {
      async getRun(runId: string) {
        return makeSnapshot(runId)
      },
      async getRunEvents() {
        return { items: [], last_seq: 0, limit: 500, after_seq: 0 }
      },
      async getRunMessages() {
        return []
      },
      async getRunNotes() {
        if (fail) throw new Error('temporary')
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
        throw new Error('not found')
      },
      async getRunReport() {
        return ''
      },
      async postRunMessage() {
        return { queued: true, interaction: 'assisted' }
      },
      async cancelRun(runId: string) {
        return makeSnapshot(runId)
      },
      async rerunRun() {
        return { run_id: 'run-2', status: 'PENDING', created: true, request_id: null }
      },
    } as unknown as RunApi

    const store = createRunStore({ api, transport, refreshWindowMs: 5 })
    await store.subscribe('run-1')
    expect(store.state.resources.notes.error).toContain('temporary')

    fail = false
    await store.refreshResource('notes')
    expect(store.state.resources.notes.error).toBeNull()
    expect(store.state.resources.notes.updatedAt).not.toBeNull()
  })
})
