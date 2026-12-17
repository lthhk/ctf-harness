<script setup lang="ts">
import { computed } from 'vue'
import StatusTag from './StatusTag.vue'
import { candidateVerdictChips } from './ValidationPanel.vue'
import type { RunSnapshot } from '../api/client'

const props = defineProps<{
  snapshot: RunSnapshot | null
  connected: boolean
  connecting?: boolean
  syncing?: boolean
  /** The skill versions this run actually used (from its frozen manifest). */
  skillVersions?: Record<string, string> | null
}>()

const usage = computed(() => props.snapshot?.usage ?? null)

// Every candidate keeps its own source and its own three verdicts.
const candidateRows = computed(() => props.snapshot?.candidates ?? [])

// No usage record at all means the numbers are unknown, not zero: a run that
// never reported usage (a historical import, a backend without usage) must not
// look like it consumed nothing.
const usageKnown = computed(() => Boolean(usage.value) && usage.value!.requests > 0)

function tokenValue(value: number | undefined | null): string {
  if (!usageKnown.value) return '未知'
  return value === null || value === undefined ? '未知' : String(value)
}

/** Where the run came from: a live execution, an import or a mock. */
const sourceKey = computed(() => {
  if (!props.snapshot) return 'UNKNOWN'
  const source = props.snapshot.source ?? props.snapshot.ingest_method
  if (source === 'legacy' || source === 'imported') return 'IMPORTED'
  if (props.snapshot.execution_origin === 'test') return 'MOCK'
  return 'NATIVE'
})

const TERMINAL = [
  'SUCCEEDED',
  'COMPLETED',
  'EXHAUSTED',
  'STOPPED',
  'FAILED',
  'CANCELLED',
  'INTERRUPTED',
]

const finished = computed(
  () => Boolean(props.snapshot) && !props.snapshot?.active && TERMINAL.includes(props.snapshot?.status ?? ''),
)

const connectionLabel = computed(() => {
  if (props.connected) return '在线'
  if (props.connecting) return '连接中'
  if (finished.value) return '已结束'
  return '离线'
})

function formatTime(value: string | null | undefined): string {
  if (!value) return '—'
  return value
}

/** Relative time for the summary; the exact time stays in the details. */
function relativeTime(value: string | null | undefined): string {
  if (!value) return '—'
  const stamp = Date.parse(value)
  if (Number.isNaN(stamp)) return value
  const seconds = Math.round((Date.now() - stamp) / 1000)
  if (seconds < 60) return '刚刚'
  if (seconds < 3600) return `${Math.round(seconds / 60)} 分钟前`
  if (seconds < 86400) return `${Math.round(seconds / 3600)} 小时前`
  return `${Math.round(seconds / 86400)} 天前`
}

const runtimeLabel = computed(() => {
  const snapshot = props.snapshot
  if (!snapshot?.created_at) return '—'
  const start = Date.parse(snapshot.created_at)
  const end = snapshot.ended_at ? Date.parse(snapshot.ended_at) : Date.now()
  if (Number.isNaN(start)) return '—'
  const seconds = Math.max(0, Math.round((end - start) / 1000))
  if (seconds < 60) return `${seconds} 秒`
  if (seconds < 3600) return `${Math.round(seconds / 60)} 分 ${seconds % 60} 秒`
  return `${Math.round(seconds / 3600)} 小时 ${Math.round((seconds % 3600) / 60)} 分`
})
</script>

