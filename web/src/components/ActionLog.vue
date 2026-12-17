<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import EmptyState from './EmptyState.vue'
import type { RunEvent } from '../api/client'

const props = withDefaults(
  defineProps<{
    events: RunEvent[]
    connected: boolean
    /** The run's last sequence number, when the caller knows it. */
    lastSeq?: number | null
  }>(),
  { lastSeq: null },
)

/**
 * The log filter is a *view* filter: it only decides what is rendered.
 * Nothing is deleted in the backend and no destructive request is sent.
 */
const visibleLevels = ref<Record<string, boolean>>({ L0: true, L1: true, L2: false, L3: false })
const keyword = ref('')
const kindFilter = ref<'all' | 'tool' | 'model' | 'run'>('all')
/** Manual pause of the auto-scroll; the model keeps running either way. */
const paused = ref(false)
/** True while the reader sits at the bottom of the list. */
const atBottom = ref(true)
/** Events that arrived while the reader was reading somewhere else. */
const pending = ref(0)
const listEl = ref<HTMLElement | null>(null)

const LEVELS = ['L0', 'L1', 'L2', 'L3']
/** Distance from the bottom that still counts as "at the bottom". */
const BOTTOM_THRESHOLD = 24

interface LogEntry {
  summary: string
  searchText: string
  pretty: string
}

function levelOf(event: RunEvent): string {
  return (event.level || 'L1').toUpperCase()
}

function text(value: unknown): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return ''
}

function listText(value: unknown): string {
  if (Array.isArray(value)) {
    return value.map((item) => text(item)).filter(Boolean).join(', ')
  }
  return text(value)
}

/** A missing number is unknown, never zero. */
function numberText(value: unknown): string {
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  if (typeof value === 'string' && value.trim() !== '' && Number.isFinite(Number(value))) {
    return value.trim()
  }
  return '未知'
}

function durationText(value: unknown): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '未知'
  return `${(value / 1000).toFixed(1)}s`
}

function tokenText(value: unknown, usageSource: unknown): string {
  if (text(usageSource).toLowerCase() === 'unknown') return '未知'
  if (typeof value !== 'number' || !Number.isFinite(value)) return '未知'
  return String(value)
}

function truncate(value: unknown, max = 80): string {
  const flat = text(value).replace(/\s+/g, ' ').trim()
  if (!flat) return ''
  return flat.length > max ? `${flat.slice(0, max)}…` : flat
}

function shortHash(value: unknown): string {
  const raw = text(value)
  if (!raw) return ''
  const hex = raw.startsWith('sha256:') ? raw.slice(7) : raw
  return hex.length > 12 ? `${hex.slice(0, 12)}…` : hex
}

function validationKindLabel(value: unknown): string {
  switch (text(value).toLowerCase()) {
    case 'independent':
      return '独立验收'
    case 'format':
      return '格式校验'
    case 'unavailable':
    case 'none':
      return '无可用验证器'
    case 'evidence':
      return '证据校验'
    default:
      return text(value) || '未知类型'
  }
}

/** An unknown event type shows its type plus at most two short scalars. */
function unknownSummary(event: RunEvent): string {
  const data = (event.data ?? {}) as Record<string, unknown>
  const parts: string[] = []
  for (const [key, value] of Object.entries(data)) {
    if (parts.length >= 2) break
    if (value === null || value === undefined || typeof value === 'object') continue
    const rendered = truncate(value, 40)
    if (!rendered) continue
    parts.push(`${key}=${rendered}`)
  }
  return [event.event_type || 'unknown', ...parts].join(' · ')
}

/**
 * A deterministic, human readable summary built from the event type and a few
 * known fields. No model is called and the raw payload never lands in the row.
 */
