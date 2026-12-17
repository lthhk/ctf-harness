<script setup lang="ts">
import EmptyState from './EmptyState.vue'
import type { Note } from '../api/client'

defineProps<{ notes: Note[] }>()
</script>

<template>
  <details class="collapse" data-testid="notes-panel">
    <summary>Notes（{{ notes.length }}）</summary>
    <div class="collapse-body">
      <EmptyState
        v-if="!notes.length"
        title="暂无笔记"
        hint="该运行还没有记录任何笔记。"
        testid="notes-empty"
      />
      <div v-else class="stack" data-testid="notes-list">
        <div v-for="note in notes" :key="note.entity_id" class="note">
          <div class="muted small mono">
            r{{ note.revision }} · {{ note.updated_at }}
            <span v-if="note.refs.length"> · refs: {{ note.refs.join(', ') }}</span>
          </div>
          <div>{{ note.text }}</div>
        </div>
      </div>
    </div>
  </details>
</template>

<style scoped>
.note {
  border-bottom: 1px solid var(--line);
  padding-bottom: 6px;
}

.note:last-child {
  border-bottom: none;
}
</style>
