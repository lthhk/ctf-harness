/**
 * The run store: one plain reactive store (no Pinia) that owns the current
 * run snapshot, its event log and the live subscription.
 *
 * Hard rules implemented here:
 *  - dedupe by (run_id, seq): an already-seen sequence number is dropped and
 *    never displayed or counted twice;
 *  - gap recovery: if the next event skips sequence numbers, the missing page
 *    is fetched and spliced in — events are never silently skipped;
 *  - reconnect: the subscription resumes with `Last-Event-ID` / `?after_seq=`
 *    and a disconnect never implies that the run ended;
 *  - switching runs closes the previous subscription and resets the cursor;
 *  - subscription generation: every request captures (run id, generation) and
 *    only writes back when both still match, so a slow response of the previous
 *    run can never overwrite the current one;
 *  - event driven detail sync: an event invalidates the resources it touches and
 *    they are refreshed in one merged window; a terminal event reconciles
 *    everything once. A failing resource keeps the last good data and reports
 *    its own error.
 */
import { reactive } from 'vue'
import { api, ApiClient } from '../api/client'
import type {
  Artifact,
  ContextProjection,
  Message,
  ModelCall,
  Note,
  RunApi,
  RunEvent,
  RunSnapshot,
  ToolCall,
  Todo,
  Validation,
} from '../api/client'
import { FetchSseTransport, RunStreamClient } from '../api/stream'
import type { SseTransport } from '../api/stream'

/** The detail resources that the run page shows next to the log. */
export type DetailResource =
  | 'messages'
  | 'notes'
  | 'todos'
  | 'modelCalls'
  | 'toolCalls'
  | 'artifacts'
  | 'validations'

export interface ResourceState {
  loading: boolean
  error: string | null
  updatedAt: number | null
}

export interface RunStoreState {
  runId: string | null
  snapshot: RunSnapshot | null
  events: RunEvent[]
  seenSeqs: Set<number>
  lastSeq: number
  connected: boolean
  connecting: boolean
  reconnecting: boolean
  loading: boolean
  error: string | null
  /** 'not_found' means the run does not exist; 'failed' is a transport or server fault. */
  errorKind: 'not_found' | 'failed' | null
  messages: Message[]
  notes: Note[]
  todos: Todo[]
  modelCalls: ModelCall[]
  toolCalls: ToolCall[]
  artifacts: Artifact[]
  validations: Validation[]
  /** Bumped on every subscription; stale responses are dropped. */
  subscriptionGeneration: number
  /** The highest event sequence that is reflected in the detail panels. */
  lastAppliedSeq: number
  /** When the details were last synchronised (ms). */
  lastSyncedAt: number | null
  /** True while a detail refresh is in flight. */
  syncing: boolean
  /** Per resource loading / error / last update. */
  resources: Record<DetailResource, ResourceState>
}

export interface RunStoreOptions {
  api?: RunApi
  transport?: SseTransport
  pageSize?: number
  reconnectDelayMs?: number
  maxReconnectDelayMs?: number
  /** Merged refresh window in ms (the plan's 250-500 ms starting value). */
  refreshWindowMs?: number
  /** Injected for deterministic tests. */
  setTimeoutImpl?: (fn: () => void, ms: number) => unknown
  clearTimeoutImpl?: (handle: unknown) => void
}

export interface RunStore {
  state: RunStoreState
  subscribe(runId: string): Promise<void>
  close(): void
  refreshSnapshot(): Promise<void>
  refreshDetails(): Promise<void>
  refreshResource(resource: DetailResource): Promise<void>
  sendMessage(text: string): Promise<boolean>
  cancel(): Promise<void>
  rerun(payload?: {
    model_profile?: string | null
    budget_profile?: string | null
    thinking_override?: boolean | null
    request_id?: string | null
  }): Promise<string | null>
  loadContext(requestId: string): Promise<ContextProjection | null>
  ingest(event: RunEvent): Promise<void>
}

const HISTORY_PAGE_SIZE = 500
const DEFAULT_REFRESH_WINDOW_MS = 300

/** Terminal run states — the backend reports them in the snapshot. */
const TERMINAL_STATUSES = [
  'SUCCEEDED',
  'COMPLETED',
  'EXHAUSTED',
  'STOPPED',
  'FAILED',
  'CANCELLED',
  'INTERRUPTED',
]

const TERMINAL_EVENTS = new Set([
  'run.finished',
  'run.succeeded',
  'run.failed',
  'run.exhausted',
  'run.cancelled',
  'run.stopped',
  'run.interrupted',
])

/**
 * Which detail resources an event touches. Only the affected ones are refreshed;
 * the log growing must not re-request every panel.
 */
