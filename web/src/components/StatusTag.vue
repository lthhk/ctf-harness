<script setup lang="ts">
import { computed } from 'vue'

/**
 * A status pill. The label/tone tables keep the semantics of every status
 * explicit — in particular a format-only match is never presented as success.
 */
type Tone = 'green' | 'purple' | 'amber' | 'red' | 'muted'

const props = withDefaults(
  defineProps<{
    status: string
    kind?: 'run' | 'verification' | 'level' | 'generic' | 'config' | 'source'
    title?: string
  }>(),
  { kind: 'generic', title: '' },
)

const RUN_TONES: Record<string, { label: string; tone: Tone }> = {
  CREATED: { label: '已创建', tone: 'muted' },
  PENDING: { label: '待调度', tone: 'muted' },
  QUEUED: { label: '排队中', tone: 'muted' },
  PREPARING: { label: '准备中', tone: 'muted' },
  PREPARED: { label: '已准备', tone: 'muted' },
  RECON: { label: '侦察中', tone: 'purple' },
  SOLVING: { label: '解题中', tone: 'purple' },
  VERIFYING: { label: '验收中', tone: 'purple' },
  RUNNING: { label: '运行中', tone: 'purple' },
  CANCEL_REQUESTED: { label: '取消中', tone: 'amber' },
  SUCCEEDED: { label: '成功', tone: 'green' },
  COMPLETED: { label: '已完成', tone: 'green' },
  EXHAUSTED: { label: '已耗尽', tone: 'amber' },
  STOPPED: { label: '已停止', tone: 'muted' },
  FAILED: { label: '失败', tone: 'red' },
  CANCELLED: { label: '已取消', tone: 'muted' },
  INTERRUPTED: { label: '已中断', tone: 'amber' },
}

const VERIFICATION_TONES: Record<string, { label: string; tone: Tone }> = {
  VERIFIED: { label: '已验证', tone: 'green' },
  FORMAT_VALID: { label: '仅格式匹配', tone: 'amber' },
  UNAVAILABLE: { label: '无验证器', tone: 'muted' },
  REJECTED: { label: '已拒绝', tone: 'red' },
  ERROR: { label: '验收出错', tone: 'red' },
  NOT_CHECKED: { label: '未验证', tone: 'muted' },
}

/**
 * A configured model is not a verified model: the two are shown separately,
 * and they do not share the success colour.
 */
const CONFIG_TONES: Record<string, { label: string; tone: Tone }> = {
  CONFIGURED: { label: '已配置', tone: 'purple' },
  MISSING: { label: '未配置', tone: 'amber' },
  UNKNOWN: { label: '状态未知', tone: 'muted' },
}

const SOURCE_TONES: Record<string, { label: string; tone: Tone }> = {
  NATIVE: { label: '原生执行', tone: 'purple' },
  IMPORTED: { label: '历史导入', tone: 'muted' },
  MOCK: { label: '模拟', tone: 'muted' },
}

const LEVEL_TONES: Record<string, { label: string; tone: Tone }> = {
  L0: { label: 'L0', tone: 'green' },
  L1: { label: 'L1', tone: 'purple' },
  L2: { label: 'L2', tone: 'muted' },
  L3: { label: 'L3', tone: 'amber' },
}

const GENERIC_TONES: Record<string, { label: string; tone: Tone }> = {
  HISTORICAL: { label: '历史回放', tone: 'purple' },
  MOCK: { label: '模拟', tone: 'muted' },
}

const entry = computed(() => {
  const status = (props.status ?? '').toUpperCase()
  if (props.kind === 'run') return RUN_TONES[status] ?? { label: status || '未知', tone: 'muted' }
  if (props.kind === 'verification')
    return VERIFICATION_TONES[status] ?? { label: status || '未知', tone: 'muted' }
  if (props.kind === 'level') return LEVEL_TONES[status] ?? { label: status || '?', tone: 'muted' }
  if (props.kind === 'config')
    return CONFIG_TONES[status] ?? { label: status || '状态未知', tone: 'muted' }
  if (props.kind === 'source')
    return SOURCE_TONES[status] ?? GENERIC_TONES[status] ?? { label: status || '未知', tone: 'muted' }
  return GENERIC_TONES[status] ?? { label: status || '未知', tone: 'muted' }
})
</script>

<template>
  <span
    class="tag"
    :class="entry.tone"
    :data-status="status"
    :title="title || status"
    data-testid="status-tag"
  >
    {{ entry.label }}
  </span>
</template>

<style scoped>
.tag {
  display: inline-block;
  padding: 1px 7px;
  border-radius: 999px;
  border: 1px solid currentColor;
  font-size: 11px;
  line-height: 1.6;
  white-space: nowrap;
}

.tag.green {
  color: var(--green);
}

.tag.purple {
  color: var(--purple);
}

.tag.amber {
  color: var(--amber);
}

.tag.red {
  color: var(--red);
}

.tag.muted {
  color: var(--muted);
}
</style>
