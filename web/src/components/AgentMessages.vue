<script setup lang="ts">
import { computed } from 'vue'
import EmptyState from './EmptyState.vue'
import type { Message, RunEvent } from '../api/client'

const props = defineProps<{
  messages: Message[]
  events: RunEvent[]
}>()

interface Row {
  key: string
  role: string
  seq: number
  text: string
  interaction: string
  createdAt: string
  /** True when the backend only stored a preview of the message. */
  preview: boolean
}

/**
 * Messages known to the backend plus the message events that arrived live.
 * The live events are only appended when their sequence number is not
 * already represented by a persisted message, so nothing is shown twice.
 */
const rows = computed<Row[]>(() => {
  const known = new Set(props.messages.map((message) => message.seq))
  const result: Row[] = props.messages.map((message) => ({
    key: message.message_id,
    role: message.role,
    seq: message.seq,
    text: message.preview ?? '',
    interaction: message.interaction ?? '',
    createdAt: message.created_at ?? '',
    // The API stores the preview of a message, never the full body.
    preview: true,
  }))

  for (const event of props.events) {
    if (event.event_type !== 'user.message' && event.event_type !== 'assistant.message') continue
    if (known.has(event.seq)) continue
    const data = (event.data ?? {}) as Record<string, unknown>
    const hasPreview = typeof data.preview === 'string' && data.preview !== ''
    const raw = hasPreview ? data.preview : (data.text ?? data.content ?? '')
    result.push({
      key: `live-${event.seq}`,
      role: event.event_type === 'user.message' ? 'user' : 'assistant',
      seq: event.seq,
      text: String(raw ?? ''),
      interaction: String(data.interaction ?? ''),
      createdAt: event.timestamp ?? '',
      preview: hasPreview,
    })
  }

  return result.sort((a, b) => a.seq - b.seq)
})

const roleLabel = (role: string): string => {
  switch (role) {
    case 'user':
      return '用户'
    case 'assistant':
      return '助手'
    case 'tool':
      return '工具'
    case 'system':
      return '系统'
    default:
      return role || '未知'
  }
}

/** The relative age of a message; the exact time stays visible next to it. */
function relativeTime(value: string): string {
  if (!value) return ''
  const stamp = Date.parse(value)
  if (Number.isNaN(stamp)) return ''
  const seconds = Math.round((Date.now() - stamp) / 1000)
  if (seconds < 0) return '刚刚'
  if (seconds < 60) return '刚刚'
  if (seconds < 3600) return `${Math.round(seconds / 60)} 分钟前`
  if (seconds < 86400) return `${Math.round(seconds / 3600)} 小时前`
  return `${Math.round(seconds / 86400)} 天前`
}
</script>

<template>
  <section class="panel" data-testid="agent-messages">
    <div class="panel-head">
      <h3>Agent 消息</h3>
      <span class="muted small">{{ rows.length }} 条</span>
    </div>
    <div class="panel-body">
      <EmptyState
        v-if="!rows.length"
        title="暂无消息"
        hint="该运行尚未产生任何模型可见消息或用户补充。"
        testid="messages-empty"
      />
      <div v-else class="msg-list" data-testid="message-list">
        <article
          v-for="row in rows"
          :key="row.key"
          class="msg"
          :class="row.role"
          :data-role="row.role"
          data-testid="message-item"
        >
          <div class="meta">
            <b>{{ roleLabel(row.role) }}</b>
            <span class="mono">#{{ row.seq }}</span>
            <span v-if="row.interaction">{{ row.interaction }}</span>
            <span v-if="row.preview" class="preview-flag" data-testid="message-preview">
              预览
            </span>
            <span v-if="row.createdAt" class="mono">{{ row.createdAt }}</span>
            <span v-if="relativeTime(row.createdAt)" class="muted">
              {{ relativeTime(row.createdAt) }}
            </span>
          </div>
          <div class="body">{{ row.text || '（无内容预览）' }}</div>
        </article>
      </div>
    </div>
  </section>
</template>

<style scoped>
/* Paragraphs and code fences are kept as they were written. */
.body {
  white-space: pre-wrap;
  word-break: break-word;
}

.preview-flag {
  border: 1px solid var(--line);
  border-radius: 999px;
  padding: 0 6px;
  font-size: 10px;
  color: var(--muted);
}
</style>
