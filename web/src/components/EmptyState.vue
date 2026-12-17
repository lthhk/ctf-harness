<script setup lang="ts">
/** Shown whenever a real list is empty — never a fabricated placeholder. */
defineProps<{
  title: string
  hint?: string
  testid?: string
}>()
</script>

<template>
  <div class="empty" :data-testid="testid || 'empty-state'">
    <div class="empty-title">{{ title }}</div>
    <div v-if="hint" class="empty-hint">{{ hint }}</div>
    <slot />
  </div>
</template>