function summarise(event: RunEvent): string {
  const data = (event.data ?? {}) as Record<string, unknown>
  switch (event.event_type) {
    case 'run.created':
      return `run created · 挑战 ${text(data.challenge_id) || '未关联挑战'}`
    case 'run.prepared':
      return `run prepared · profile ${text(data.profile) || '未知'}`
    case 'run.started':
      return `run started · 模型 ${text(data.model) || '未知'} · max_steps ${numberText(data.max_steps)}`
    case 'run.recon.completed':
      return `recon 完成 · facts ${numberText(data.facts)}`
    case 'skill.selected':
      return `skill 选择 · ${listText(data.skills) || '无'}`
    case 'skill.loaded':
      return `skill 加载 · ${listText(data.skills) || '无'}`
    case 'knowledge.retrieved':
      return `knowledge 检索 · ${numberText(data.count)} 条`
    case 'hypothesis.created':
      return `hypothesis ${text(data.attempt_id) || text(data.hypothesis_id) || '—'}`
    case 'hypothesis.updated':
      return `hypothesis ${text(data.attempt_id) || '—'} · ${text(data.outcome) || '结果未知'}`
    case 'tool.started':
      return `${text(data.tool) || 'tool'} · 开始 · ${text(data.tool_call_id) || '—'}`
    case 'tool.completed':
      return [
        text(data.tool) || 'tool',
        `exit ${numberText(data.exit_code)}`,
        durationText(data.duration_ms),
      ].join(' · ')
    case 'tool.failed':
      return [
        text(data.tool) || 'tool',
        '失败',
        text(data.error_category) || text(data.status),
        truncate(data.summary, 60),
      ]
        .filter(Boolean)
        .join(' · ')
    case 'artifact.created':
      return `artifact ${text(data.uri) || '—'}`
    case 'flag.candidate_found':
      return `候选出现 · 首次见 ${text(data.first_seen_attempt_id) || '未知'} · ${
        text(data.first_seen_artifact_ref) || '无产物引用'
      }`
    case 'candidate.registered':
      return `候选 ${shortHash(data.candidate_hash) || text(data.candidate_id) || '—'} · 来源 ${
        text(data.origin) || '未知'
      }`
    case 'transcript.match':
      return `transcript 命中 · ${shortHash(data.candidate_hash) || text(data.candidate_id) || '—'}`
    case 'flag.validation.completed':
      return `flag 校验 · ${text(data.status) || '状态未知'}`
    case 'model.requested':
      return `model 请求 · turn ${text(data.turn_id) || '—'} · attempt ${numberText(
        data.attempt,
      )} · ${text(data.purpose) || '—'}`
    case 'model.responded':
      return `in ${tokenText(data.input_tokens, data.usage_source)} / out ${tokenText(
        data.output_tokens,
        data.usage_source,
      )} · ${durationText(data.latency_ms)}`
    case 'model.error':
      return `model 错误 · ${text(data.error_code) || '未知错误'} · ${text(data.purpose) || '—'}`
    case 'action.invalid':
      return `动作无效 · ${text(data.error_type) || '未知原因'} · ${truncate(data.error, 60)}`
    case 'turn.started':
      return `turn 开始 · ${text(data.turn_id) || '—'}`
    case 'turn.completed':
      return `turn 结束 · ${text(data.turn_id) || '—'} · ${text(data.outcome) || '结果未知'}`
    case 'action.validated':
      return `动作校验通过 · ${text(data.action_id) || '—'}`
    case 'request.admitted':
      return `请求准入 · ${text(data.request_id) || '—'}`
    case 'request.settled':
      return `请求结算 · ${text(data.request_id) || '—'}`
    case 'validation.recorded':
      return `${text(data.verdict).toUpperCase() || 'VERDICT_UNKNOWN'} · ${validationKindLabel(
        data.kind,
      )}`
    case 'user.message':
      return `用户消息 · ${truncate(data.preview || data.text, 70)}`
    case 'assistant.message':
      return `助手消息 · ${truncate(data.preview || data.text, 70)}`
    case 'todo.updated':
      return `todo ${text(data.id) || text(data.entity_id) || '—'} · ${text(data.status) || 'pending'}`
    case 'note.updated':
      return `note ${text(data.id) || text(data.entity_id) || '—'} · ${truncate(data.text, 70)}`
    case 'context.compacted':
      return `上下文压缩 · ${text(data.method) || '—'} · ${numberText(data.before_tokens)} → ${numberText(
        data.after_tokens,
      )}`
    case 'progress.assessed':
      return `进度评估 · ${text(data.state) || '—'} · 重复 ${numberText(data.repeat_count)}`
    case 'runtime.status':
      return `runtime ${text(data.status) || '—'} · ${text(data.backend) || '未知后端'}`
    default:
      return unknownSummary(event)
  }
}

/**
 * The summary and the searchable text are computed once per event and cached
 * by sequence number, so a keystroke never re-serialises the whole log.
 */
const entryCache = new Map<number, LogEntry>()
let cachedEvents: RunEvent[] | null = null

function buildEntry(event: RunEvent): LogEntry {
  const data = event.data ?? {}
  const summary = summarise(event)
  return {
    summary,
    searchText: `${event.seq} ${event.event_type} ${summary} ${JSON.stringify(data)}`.toLowerCase(),
    pretty: JSON.stringify(data, null, 2),
  }
}

/** Only the events that are new are summarised; the rest stay cached. */
function syncEntries(): void {
  const events = props.events
  if (cachedEvents !== events) {
    entryCache.clear()
    cachedEvents = events
  }
  for (const event of events) {
    if (entryCache.has(event.seq)) continue
    entryCache.set(event.seq, buildEntry(event))
  }
}

watch(() => [props.events, props.events.length] as const, syncEntries, { immediate: true })

