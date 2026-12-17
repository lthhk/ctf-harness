/**
 * Typed HTTP client for the CTF Harness API (`/api/v1`).
 *
 * The browser never holds model-backend credentials; it only talks to the
 * local FastAPI console backend, which owns the RunService.
 */

export const DEFAULT_API_BASE = '/api/v1'

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>

export interface Workspace {
  workspace_id: string
  description: string
  run_count: number
}

export interface Task {
  task_id: string
  challenge_id: string
  title: string
  workspace_id: string
  source_kind: string
  source_ref: string
  network_profile: string
  created_at: string
}

/** What one task of an imported task file became. */
export interface ImportedTask {
  challenge_id: string
  task_id: string
  title: string
  error: string
}

export interface TaskImportResult {
  catalog_path: string
  mode: string
  tasks: ImportedTask[]
  registered: number
  failed: number
}

/** One task in the queue. */
export interface QueueItem {
  index: number
  task_id: string
  challenge_id: string
  run_id: string
  status: string
  verification_status: string
  stop_code: string
  error: string
}

export interface TaskQueueState {
  status: string
  running: boolean
  items: QueueItem[]
  /** How the last queue ended; the tasks themselves are gone. */
  last?: { total?: number; done?: number; failed?: number; finished_at?: string }
  current: {
    index: number
    task_id?: string
    challenge_id?: string
    run_id?: string
    status?: string
  } | null
  started_at: string
  finished_at: string
  config: {
    enabled: boolean
    max_tasks: number
    stop_on_failure: boolean
    timeout_per_task_s: number
  }
}

export interface Usage {
  input_tokens: number
  output_tokens: number
  requests: number
  reported: number
  estimated: number
  unknown: number
  errors: number
  repairs: number
}

export interface RunCandidate {
  candidate_id: string
  candidate_hash: string
  origin: string
  format_verdict: string
  independent_verdict: string
  first_seen_attempt_id: string | null
  first_seen_artifact_ref: string | null
  notes: string
}

export interface RunSnapshot {
  run_id: string
  task_id: string | null
  /** The name of the task, the way the reader knows it. */
  task_title?: string
  challenge_id: string
  status: string
  verification_status: string
  // Shape result, source result and independent verdict are separate facts.
  flag_status: string
  final_answer: string | null
  candidates: RunCandidate[]
  reason: string | null
  stop_code: string | null
  model_id: string
  usage: Usage
  todo_count: number
  revision: number
  last_seq: number
  created_at: string
  ended_at: string | null
  execution_origin: string
  interaction: string
  active: boolean
  historical: boolean
  /** 'native' or 'legacy': a live execution or an imported record. Older
   *  payloads may not carry it; the UI then falls back to the other signals. */
  source?: string
  /** How the record entered the repository: native or imported. */
  ingest_method?: string
  /** What the run was judged on: the full answer or its shape only. */
  evaluation_scope?: string
  /** The judge version that produced the verdict, when one did. */
  judge_version?: string | null
}

export interface RunEvent {
  seq: number
  event_type: string
  level: string
  timestamp: string
  correlation_id: string | null
  call_state: string | null
  data: Record<string, unknown>
}

export interface EventPage {
  items: RunEvent[]
  last_seq: number
  limit: number
  after_seq: number
}

export interface Message {
  message_id: string
  seq: number
  role: string
  preview: string
  interaction: string
  created_at: string
}

export interface Note {
  entity_id: string
  revision: number
  text: string
  refs: string[]
  updated_at: string
}

export interface Todo {
  entity_id: string
  revision: number
  text: string
  status: string
  updated_at: string
}

export interface ModelCall {
  request_id: string
  turn_id: string
  attempt: number
  purpose: string
  actual_model: string
  input_tokens: number | null
  output_tokens: number | null
  usage_source: string
  finish_reason: string | null
  latency_ms: number | null
  error_code: string | null
}

export interface ToolCall {
  tool_call_id: string
  tool_name: string
  status: string
  exit_code: number | null
  error_category: string
  duration_ms: number | null
  summary: string
  started_at: string | null
  completed_at: string | null
}

export interface Artifact {
  artifact_id: string
  uri: string
  digest: string
  kind: string
  size_bytes: number
  relative_key: string
  created_at: string
}

export interface Validation {
  validation_id: string
  kind: string
  verdict: string
  candidate_hash: string
  validator_ref: string
  validator_version: string
  trace: string | null
  created_at: string
}

