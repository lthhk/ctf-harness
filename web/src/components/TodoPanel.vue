<script setup lang="ts">
import EmptyState from './EmptyState.vue'
import type { Todo } from '../api/client'

defineProps<{ todos: Todo[] }>()

const STATUS_LABELS: Record<string, string> = {
  pending: '待办',
  in_progress: '进行中',
  done: '完成',
  cancelled: '已取消',
  blocked: '阻塞',
}

function label(status: string): string {
  return STATUS_LABELS[status] ?? status ?? '未知'
}
</script>

<template>
  <details class="collapse" open data-testid="todo-panel">
    <summary>Todo（{{ todos.length }}）</summary>
    <div class="collapse-body">
      <EmptyState
        v-if="!todos.length"
        title="暂无 Todo"
        hint="该运行还没有登记任何待办项。"
        testid="todo-empty"
      />
      <ul v-else class="todo-list" data-testid="todo-list">
        <li v-for="todo in todos" :key="todo.entity_id" class="todo-item">
          <div class="row">
            <span class="tag" :class="todo.status === 'done' ? 'green' : 'muted'">{{ label(todo.status) }}</span>
            <span class="grow">{{ todo.text }}</span>
            <span class="muted small mono">r{{ todo.revision }}</span>
          </div>
          <div class="muted small mono">{{ todo.updated_at }}</div>
        </li>
      </ul>
    </div>
  </details>
</template>

<style scoped>
.todo-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.todo-item {
  border-bottom: 1px solid var(--line);
  padding-bottom: 6px;
}

.todo-item:last-child {
  border-bottom: none;
}

.tag {
  border: 1px solid currentColor;
  border-radius: 999px;
  padding: 0 6px;
  font-size: 10.5px;
}

.tag.green {
  color: var(--green);
}

.tag.muted {
  color: var(--muted);
}
</style>