function entryOf(event: RunEvent): LogEntry {
  const cached = entryCache.get(event.seq)
  if (cached) return cached
  const entry = buildEntry(event)
  entryCache.set(event.seq, entry)
  return entry
}

function matchesKind(event: RunEvent): boolean {
  const type = event.event_type || ''
  switch (kindFilter.value) {
    case 'tool':
      return type.startsWith('tool.') || type.startsWith('action.')
    case 'model':
      return type.startsWith('model.') || type.startsWith('context.')
    case 'run':
      return type.startsWith('run.')
    default:
      return true
  }
}

function matchesKeyword(event: RunEvent): boolean {
  const term = keyword.value.trim().toLowerCase()
  if (!term) return true
  return entryOf(event).searchText.includes(term)
}

const displayed = computed(() =>
  props.events.filter(
    (event) =>
      visibleLevels.value[levelOf(event)] === true &&
      matchesKind(event) &&
      matchesKeyword(event),
  ),
)

const total = computed(() => props.events.length)

/**
 * Only the newest matching rows are rendered. The filter still runs over the
 * whole loaded set, and the count of matching rows is always shown, so a
 * capped render never hides the fact that older rows exist.
 */
const RENDER_STEP = 400
const renderLimit = ref(RENDER_STEP)

const matching = computed<number>(() => displayed.value.length)
const rendered = computed<RunEvent[]>(() => {
  const list = displayed.value
  if (list.length <= renderLimit.value) return list
  return list.slice(list.length - renderLimit.value)
})
const hiddenByRenderCap = computed<number>(() => matching.value - rendered.value.length)

function renderMore(): void {
  renderLimit.value += RENDER_STEP
}

const lastLoadedSeq = computed(() => {
  let max = 0
  for (const event of props.events) {
    if (event.seq > max) max = event.seq
  }
  return max
})

/** The log only knows the range it actually loaded. */
const rangeText = computed(() => {
  const loaded = total.value
  const runTotal = props.lastSeq
  if (typeof runTotal === 'number' && runTotal > loaded) {
    return `已加载 ${loaded} / 共 ${runTotal} 条`
  }
  return `已加载 ${loaded} 条（最新 seq ${lastLoadedSeq.value}）`
})

/** Missing sequences mean the history was not loaded completely. */
const historyMissing = computed(() => {
  const runTotal = props.lastSeq
  if (typeof runTotal === 'number' && runTotal > total.value) return true
  return lastLoadedSeq.value > total.value
})

function toggleLevel(level: string): void {
  visibleLevels.value = { ...visibleLevels.value, [level]: !visibleLevels.value[level] }
}

function resetFilters(): void {
  visibleLevels.value = { L0: true, L1: true, L2: false, L3: false }
  keyword.value = ''
  kindFilter.value = 'all'
}

function isAtBottom(el: HTMLElement): boolean {
  return el.scrollHeight - el.scrollTop - el.clientHeight <= BOTTOM_THRESHOLD
}

function onScroll(): void {
  const el = listEl.value
  if (!el) return
  const bottom = isAtBottom(el)
  if (bottom === atBottom.value) return
  atBottom.value = bottom
  if (bottom) pending.value = 0
}

function scrollToBottom(): void {
  const el = listEl.value
  if (el) el.scrollTop = el.scrollHeight
}

/** New events follow the reader only while the reader sits at the bottom. */
watch(
  () => props.events.length,
  async (count, previous) => {
    const added = count - previous
    if (added <= 0) return
    if (paused.value || !atBottom.value) {
      pending.value += added
      return
    }
    await nextTick()
    scrollToBottom()
  },
)

/** A filter change re-renders the list; a following reader stays at the end. */
watch(
  () => displayed.value.length,
  async () => {
    if (paused.value || !atBottom.value) return
    await nextTick()
    scrollToBottom()
  },
)

function jumpToLatest(): void {
  pending.value = 0
  paused.value = false
  atBottom.value = true
  void nextTick().then(scrollToBottom)
}

function togglePause(): void {
  paused.value = !paused.value
  if (paused.value) return
  if (!atBottom.value) return
  void nextTick().then(scrollToBottom)
}

/** The geometry of the row that is about to be expanded. */
let anchor: { el: HTMLElement; top: number; height: number } | null = null

function onRowClick(event: MouseEvent): void {
  const target = event.target as HTMLElement | null
  const details = target?.closest('details.log-detail') as HTMLElement | null
  if (!details) {
    anchor = null
    return
  }
  anchor = { el: details, top: details.offsetTop, height: details.offsetHeight }
}

/**
 * Expanding a row must not move the reading position: when the row grows
 * above the viewport the scroll offset is compensated by the same amount.
 */