export interface ContextProjection {
  request_id: string
  input_budget: number | null
  estimated_tokens: number | null
  usage_source: string
  messages: number | null
  compacted_groups: number | null
  overflow: boolean | null
}

export interface SettingsStatus {
  model_configured: boolean
  backend: string
  executor_backend: string
  runtime_isolation: string
  database: string
  test_database: string
  runs: number
  tasks: number
  server_time: string
  /** 'configured' | 'missing' | 'unknown': the configuration exists or it does not.
   *  This is not a connectivity check. */
  config_state?: string
  /** The real service clock (ISO 8601). `server_time` is the project label. */
  service_time?: string
  model_id?: string
  thinking?: boolean
  token_limit?: number
  tool_call_limit?: number
  max_steps?: number
  wall_limit_s?: number
  model_requests?: number
  repair_requests?: number
  retried_requests?: number
  unknown_usage_calls?: number
  planned_slots?: number
  failed_slots?: number
  /** The most recent run: what the service is really using. */
  live_run_id?: string
  live_run_at?: string
  active_model_profile?: string
  /** Every model profile with the state of its credential. */
  model_profiles?: ModelProfile[]
  /** Every budget profile with its limits. */
  budget_profiles?: BudgetProfile[]
  /** The defaults a new run uses when it names no profile. */
  default_model_profile?: string
  default_budget_profile?: string
  [key: string]: unknown
}

export interface ModelProfile {
  name: string
  model_id: string
  backend: string
  base_url?: string
  /** 'configured' | 'missing' | 'not_required' | 'unknown' */
  credentials: string
  requires_key?: boolean
  context_window?: number
  /** Whether the profile thinks by default. */
  thinking_default?: boolean
  max_output_tokens?: number
  max_output_tokens_thinking?: number
}

export interface ConfigField {
  /** The full path of the field, e.g. `qwen3-14b.context.max_model_len`. */
  path: string
  /** The field inside its profile, e.g. `context.max_model_len`. */
  field: string
  label: string
  type: 'int' | 'float' | 'bool' | 'str'
  value: string | number | boolean
}

export interface ConfigGroup {
  name: string
  label: string
  fields: ConfigField[]
}

export interface ConfigFile {
  groups: ConfigGroup[]
}

export interface BudgetProfile {
  name: string
  max_tokens: number
  max_tool_calls: number
  max_steps: number
  max_wall_time_s: number
}

export interface EvaluationBatch {
  batch_id: string
  dataset_version: string
  frozen_config_digest: string
  status: string
  member_run_ids: string[]
  created_at: string
  finished_at: string | null
  [key: string]: unknown
}

/** One planned attempt of a batch and what became of it. */
export interface EvaluationSlot {
  slot_id: string
  task_id: string | null
  attempt_index: number
  slot_status: string
  run_id: string | null
  started_at: string | null
  finished_at: string | null
  error_reason: string | null
  replacement_for: string | null
  status?: string
  verification_status?: string
  stop_code?: string | null
  challenge_id?: string
}

export interface EvaluationDetail {
  batch: EvaluationBatch
  status: string
  plan: { planned_slots: number; started: number; not_started: number; failed: number }
  slots: EvaluationSlot[]
  metrics: Record<string, unknown>
  metrics_schema_version: string | null
  scoring: Record<string, unknown> | null
}

export interface EvaluationComparison {
  comparable: boolean
  reasons: string[]
  baseline: string
  batches: Array<{
    batch_id: string
    dataset_version: string
    frozen_config_digest: string
    status: string
    plan: { planned_slots: number; started: number; not_started: number; failed: number }
    metrics: Record<string, unknown>
  }>
  per_task: Array<{
    task_id: string
    batches: Record<string, Record<string, unknown>>
  }>
  metrics_schema_version: string | null
}

export interface Skill {
  name: string
  version: string
  description: string
  path: string
}

export interface SkillDetail extends Skill {
  status: string
  matchers: Record<string, unknown>
  body: string
}

export interface KnowledgeHit {
  source: string
  text: string
  score: number
  title?: string
  chunk_id?: string
  document_id?: string
}

/** A catalogue entry: a document that exists, with no relevance score. */
export interface KnowledgeDocument {
  source: string
  title: string
  heading?: string
  size_bytes: number
  document_id: string
}

export interface ArtifactContent {
  artifact_id: string
  kind: string
  size_bytes: number
  returned_bytes: number
  truncated: boolean
  binary: boolean
  content: string
}

