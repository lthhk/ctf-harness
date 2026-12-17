<script setup lang="ts">
import { computed, ref } from 'vue'
import type { RunSnapshot } from '../api/client'

const props = defineProps<{
  snapshot: RunSnapshot | null
  busy?: boolean
}>()

const emit = defineEmits<{
  (event: 'send', text: string): void
  (event: 'cancel'): void
  (event: 'rerun', payload: {
    model_profile?: string | null
    budget_profile?: string | null
    thinking_override?: boolean | null
  }): void
}>()

const text = ref('')
const modelProfile = ref('')
const budgetProfile = ref('')
/** 'inherit' | 'on' | 'off' — three distinct states, not a two-valued checkbox. */
const thinking = ref<'inherit' | 'on' | 'off'>('inherit')

const TERMINAL = ['SUCCEEDED', 'COMPLETED', 'EXHAUSTED', 'STOPPED', 'FAILED', 'CANCELLED', 'INTERRUPTED']

const status = computed(() => props.snapshot?.status ?? '')
const isTerminal = computed(() => TERMINAL.includes(status.value))
const cancelRequested = computed(() => status.value === 'CANCEL_REQUESTED')
/** A terminal run cannot be cancelled, and a cancelling run must not be cancelled twice. */
const canCancel = computed(
  () => Boolean(props.snapshot) && !isTerminal.value && !cancelRequested.value,
)

/**
 * The draft is cleared by the parent when the submission was accepted, so a
 * failed send keeps what the user typed.
 */
function submit(): void {
  const value = text.value.trim()
  if (!value) return
  emit('send', value)
}

function clearDraft(): void {
  text.value = ''
}

function rerun(): void {
  emit('rerun', {
    model_profile: modelProfile.value.trim() || null,
    budget_profile: budgetProfile.value.trim() || null,
    thinking_override:
      thinking.value === 'inherit' ? null : thinking.value === 'on' ? true : false,
  })
}

defineExpose({ clearDraft })
</script>

<template>
  <section class="panel composer" data-testid="run-composer">
    <div class="panel-body stack">
      <div>
        <label class="muted small" for="supplement">任务补充（作为独立用户消息提交，不覆盖模型状态）</label>
        <textarea
          id="supplement"
          v-model="text"
          rows="3"
          placeholder="补充上下文、约束或提示……"
          data-testid="supplement-input"
        ></textarea>
        <div class="row" style="margin-top: 6px">
          <button
            type="button"
            class="primary"
            :disabled="busy || !text.trim()"
            data-testid="supplement-send"
            @click="submit"
          >
            发送补充
          </button>
          <button
            type="button"
            :disabled="!text"
            data-testid="supplement-clear"
            @click="clearDraft"
          >
            清空
          </button>
          <span class="muted small">
            交互模式：{{ snapshot?.interaction ?? '—' }}
          </span>
        </div>
        <p class="muted small hint">
          发送失败时草稿会保留，服务端接收成功后才清空。
        </p>
      </div>

      <div class="row">
        <span class="muted small">运行配置</span>
        <input v-model="modelProfile" placeholder="model_profile" data-testid="model-profile" />
        <input v-model="budgetProfile" placeholder="budget_profile" data-testid="budget-profile" />
        <label class="muted small row" style="gap: 4px">
          <span>thinking</span>
          <select v-model="thinking" data-testid="thinking-override">
            <option value="inherit">继承默认</option>
            <option value="on">开启</option>
            <option value="off">关闭</option>
          </select>
        </label>
        <button
          type="button"
          :disabled="busy || !canCancel"
          data-testid="cancel-run"
          @click="emit('cancel')"
        >
          {{ cancelRequested ? '取消中…' : '取消运行' }}
        </button>
        <button type="button" :disabled="busy || !snapshot" data-testid="rerun-run" @click="rerun">
          重新运行
        </button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.hint {
  margin: 4px 0 0;
}
</style>
