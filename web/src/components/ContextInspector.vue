<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import EmptyState from './EmptyState.vue'
import type { ContextProjection, ModelCall } from '../api/client'

const props = defineProps<{
  modelCalls: ModelCall[]
  /** Injected loader so the panel can also be used with a test double. */
  load: (requestId: string) => Promise<ContextProjection | null>
}>()

/**
 * The five states are distinct: a request that was never made, a request in
 * flight, a projection that exists, a request with no recorded projection,
 * and a request that failed. They are never collapsed into one another.
 */
type InspectState = 'idle' | 'loading' | 'ready' | 'missing' | 'error'

const requestId = ref('')
const projection = ref<ContextProjection | null>(null)
const state = ref<InspectState>('idle')
const errorText = ref('')

const knownRequestIds = computed(() =>
  props.modelCalls.map((call) => call.request_id).filter((id): id is string => Boolean(id)),
)

watch(
  knownRequestIds,
  (ids) => {
    if (!requestId.value && ids.length) requestId.value = ids[0]
  },
  { immediate: true },
)

async function inspect(): Promise<void> {
  if (!requestId.value) return
  state.value = 'loading'
  errorText.value = ''
  try {
    const result = await props.load(requestId.value)
    if (result) {
      projection.value = result
      state.value = 'ready'
    } else {
      // The backend answered that it has no record of this request.
      projection.value = null
      state.value = 'missing'
    }
  } catch (error) {
    // A failed request is not a missing record.
    errorText.value = error instanceof Error ? error.message : String(error)
    state.value = 'error'
  }
}
</script>

<template>
  <details class="collapse" data-testid="context-inspector">
    <summary>上下文投影</summary>
    <div class="collapse-body stack">
      <div class="row">
        <select v-model="requestId" data-testid="context-request-select">
          <option value="">选择请求 ID</option>
          <option v-for="id in knownRequestIds" :key="id" :value="id">{{ id }}</option>
        </select>
        <input v-model="requestId" class="grow" placeholder="request_id" data-testid="context-request-input" />
        <button type="button" :disabled="!requestId || state === 'loading'" data-testid="context-inspect" @click="inspect">
          查看
        </button>
      </div>

      <EmptyState
        v-if="state === 'idle'"
        title="尚未查看上下文投影"
        hint="选择一次模型请求，查看输入预算、估算 Token 与压缩分组等元数据。"
        testid="context-empty"
      />
      <div v-else-if="state === 'loading'" class="muted small" data-testid="context-loading">
        加载中…
      </div>
      <div v-else-if="state === 'missing'" class="muted small" data-testid="context-missing">
        未找到该请求的上下文投影记录（后端返回 404）。
      </div>
      <div v-else-if="state === 'error'" class="error small" data-testid="context-error">
        读取失败：{{ errorText }}
      </div>
      <table v-else class="grid" data-testid="context-detail">
        <tbody>
          <tr>
            <th>请求</th>
            <td class="mono">{{ projection?.request_id }}</td>
          </tr>
          <tr>
            <th>输入预算</th>
            <td>{{ projection?.input_budget ?? '未知' }}</td>
          </tr>
          <tr>
            <th>估算 Token</th>
            <td>{{ projection?.estimated_tokens ?? '未知' }}</td>
          </tr>
          <tr>
            <th>用量来源</th>
            <td>{{ projection?.usage_source ?? 'unknown' }}</td>
          </tr>
          <tr>
            <th>消息数</th>
            <td>{{ projection?.messages ?? '未知' }}</td>
          </tr>
          <tr>
            <th>压缩分组</th>
            <td>{{ projection?.compacted_groups ?? '未知' }}</td>
          </tr>
          <tr>
            <th>溢出</th>
            <td>{{ projection?.overflow === null || projection?.overflow === undefined ? '未知' : projection?.overflow ? '是' : '否' }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </details>
</template>

<style scoped>
.error {
  margin: 0;
  color: var(--red);
}
</style>