export interface CreateRunResponse {
  run_id: string
  status: string
  created: boolean
  request_id: string | null
}

export interface CreateRunPayload {
  task_id: string
  model_profile?: string | null
  budget_profile?: string | null
  thinking_override?: boolean | null
  request_id?: string | null
  parent_run_id?: string | null
  mock?: boolean
  allow_targets?: string[]
}

export interface RerunPayload {
  model_profile?: string | null
  budget_profile?: string | null
  thinking_override?: boolean | null
  request_id?: string | null
}

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly requestId: string | null

  constructor(status: number, code: string, message: string, requestId: string | null = null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.requestId = requestId
  }
}

export type QueryValue = string | number | boolean | null | undefined

export interface RequestOptions {
  method?: string
  body?: unknown
  query?: Record<string, QueryValue>
  signal?: AbortSignal
  raw?: boolean
}

function defaultBaseUrl(): string {
  const env = (import.meta as unknown as { env?: Record<string, string | undefined> }).env
  return env?.VITE_API_BASE ?? DEFAULT_API_BASE
}

function buildUrl(base: string, path: string, query?: Record<string, QueryValue>): string {
  const suffix = path.startsWith('/') ? path : `/${path}`
  let url = `${base}${suffix}`
  if (query) {
    const parts: string[] = []
    for (const [key, value] of Object.entries(query)) {
      if (value === undefined || value === null || value === '') continue
      parts.push(`${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`)
    }
    if (parts.length) url += `?${parts.join('&')}`
  }
  return url
}

/**
 * The API surface used by the run store. Keeping it an interface lets the
 * unit tests substitute a deterministic double for the live backend.
 */
export interface RunApi {
  getRun(runId: string): Promise<RunSnapshot>
  getRunEvents(
    runId: string,
    params: { after_seq?: number; limit?: number; min_level?: string; types?: string[] },
  ): Promise<EventPage>
  getRunMessages(runId: string): Promise<Message[]>
  getRunNotes(runId: string): Promise<Note[]>
  getRunTodos(runId: string): Promise<Todo[]>
  getRunModelCalls(runId: string): Promise<ModelCall[]>
  getRunToolCalls(runId: string): Promise<ToolCall[]>
  getRunArtifacts(runId: string): Promise<Artifact[]>
  getRunValidations(runId: string): Promise<Validation[]>
  getRunContext(runId: string, requestId: string): Promise<ContextProjection>
  getRunReport(runId: string): Promise<string>
  postRunMessage(runId: string, text: string): Promise<{ queued: boolean; interaction: string }>
  cancelRun(runId: string): Promise<RunSnapshot>
  rerunRun(runId: string, payload: RerunPayload): Promise<CreateRunResponse>
}

export class ApiClient implements RunApi {
  readonly baseUrl: string
  private readonly fetchImpl: FetchLike

  constructor(baseUrl: string = defaultBaseUrl(), fetchImpl?: FetchLike) {
    this.baseUrl = baseUrl
    this.fetchImpl = fetchImpl ?? ((input, init) => globalThis.fetch(input, init))
  }

  async request<T>(path: string, options: RequestOptions = {}): Promise<T> {
    const url = buildUrl(this.baseUrl, path, options.query)
    const init: RequestInit = {
      method: options.method ?? 'GET',
      headers: { Accept: 'application/json' },
      signal: options.signal,
    }
    if (options.body !== undefined) {
      init.headers = { ...init.headers, 'Content-Type': 'application/json' }
      init.body = JSON.stringify(options.body)
    }

    const response = await this.fetchImpl(url, init)
    if (!response.ok) {
      let code = `HTTP_${response.status}`
      let message = response.statusText || `request failed: ${response.status}`
      let requestId: string | null = null
      try {
        const payload = (await response.json()) as {
          code?: string
          message?: string
          request_id?: string | null
        }
        if (payload?.code) code = payload.code
        if (payload?.message) message = payload.message
        requestId = payload?.request_id ?? null
      } catch {
        /* keep the HTTP-level message */
      }
      throw new ApiError(response.status, code, message, requestId)
    }

    if (options.raw) return (await response.text()) as unknown as T
    if (response.status === 204) return undefined as unknown as T
    const text = await response.text()
    if (!text) return undefined as unknown as T
    return JSON.parse(text) as T
  }

  // ---------- workspaces / tasks ----------
  getWorkspaces(): Promise<Workspace[]> {
    return this.request<Workspace[]>('/workspaces')
  }