function onRowToggle(event: Event): void {
  const details = event.target as HTMLElement
  const el = listEl.value
  const previous = anchor
  anchor = null
  if (!el || !previous || previous.el !== details) return
  const growth = details.offsetHeight - previous.height
  if (growth <= 0) return
  if (previous.top < el.scrollTop) el.scrollTop += growth
}
</script>

<template>
  <section class="panel" data-testid="action-log">
    <div class="panel-head">
      <h3>行动日志</h3>
      <span class="muted small">
        共 <b data-testid="log-total">{{ total }}</b> 条事件，匹配
        <b data-testid="log-visible">{{ matching }}</b> 条
      </span>
      <span class="muted small" data-testid="log-range">{{ rangeText }}</span>
      <span v-if="historyMissing" class="muted small" data-testid="log-history-missing">
        仍有历史未加载
      </span>
    </div>

    <div class="log-toolbar">
      <span class="muted small">级别</span>
      <label v-for="level in LEVELS" :key="level">
        <input
          type="checkbox"
          :checked="visibleLevels[level]"
          :data-testid="`level-${level}`"
          @change="toggleLevel(level)"
        />
        <span :class="`log-level ${level.toLowerCase()}`">{{ level }}</span>
      </label>

      <input
        v-model="keyword"
        class="grow"
        type="search"
        placeholder="关键词（事件类型 / 数据）"
        data-testid="log-keyword"
      />

      <select v-model="kindFilter" data-testid="log-kind">
        <option value="all">全部类型</option>
        <option value="tool">仅工具</option>
        <option value="model">仅模型</option>
        <option value="run">仅运行</option>
      </select>

      <button type="button" :data-paused="paused" data-testid="log-pause" @click="togglePause">
        {{ paused ? '已暂停滚动（模型仍在运行）' : '暂停滚动（不影响模型）' }}
      </button>
      <button
        v-if="pending > 0"
        type="button"
        class="primary"
        data-testid="log-new"
        @click="jumpToLatest"
      >
        新增 {{ pending }} 条，回到最新
      </button>
      <button type="button" data-testid="log-reset" @click="resetFilters">清除筛选</button>
      <span class="muted small">筛选只影响显示，不删除后台记录</span>
    </div>

    <div class="panel-body tight">
      <EmptyState
        v-if="!total"
        title="暂无事件"
        hint="该运行尚未产生事件；实时事件会通过 SSE 自动追加。"
        testid="log-empty"
      />
      <EmptyState
        v-else-if="!matching"
        title="当前筛选条件下没有事件"
        hint="调整级别、关键词或类型筛选即可恢复显示，后台记录未被删除。"
        testid="log-filtered-empty"
      />
      <div
        v-else
        ref="listEl"
        class="log-list"
        data-testid="log-list"
        @scroll="onScroll"
        @click.capture="onRowClick"
      >
        <div
          v-if="hiddenByRenderCap > 0"
          class="log-cap"
          data-testid="log-render-cap"
        >
          <span class="muted small">
            为保持流畅，这里只渲染了最新的 {{ rendered.length }} 条匹配事件；
            另有 {{ hiddenByRenderCap }} 条更早的匹配事件未渲染。
          </span>
          <button type="button" data-testid="log-render-more" @click="renderMore">
            渲染更早的 {{ Math.min(RENDER_STEP, hiddenByRenderCap) }} 条
          </button>
        </div>
        <div
          v-for="event in rendered"
          :key="event.seq"
          class="log-row"
          :data-seq="event.seq"
          data-testid="log-row"
        >
          <span class="log-seq">#{{ event.seq }}</span>
          <span :class="`log-level ${levelOf(event).toLowerCase()}`">{{ levelOf(event) }}</span>
          <span class="log-type" :title="event.event_type">{{ event.event_type }}</span>
          <details class="log-detail" data-testid="log-detail" @toggle="onRowToggle">
            <summary class="log-data log-summary" data-testid="log-summary">
              {{ entryOf(event).summary }}
            </summary>
            <pre class="log-json mono">{{ entryOf(event).pretty }}</pre>
          </details>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
/* The scroll offset is compensated by hand, so the browser must not anchor. */
.log-list {
  overflow-anchor: none;
}

.log-cap {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 6px 10px;
  border-bottom: 1px solid var(--border-subtle);
  background: var(--surface-raised);
}

.log-detail {
  min-width: 0;
}

.log-summary {
  cursor: pointer;
  color: var(--muted);
}

.log-json {
  margin: 4px 0 2px;
  padding: 6px 8px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--bg);
  max-height: 40vh;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
}

/* On narrow screens the row drops the type column; the detail takes the
   whole width instead of being squeezed into the first column. */
@media (max-width: 560px) {
  .log-detail {
    grid-column: 1 / -1;
  }
}
</style>