const EVENT_RESOURCES: Record<string, DetailResource[]> = {
  'note.updated': ['notes'],
  'todo.updated': ['todos'],
  'assistant.message': ['messages'],
  'user.message': ['messages'],
  'model.responded': ['modelCalls'],
  'model.requested': ['modelCalls'],
  'tool.completed': ['toolCalls', 'artifacts'],
  'tool.failed': ['toolCalls'],
  'artifact.created': ['artifacts'],
  'validation.recorded': ['validations'],
  'candidate.registered': ['validations'],
  'transcript.match': ['validations'],
  'progress.assessed': [],
}

const ALL_RESOURCES: DetailResource[] = [
  'messages',
  'notes',
  'todos',
  'modelCalls',
  'toolCalls',
  'artifacts',
  'validations',
]

function emptyResource(): ResourceState {
  return { loading: false, error: null, updatedAt: null }
}

/** A 404 means the run does not exist; anything else is a transport fault. */
function isNotFound(error: unknown): boolean {
  return Boolean(error && typeof error === 'object' && (error as { status?: number }).status === 404)
}

function isFinished(snapshot: RunSnapshot | null): boolean {
  if (!snapshot) return false
  return !snapshot.active && TERMINAL_STATUSES.includes(snapshot.status)
}

export function createRunStore(options: RunStoreOptions = {}): RunStore {
  const client: RunApi = options.api ?? (api as ApiClient)
  const transport: SseTransport =
    options.transport ?? new FetchSseTransport({ baseUrl: (api as ApiClient).baseUrl })
  const pageSize = options.pageSize ?? HISTORY_PAGE_SIZE
  const refreshWindow = options.refreshWindowMs ?? DEFAULT_REFRESH_WINDOW_MS
  const setTimeoutImpl =
    options.setTimeoutImpl ?? ((fn: () => void, ms: number) => setTimeout(fn, ms))
  const clearTimeoutImpl =
    options.clearTimeoutImpl ?? ((handle: unknown) => clearTimeout(handle as ReturnType<typeof setTimeout>))

  const state = reactive<RunStoreState>({
    runId: null,
    snapshot: null,
    events: [],
    seenSeqs: new Set<number>(),
    lastSeq: 0,
    connected: false,
    connecting: false,
    reconnecting: false,
    loading: false,
    error: null,
    errorKind: null,
    messages: [],
    notes: [],
    todos: [],
    modelCalls: [],
    toolCalls: [],
    artifacts: [],
    validations: [],
    subscriptionGeneration: 0,
    lastAppliedSeq: 0,
    lastSyncedAt: null,
    syncing: false,
    resources: {
      messages: emptyResource(),
      notes: emptyResource(),
      todos: emptyResource(),
      modelCalls: emptyResource(),
      toolCalls: emptyResource(),
      artifacts: emptyResource(),
      validations: emptyResource(),
    },
  })

  let stream: RunStreamClient | null = null
  /** Serialises event ingestion so a gap recovery cannot interleave. */
  let queue: Promise<void> = Promise.resolve()
  /** Pending merged refresh. */
  let refreshTimer: unknown = null
  const pendingResources = new Set<DetailResource>()

  function enqueue(task: () => Promise<void>): Promise<void> {
    queue = queue.then(task).catch((error: unknown) => {
      state.error = error instanceof Error ? error.message : String(error)
    })
    return queue
  }

  function resetRunState(runId: string | null): void {
    state.runId = runId
    state.snapshot = null
    state.events = []
    state.seenSeqs = new Set<number>()
    state.lastSeq = 0
    state.connected = false
    state.connecting = false
    state.reconnecting = false
    state.error = null
    state.errorKind = null
    state.messages = []
    state.notes = []
    state.todos = []
    state.modelCalls = []
    state.toolCalls = []
    state.artifacts = []
    state.validations = []
    state.lastAppliedSeq = 0
    state.lastSyncedAt = null
    state.syncing = false
    for (const key of ALL_RESOURCES) state.resources[key] = emptyResource()
    pendingResources.clear()
    if (refreshTimer !== null) {
      clearTimeoutImpl(refreshTimer)
      refreshTimer = null
    }
  }

  /** Insert an event keeping the log sorted by sequence number. */
  function insertEvent(event: RunEvent): void {
    if (state.seenSeqs.has(event.seq)) return
    state.seenSeqs.add(event.seq)
    if (event.seq > state.lastSeq) state.lastSeq = event.seq

    const items = state.events as RunEvent[]
    let low = 0
    let high = items.length
    while (low < high) {
      const mid = (low + high) >> 1
      if (items[mid].seq < event.seq) low = mid + 1
      else high = mid
    }
    if (low < items.length && items[low].seq === event.seq) return
    items.splice(low, 0, event)
  }

  /** Fetch the events that were skipped and splice them into the log. */
  async function recoverGap(afterSeq: number): Promise<void> {
    const runId = state.runId
    const generation = state.subscriptionGeneration
    if (!runId) return
    let cursor = afterSeq
    for (let page = 0; page < 20; page += 1) {
      const result = await client.getRunEvents(runId, { after_seq: cursor, limit: pageSize })
      if (generation !== state.subscriptionGeneration || state.runId !== runId) return
      if (!result || !result.items || !result.items.length) break
      for (const event of result.items) insertEvent(event)
      // `last_seq` is the run's highest seq, not this page's: advancing to it
      // skipped every remaining page. The page's own last item is the cursor.
      const next = Number(result.items[result.items.length - 1]?.seq ?? cursor)
      if (next <= cursor) break
      cursor = next
      if (result.items.length < pageSize) break
    }
  }

  /**
   * Ingest one streamed event.
   * Dedupe by seq, recover gaps, then append.
   */
  async function ingest(event: RunEvent): Promise<void> {
    if (!event || !Number.isFinite(Number(event.seq))) return
    const seq = Number(event.seq)
    if (state.seenSeqs.has(seq)) return

    if (state.lastSeq > 0 && seq > state.lastSeq + 1) {
      await recoverGap(state.lastSeq)
    }
    if (state.seenSeqs.has(seq)) return
    insertEvent(event)
    scheduleRefresh(event)
  }

  async function loadHistory(runId: string): Promise<void> {
    const generation = state.subscriptionGeneration
    let cursor = 0
    for (let page = 0; page < 200; page += 1) {
      const result = await client.getRunEvents(runId, { after_seq: cursor, limit: pageSize })
      if (generation !== state.subscriptionGeneration) return
      if (!result || !result.items || !result.items.length) break
      for (const event of result.items) insertEvent(event)
      const next = Number(result.items[result.items.length - 1]?.seq ?? cursor)
      if (next <= cursor) break
      cursor = next
      if (result.items.length < pageSize) break
    }
  }

  async function refreshSnapshot(): Promise<void> {
    const runId = state.runId
    const generation = state.subscriptionGeneration
    if (!runId) return
    const snapshot = await client.getRun(runId)
    if (generation !== state.subscriptionGeneration || state.runId !== runId) return
    state.snapshot = snapshot
  }

  /** Fetch one detail resource; a failure keeps the previous data. */
  async function refreshResource(resource: DetailResource): Promise<void> {
    const runId = state.runId
    const generation = state.subscriptionGeneration
    if (!runId) return
    const entry = state.resources[resource]
    entry.loading = true
    try {
      const value = await fetchResource(resource, runId)
      if (generation !== state.subscriptionGeneration || state.runId !== runId) return
      applyResource(resource, value)
      entry.error = null
      entry.updatedAt = Date.now()
    } catch (error) {
      if (generation !== state.subscriptionGeneration || state.runId !== runId) return
      entry.error = error instanceof Error ? error.message : String(error)
    } finally {
      if (generation === state.subscriptionGeneration && state.runId === runId) entry.loading = false
    }
  }

  async function fetchResource(
    resource: DetailResource,
    runId: string,
  ): Promise<unknown[] | null> {
    switch (resource) {
      case 'messages':
        return client.getRunMessages(runId)
      case 'notes':
        return client.getRunNotes(runId)
      case 'todos':
        return client.getRunTodos(runId)
      case 'modelCalls':
        return client.getRunModelCalls(runId)
      case 'toolCalls':
        return client.getRunToolCalls(runId)
      case 'artifacts':
        return client.getRunArtifacts(runId)
      case 'validations':
        return client.getRunValidations(runId)
      default:
        return null
    }
  }

  function applyResource(resource: DetailResource, value: unknown[] | null): void {
    const items = value ?? []
    switch (resource) {
      case 'messages':
        state.messages = items as Message[]
        break
      case 'notes':
        state.notes = items as Note[]
        break
      case 'todos':
        state.todos = items as Todo[]
        break
      case 'modelCalls':
        state.modelCalls = items as ModelCall[]
        break
      case 'toolCalls':
        state.toolCalls = items as ToolCall[]
        break
      case 'artifacts':
        state.artifacts = items as Artifact[]
        break
      case 'validations':
        state.validations = items as Validation[]
        break
      default:
        break
    }
  }

  /** Merge the invalidated resources into one refresh window. */
  function scheduleRefresh(event: RunEvent): void {
    const touched = EVENT_RESOURCES[event.event_type]
    if (touched) for (const resource of touched) pendingResources.add(resource)
    if (TERMINAL_EVENTS.has(event.event_type)) {
      // A terminal event reconciles everything once.
      for (const resource of ALL_RESOURCES) pendingResources.add(resource)
      void enqueue(reconcile)
      return
    }
    if (!pendingResources.size) return
    if (refreshTimer !== null) return
    refreshTimer = setTimeoutImpl(() => {
      refreshTimer = null
      const resources = Array.from(pendingResources)
      pendingResources.clear()
      void enqueue(async () => {
        state.syncing = true
        try {
          for (const resource of resources) await refreshResource(resource)
          state.lastAppliedSeq = state.lastSeq
          state.lastSyncedAt = Date.now()
        } finally {
          state.syncing = false
        }
      })
    }, refreshWindow)
  }

  /** The final reconciliation when a run reaches a terminal state. */
  async function reconcile(): Promise<void> {
    state.syncing = true
    try {
      await refreshSnapshot()
      for (const resource of ALL_RESOURCES) await refreshResource(resource)
      state.lastAppliedSeq = state.lastSeq
      state.lastSyncedAt = Date.now()
    } finally {
      state.syncing = false
    }
  }

  async function refreshDetails(): Promise<void> {
    const runId = state.runId
    const generation = state.subscriptionGeneration
    if (!runId) return
    state.syncing = true
    try {
      for (const resource of ALL_RESOURCES) await refreshResource(resource)
      if (generation !== state.subscriptionGeneration) return
      state.lastAppliedSeq = state.lastSeq
      state.lastSyncedAt = Date.now()
    } finally {
      if (generation === state.subscriptionGeneration) state.syncing = false
    }
  }

  function closeStream(): void {
    if (stream) {
      stream.close()
      stream = null
    }
    state.connected = false
    state.connecting = false
    state.reconnecting = false
  }

  async function subscribe(runId: string): Promise<void> {
    // Switching runs closes the previous subscription and resets the cursor.
    closeStream()
    state.subscriptionGeneration += 1
    resetRunState(runId)
    state.loading = true
    try {
      await refreshSnapshot()
      await loadHistory(runId)
      await refreshDetails()
    } catch (error) {
      state.error = error instanceof Error ? error.message : String(error)
      state.errorKind = isNotFound(error) ? 'not_found' : 'failed'
      state.loading = false
      return
    }
    state.loading = false

    stream = new RunStreamClient({
      path: `/runs/${encodeURIComponent(runId)}/stream`,
      transport,
      onEvent: (event) => {
        void enqueue(() => ingest(event))
      },
      onOpen: () => {
        state.connected = true
        state.connecting = false
        state.reconnecting = false
      },
      onDisconnect: () => {
        // A disconnect never means the run ended; it only means we are offline.
        state.connected = false
        state.connecting = false
        state.reconnecting = true
        if (isFinished(state.snapshot)) {
          // The backend itself reports the run as finished — there is nothing
          // left to tail, so the subscription is closed instead of retried.
          state.reconnecting = false
          stream?.close()
        }
      },
      onReconnect: () => {
        state.reconnecting = true
        state.connected = false
        state.connecting = true
      },
      reconnectDelayMs: options.reconnectDelayMs,
      maxReconnectDelayMs: options.maxReconnectDelayMs,
      setTimeoutImpl: options.setTimeoutImpl,
    })
    state.connecting = true
    stream.start(state.lastSeq)
  }

  async function sendMessage(text: string): Promise<boolean> {
    if (!state.runId) return false
    const result = await client.postRunMessage(state.runId, text)
    await refreshDetails()
    return Boolean(result?.queued)
  }

  async function cancel(): Promise<void> {
    if (!state.runId) return
    state.snapshot = await client.cancelRun(state.runId)
  }

  async function rerun(payload: {
    model_profile?: string | null
    budget_profile?: string | null
    thinking_override?: boolean | null
    request_id?: string | null
  } = {}): Promise<string | null> {
    if (!state.runId) return null
    const result = await client.rerunRun(state.runId, payload)
    return result?.run_id ?? null
  }

  /**
   * The context projection of one request.
   *
   * A missing record and a failed request are different facts: only a 404
   * returns null, every other failure is raised so the caller can say what
   * actually happened.
   */
  async function loadContext(requestId: string): Promise<ContextProjection | null> {
    if (!state.runId) return null
    try {
      return await client.getRunContext(state.runId, requestId)
    } catch (error) {
      if (isNotFound(error)) return null
      throw error
    }
  }

  return {
    state,
    subscribe,
    close: closeStream,
    refreshSnapshot,
    refreshDetails,
    refreshResource,
    sendMessage,
    cancel,
    rerun,
    loadContext,
    ingest,
  }
}

/** Shared store instance used by the pages. */
export const runStore = createRunStore()