<template>
  <section class="panel" data-testid="run-header">
    <div class="panel-body run-header">
      <div class="run-header-primary">
        <div class="kv" style="min-width: 200px">
          <span class="k">挑战</span>
          <span class="title" :title="snapshot?.task_id ?? ''">
            {{ snapshot?.task_title || snapshot?.challenge_id || '未关联挑战' }}
          </span>
          <span class="muted small mono run-id" data-testid="run-id" :title="snapshot?.run_id ?? ''">
            {{ snapshot?.run_id ?? '—' }}
          </span>
        </div>

        <div class="kv">
          <span class="k">终态</span>
          <span class="v">
            <StatusTag :status="snapshot?.status ?? 'UNKNOWN'" kind="run" />
          </span>
        </div>

        <div class="kv">
          <span class="k">验收</span>
          <span class="v" data-testid="run-verification">
            <StatusTag :status="snapshot?.verification_status ?? 'NOT_CHECKED'" kind="verification" />
          </span>
        </div>

        <div class="kv">
          <span class="k">来源</span>
          <span class="v">
            <StatusTag :status="sourceKey" kind="source" />
          </span>
        </div>

        <div class="kv">
          <span class="k">格式结果</span>
          <span class="v" data-testid="flag-status">{{ snapshot?.flag_status ?? 'candidate' }}</span>
        </div>

        <div class="kv" v-if="candidateRows.length">
          <span class="k">候选</span>
          <span class="v" data-testid="candidate-verdicts">
            <span v-for="row in candidateRows" :key="row.candidate_id" class="row candidate-line">
              <span class="muted small">{{ row.origin }}</span>
              <span
                v-for="chip in candidateVerdictChips(row)"
                :key="chip.dimension"
                class="row verdict-chip"
              >
                <span class="muted small">{{ chip.label }}</span>
                <StatusTag :status="chip.status" :kind="chip.kind" :title="chip.title" />
                <span class="muted small mono">{{ chip.raw }}</span>
              </span>
            </span>
          </span>
        </div>

        <span class="grow"></span>

        <span v-if="syncing" class="muted small" data-testid="run-syncing">正在同步…</span>
        <span class="muted small" data-testid="run-runtime">用时 {{ runtimeLabel }}</span>
      </div>

      <div class="run-header-secondary">
        <div class="kv">
          <span class="k">模型</span>
          <span class="v">{{ snapshot?.model_id || '未知' }}</span>
        </div>

        <div class="kv">
          <span class="k">Token</span>
          <span class="v" data-testid="run-usage">
            入 {{ tokenValue(usage?.input_tokens) }} / 出 {{ tokenValue(usage?.output_tokens) }}
          </span>
        </div>

        <div class="kv">
          <span class="k">未知用量</span>
          <span class="v">{{ usageKnown ? usage?.unknown : '未知' }}</span>
        </div>

        <div class="kv">
          <span class="k">交互</span>
          <span class="v">{{ snapshot?.interaction ?? '—' }}</span>
        </div>

        <div class="kv">
          <span class="k">连接</span>
          <span class="v" :class="connected ? '' : 'offline'" data-testid="connection-state">
            {{ connectionLabel }}
          </span>
        </div>

        <div class="kv">
          <span class="k">开始</span>
          <span class="v">{{ relativeTime(snapshot?.created_at) }}</span>
        </div>

        <details class="run-details">
          <summary>运行详情</summary>
          <div class="kv">
            <span class="k">完整 Run ID</span>
            <span class="v mono" data-testid="run-full-id">{{ snapshot?.run_id ?? '—' }}</span>
          </div>
          <div class="kv">
            <span class="k">任务</span>
            <span class="v mono" :title="snapshot?.task_id ?? ''">
              {{ snapshot?.task_title || snapshot?.task_id || '—' }}
            </span>
          </div>
          <div class="kv">
            <span class="k">创建时间</span>
            <span class="v mono">{{ formatTime(snapshot?.created_at) }}</span>
          </div>
          <div class="kv">
            <span class="k">结束时间</span>
            <span class="v mono">{{ formatTime(snapshot?.ended_at) }}</span>
          </div>
          <div class="kv">
            <span class="k">revision</span>
            <span class="v mono">{{ snapshot?.revision ?? '—' }}</span>
          </div>
          <div class="kv">
            <span class="k">请求数</span>
            <span class="v">{{ usageKnown ? usage?.requests : '未知' }}</span>
          </div>
          <div class="kv">
            <span class="k">本次使用的 Skill 版本</span>
            <span class="v mono" data-testid="run-skill-versions">
              <template v-if="skillVersions && Object.keys(skillVersions).length">
                {{ Object.entries(skillVersions).map(([name, version]) => `${name} ${version}`).join(' · ') }}
              </template>
              <span v-else class="muted">该运行没有记录 Skill 版本</span>
            </span>
          </div>
        </details>
      </div>
    </div>
  </section>
</template>

<style scoped>
.offline {
  color: var(--amber);
}

.candidate-line {
  gap: 4px 10px;
  margin-bottom: 2px;
}

.verdict-chip {
  gap: 4px;
}

.run-header-primary {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px 16px;
}

.run-header-secondary {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px 16px;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--border);
}

.run-details {
  margin-top: 4px;
}

.run-details summary {
  cursor: pointer;
  color: var(--muted);
  font-size: 12px;
}
</style>