  getTasks(filters: { challenge_id?: string; workspace_id?: string; source_kind?: string } = {}): Promise<Task[]> {
    return this.request<Task[]>('/tasks', { query: { ...filters } })
  }

  // ---------- runs ----------
  getRuns(params: {
    status?: string
    challenge_id?: string
    task_id?: string
    limit?: number
    offset?: number
  } = {}): Promise<{ items: RunSnapshot[]; total: number; limit: number; offset: number }> {
    return this.request('/runs', { query: params })
  }

  createRun(payload: CreateRunPayload): Promise<CreateRunResponse> {
    return this.request<CreateRunResponse>('/runs', { method: 'POST', body: payload })
  }

  getRun(runId: string): Promise<RunSnapshot> {
    return this.request<RunSnapshot>(`/runs/${encodeURIComponent(runId)}`)
  }

  getRunEvents(
    runId: string,
    params: { after_seq?: number; limit?: number; min_level?: string; types?: string[] } = {},
  ): Promise<EventPage> {
    return this.request<EventPage>(`/runs/${encodeURIComponent(runId)}/events`, {
      query: {
        after_seq: params.after_seq,
        limit: params.limit,
        min_level: params.min_level,
        types: params.types && params.types.length ? params.types.join(',') : undefined,
      },
    })
  }

  getRunMessages(runId: string): Promise<Message[]> {
    return this.request<Message[]>(`/runs/${encodeURIComponent(runId)}/messages`)
  }

  getRunNotes(runId: string): Promise<Note[]> {
    return this.request<Note[]>(`/runs/${encodeURIComponent(runId)}/notes`)
  }

  getRunTodos(runId: string): Promise<Todo[]> {
    return this.request<Todo[]>(`/runs/${encodeURIComponent(runId)}/todos`)
  }

  getRunModelCalls(runId: string): Promise<ModelCall[]> {
    return this.request<ModelCall[]>(`/runs/${encodeURIComponent(runId)}/model-calls`)
  }

  getRunToolCalls(runId: string): Promise<ToolCall[]> {
    return this.request<ToolCall[]>(`/runs/${encodeURIComponent(runId)}/tool-calls`)
  }

  getRunArtifacts(runId: string): Promise<Artifact[]> {
    return this.request<Artifact[]>(`/runs/${encodeURIComponent(runId)}/artifacts`)
  }

  getRunValidations(runId: string): Promise<Validation[]> {
    return this.request<Validation[]>(`/runs/${encodeURIComponent(runId)}/validations`)
  }

  getRunContext(runId: string, requestId: string): Promise<ContextProjection> {
    return this.request<ContextProjection>(
      `/runs/${encodeURIComponent(runId)}/context/${encodeURIComponent(requestId)}`,
    )
  }

  getRunReport(runId: string): Promise<string> {
    return this.request<string>(`/runs/${encodeURIComponent(runId)}/report`, { raw: true })
  }

  postRunMessage(runId: string, text: string): Promise<{ queued: boolean; interaction: string }> {
    return this.request(`/runs/${encodeURIComponent(runId)}/messages`, {
      method: 'POST',
      body: { text },
    })
  }

  cancelRun(runId: string): Promise<RunSnapshot> {
    return this.request<RunSnapshot>(`/runs/${encodeURIComponent(runId)}/cancel`, { method: 'POST' })
  }

  rerunRun(runId: string, payload: RerunPayload = {}): Promise<CreateRunResponse> {
    return this.request<CreateRunResponse>(`/runs/${encodeURIComponent(runId)}/rerun`, {
      method: 'POST',
      body: payload,
    })
  }

  // ---------- assets / evaluations / settings ----------
  getSkills(): Promise<Skill[]> {
    return this.request<Skill[]>('/skills')
  }

  getSkill(name: string): Promise<SkillDetail> {
    return this.request<SkillDetail>(`/skills/${encodeURIComponent(name)}`)
  }

  getRunSkills(runId: string): Promise<{ run_id: string; skill_versions: Record<string, string> }> {
    return this.request(`/runs/${encodeURIComponent(runId)}/skills`)
  }

  getArtifactContent(runId: string, artifactId: string): Promise<ArtifactContent> {
    return this.request<ArtifactContent>(
      `/runs/${encodeURIComponent(runId)}/artifacts/${encodeURIComponent(artifactId)}/content`,
    )
  }

