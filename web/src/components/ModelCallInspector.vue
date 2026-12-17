<script setup lang="ts">
import { computed } from 'vue'
import EmptyState from './EmptyState.vue'
import type { ModelCall } from '../api/client'

const props = defineProps<{ modelCalls: ModelCall[] }>()

/** The three usage facts are kept apart: reported, estimated and unknown. */
type UsageBucket = 'reported' | 'estimated' | 'unknown'

function bucketOf(call: ModelCall): UsageBucket {
  const source = (call.usage_source || '').toLowerCase()
  if (source === 'reported') return 'reported'
  if (source === 'estimated') return 'estimated'
  return 'unknown'
}

function usageLabel(call: ModelCall): string {
  switch (bucketOf(call)) {
    case 'reported':
      return '上报'
    case 'estimated':
      return '估算'
    default:
      return '未知'
  }
}

/**
 * Unknown usage is rendered as 未知 — never as 0. A call whose usage source is
 * `unknown` has no trustworthy token count.
 */
function tokenText(value: number | null | undefined, bucket: UsageBucket): string {
  if (bucket === 'unknown') return '未知'
  if (value === null || value === undefined || !Number.isFinite(value)) return '未知'
  return String(value)
}

function latencyText(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '未知'
  return `${value} ms`
}

function shortId(value: string | null | undefined): string {
  const raw = value ?? ''
  if (!raw) return '—'
  return raw.length > 10 ? `${raw.slice(0, 10)}…` : raw
}

/** The HTTP outcome only; whether the action was legal is not known here. */
function httpOk(call: ModelCall): boolean {
  return !call.error_code && Boolean(call.finish_reason)
}

function httpText(call: ModelCall): string {
  if (call.error_code) return 'HTTP 失败'
  if (call.finish_reason) return `HTTP 成功 · ${call.finish_reason}`
  return 'HTTP 结果未知'
}

interface TurnGroup {
  turnId: string
  calls: ModelCall[]
}

/** One decision round: the attempts of one turn, in order. */
const turns = computed<TurnGroup[]>(() => {
  const groups: TurnGroup[] = []
  const index = new Map<string, TurnGroup>()
  for (const call of props.modelCalls ?? []) {
    const turnId = call.turn_id || 'unknown-turn'
    let group = index.get(turnId)
    if (!group) {
      group = { turnId, calls: [] }
      index.set(turnId, group)
      groups.push(group)
    }
    group.calls.push(call)
  }
  for (const group of groups) {
    group.calls = [...group.calls].sort((a, b) => (a.attempt ?? 0) - (b.attempt ?? 0))
  }
  return groups
})

interface UsageTotals {
  reported: string
  estimated: string
  unknownCalls: number
}

function sumTokens(calls: ModelCall[]): string {
  if (!calls.length) return '未知'
  let input = 0
  let output = 0
  for (const call of calls) {
    if (typeof call.input_tokens === 'number') input += call.input_tokens
    if (typeof call.output_tokens === 'number') output += call.output_tokens
  }
  return `in ${input} / out ${output}`
}

const usageTotals = computed<UsageTotals>(() => {
  const calls = props.modelCalls ?? []
  return {
    reported: sumTokens(calls.filter((call) => bucketOf(call) === 'reported')),
    estimated: sumTokens(calls.filter((call) => bucketOf(call) === 'estimated')),
    unknownCalls: calls.filter((call) => bucketOf(call) === 'unknown').length,
  }
})
</script>

<template>
  <details class="collapse" data-testid="model-call-inspector">
    <summary>模型调用（{{ modelCalls.length }}）</summary>
    <div class="collapse-body stack">
      <EmptyState
        v-if="!modelCalls.length"
        title="暂无模型调用"
        hint="该运行还没有记录任何模型请求。"
        testid="model-call-empty"
      />

      <template v-else>
        <div class="row small muted" data-testid="model-usage-summary">
          <span>上报用量 {{ usageTotals.reported }}</span>
          <span>估算用量 {{ usageTotals.estimated }}</span>
          <span>未知用量 {{ usageTotals.unknownCalls }} 次</span>
        </div>
        <div class="small muted">
          这里只反映 HTTP 层面的结果；解析出的动作是否被接受不在本面板的判定范围内。
        </div>

        <div class="stack" data-testid="model-call-chain">
          <div class="stack" data-testid="model-call-list">
            <div
              v-for="turn in turns"
              :key="turn.turnId"
              class="stack turn"
              data-testid="model-call-turn"
              :data-turn-id="turn.turnId"
            >
              <div class="row small">
                <b class="mono">turn {{ shortId(turn.turnId) }}</b>
                <span class="muted">{{ turn.calls.length }} 次尝试</span>
                <span class="mono muted">{{ turn.turnId }}</span>
              </div>

              <table class="grid">
                <thead>
                  <tr>
                    <th>尝试</th>
                    <th>用途</th>
                    <th>模型</th>
                    <th>用量</th>
                    <th>延迟</th>
                    <th>HTTP 结果</th>
                    <th>请求</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="call in turn.calls"
                    :key="`${call.request_id}-${call.attempt}`"
                    data-testid="model-call-row"
                  >
                    <td class="mono">{{ call.attempt }}</td>
                    <td>{{ call.purpose || '—' }}</td>
                    <td>{{ call.actual_model || '未知' }}</td>
                    <td data-testid="model-call-usage">
                      <div class="row">
                        <span class="muted small">{{ usageLabel(call) }}</span>
                        <span class="mono" data-testid="model-input-tokens">
                          {{ tokenText(call.input_tokens, bucketOf(call)) }}
                        </span>
                        <span class="muted small">/</span>
                        <span class="mono" data-testid="model-output-tokens">
                          {{ tokenText(call.output_tokens, bucketOf(call)) }}
                        </span>
                      </div>
                    </td>
                    <td class="muted">{{ latencyText(call.latency_ms) }}</td>
                    <td class="muted">
                      <span :style="httpOk(call) ? 'color: var(--green)' : 'color: var(--red)'">
                        {{ httpText(call) }}
                      </span>
                      <div v-if="call.error_code" class="mono small">{{ call.error_code }}</div>
                    </td>
                    <td class="mono">
                      <details>
                        <summary>{{ shortId(call.request_id) }}</summary>
                        <div class="small">request {{ call.request_id || '—' }}</div>
                        <div class="small">turn {{ call.turn_id || '—' }}</div>
                      </details>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </template>
    </div>
  </details>
</template>

<style scoped>
.turn {
  border-top: 1px solid var(--line);
  padding-top: 6px;
}
</style>
