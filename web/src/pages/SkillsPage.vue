<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api } from '../api/client'
import type { Skill, SkillDetail } from '../api/client'
import EmptyState from '../components/EmptyState.vue'

const skills = ref<Skill[]>([])
const loading = ref(false)
const error = ref('')
const keyword = ref('')

const detail = ref<SkillDetail | null>(null)
const detailLoading = ref(false)
const detailError = ref('')

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    skills.value = (await api.getSkills()) ?? []
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
    skills.value = []
  } finally {
    loading.value = false
  }
}

onMounted(load)

const filtered = computed(() => {
  const term = keyword.value.trim().toLowerCase()
  if (!term) return skills.value
  return skills.value.filter((skill) =>
    `${skill.name} ${skill.description}`.toLowerCase().includes(term),
  )
})

async function openDetail(name: string): Promise<void> {
  detailLoading.value = true
  detailError.value = ''
  detail.value = null
  try {
    detail.value = await api.getSkill(name)
  } catch (err) {
    detailError.value = err instanceof Error ? err.message : String(err)
  } finally {
    detailLoading.value = false
  }
}
</script>

<template>
  <div class="page" data-testid="skills-page">
    <div class="page-head">
      <h2>Skill</h2>
      <span class="sub">已注册的过程性知识资产</span>
    </div>

    <div class="log-toolbar">
      <input
        v-model="keyword"
        class="grow"
        type="search"
        placeholder="搜索名称或用途描述（只影响显示）"
        data-testid="skills-keyword"
      />
      <span class="muted small">{{ filtered.length }} / {{ skills.length }} 个</span>
    </div>

    <p v-if="error" class="error" data-testid="skills-error">{{ error }}</p>

    <section class="panel">
      <div class="panel-body tight">
        <EmptyState
          v-if="loading"
          title="正在读取 Skill…"
          hint=""
          testid="skills-loading"
        />
        <EmptyState
          v-else-if="!skills.length"
          title="暂无 Skill"
          hint="技能注册表中没有可用的 Skill。"
          testid="skills-empty"
        />
        <EmptyState
          v-else-if="!filtered.length"
          title="没有匹配的 Skill"
          hint="换个关键词再试；搜索只影响显示，注册表未被修改。"
          testid="skills-filtered-empty"
        />
        <table v-else class="grid" data-testid="skills-list">
          <thead>
            <tr>
              <th>名称</th>
              <th>用途</th>
              <th>注册版本</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="skill in filtered" :key="skill.name">
              <td class="mono">{{ skill.name }}</td>
              <td class="description">{{ skill.description || '—' }}</td>
              <td class="mono muted">{{ skill.version || '—' }}</td>
              <td>
                <button type="button" :data-skill="skill.name" data-testid="skills-open" @click="openDetail(skill.name)">
                  查看
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section v-if="detail || detailLoading || detailError" class="panel">
      <div class="panel-head">
        <h3>Skill 详情</h3>
        <span v-if="detail" class="muted small mono">{{ detail.path }}</span>
      </div>
      <div class="panel-body">
        <div v-if="detailLoading" class="muted" data-testid="skills-detail-loading">读取中…</div>
        <p v-else-if="detailError" class="error" data-testid="skills-detail-error">{{ detailError }}</p>
        <template v-else-if="detail">
          <table class="grid">
            <tbody>
              <tr>
                <th>名称</th>
                <td class="mono">{{ detail.name }}</td>
              </tr>
              <tr>
                <th>注册版本</th>
                <td class="mono" data-testid="skills-detail-version">{{ detail.version || '—' }}</td>
              </tr>
              <tr>
                <th>状态</th>
                <td>{{ detail.status || '—' }}</td>
              </tr>
              <tr>
                <th>用途</th>
                <td>{{ detail.description || '—' }}</td>
              </tr>
            </tbody>
          </table>
          <p class="muted small note">
            这里是注册表中的当前版本；历史 Run 实际使用的版本记录在该 Run 的冻结 manifest 中，两者可能不同。
          </p>
          <pre v-if="detail.body" class="body" data-testid="skills-detail-body">{{ detail.body }}</pre>
          <p v-else class="muted small">这个 Skill 没有正文文件。</p>
        </template>
      </div>
    </section>
  </div>
</template>

<style scoped>
.error {
  margin: 0 0 8px;
  color: var(--red);
}

.description {
  white-space: normal;
}

.note {
  margin: 8px 0;
}

.body {
  margin: 0;
  padding: 8px 10px;
  background: var(--surface-raised);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-control);
  font-family: var(--mono);
  font-size: var(--fs-mono);
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 40vh;
  overflow: auto;
}
</style>