  getKnowledge(query?: string, topK?: number): Promise<KnowledgeHit[]> {
    return this.request<KnowledgeHit[]>('/knowledge', { query: { query, top_k: topK } })
  }

  getKnowledgeDocuments(): Promise<KnowledgeDocument[]> {
    return this.request<KnowledgeDocument[]>('/knowledge/documents')
  }

  getEvaluations(): Promise<EvaluationBatch[]> {
    return this.request<EvaluationBatch[]>('/evaluations')
  }

  getEvaluation(batchId: string): Promise<EvaluationDetail> {
    return this.request<EvaluationDetail>(`/evaluations/${encodeURIComponent(batchId)}`)
  }

  compareEvaluations(batchIds: string[]): Promise<EvaluationComparison> {
    return this.request<EvaluationComparison>('/evaluations/compare', {
      query: { batch_ids: batchIds.join(',') },
    })
  }

  createEvaluation(payload: {
    dataset_version: string
    config?: Record<string, unknown>
    task_ids?: string[]
    repeats?: number
    model_profile?: string | null
    budget_profile?: string | null
  }): Promise<EvaluationBatch> {
    return this.request<EvaluationBatch>('/evaluations', { method: 'POST', body: payload })
  }

  getSettingsStatus(): Promise<SettingsStatus> {
    return this.request<SettingsStatus>('/settings/status')
  }

  /** Every configuration field the console may change. */
  getConfigOverview(): Promise<Record<string, ConfigFile>> {
    return this.request<Record<string, ConfigFile>>('/config/overview')
  }

  /** Change one configuration field. */
  setConfigValue(file: string, path: string, value: string | number | boolean): Promise<{
    ok: boolean
    file: string
    path: string
    value: string | number | boolean
  }> {
    return this.request('/config/value', {
      method: 'PUT',
      body: { file, path, value },
    })
  }

  // ---------- the task registry ----------
  /** The task file the operator fills in - one file for every mode. */
  getTaskTemplate(): Promise<Record<string, unknown>> {
    return this.request('/tasks/template')
  }

  /** Register every task of a task file. */
  importTasks(payload: { path?: string; content?: string; filename?: string }): Promise<TaskImportResult> {
    return this.request('/tasks/import', { method: 'POST', body: payload })
  }

  /** Register one task. */
  createTask(payload: {
    source_kind: string
    source_ref: string
    challenge_id?: string
  }): Promise<Task> {
    return this.request('/tasks', { method: 'POST', body: payload })
  }

  /** Remove a task from the list; its runs keep their record. */
  deleteTask(taskId: string, force = false): Promise<{ task_id: string; detached_runs: number }> {
    return this.request(`/tasks/${encodeURIComponent(taskId)}`, {
      method: 'DELETE',
      query: { force: force ? 1 : 0 },
    })
  }

  /** What the queue of consecutive tasks is doing. */
  getTaskQueue(): Promise<TaskQueueState> {
    return this.request('/task-queue')
  }

  /** Drop the record of the queue. */
  clearTaskQueue(): Promise<TaskQueueState> {
    return this.request('/task-queue', { method: 'DELETE' })
  }

  /** Stop the queue after the task that is running. */
  stopTaskQueue(): Promise<TaskQueueState> {
    return this.request('/task-queue/stop', { method: 'POST' })
  }

  /** Run the tasks one after another. */
  startTaskQueue(payload: {
    task_ids: string[]
    model_profile?: string
    budget_profile?: string
    thinking_override?: boolean
    /** Run without a model: the harness's own mock backend. */
    mock?: boolean
  }): Promise<TaskQueueState> {
    return this.request('/task-queue', { method: 'POST', body: payload })
  }

  /** Choose the model and budget a new run uses when it names no profile. */
  setSettingsDefaults(defaults: {
    model_profile?: string
    budget_profile?: string
  }): Promise<SettingsStatus> {
    return this.request<SettingsStatus>('/settings/defaults', {
      method: 'PUT',
      body: defaults,
    })
  }
}

/** Default client instance used by the pages. */
export const api = new ApiClient()

/**
 * A fresh idempotency key for run creation. The backend dedupes `POST /runs`
 * and `POST /runs/{id}/rerun` by `request_id`.
 */
export function newRequestId(prefix = 'web'): string {
  const cryptoRef = globalThis.crypto as Crypto | undefined
  if (cryptoRef && typeof cryptoRef.randomUUID === 'function') {
    return `${prefix}-${cryptoRef.randomUUID()}`
  }
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(16).slice(2)}`
}
