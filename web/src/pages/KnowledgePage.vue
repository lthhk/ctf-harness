<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from '../api/client'
import type { KnowledgeDocument, KnowledgeHit } from '../api/client'
import EmptyState from '../components/EmptyState.vue'

type Mode = 'browse' | 'search'

const documents = ref<KnowledgeDocument[]>([])
const hits = ref<KnowledgeHit[]>([])
const query = ref('')
const topK = ref(5)
const loading = ref(false)
const error = ref('')
/** The mode is explicit: browsing a catalogue and searching are not the same. */
const mode = ref<Mode>('browse')
const searched = ref(false)

async function loadDocuments(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    documents.value = (await api.getKnowledgeDocuments()) ?? []
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
    documents.value = []
  } finally {
    loading.value = false
  }
}

async function search(): Promise<void> {
  const term = query.value.trim()
  if (!term) {
    // An empty query is not a search: it would return an empty result set and
    // look like "nothing matched".
    mode.value = 'browse'
    hits.value = []
    searched.value = false
    await loadDocuments()
    return
  }
  loading.value = true
  error.value = ''
  try {
    hits.value = (await api.getKnowledge(term, topK.value)) ?? []
    mode.value = 'search'
    searched.value = true
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
    hits.value = []
    mode.value = 'search'
    searched.value = true
  } finally {
    loading.value = false
  }
}

onMounted(loadDocuments)

function size(bytes: number): string {
  if (!Number.isFinite(bytes)) return '未知'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}
</script>

<template>
  <div class="page" data-testid="knowledge-page">
    <div class="page-head">
      <h2>知识库</h2>
      <span class="sub">文档浏览与检索结果</span>
    </div>

    <div class="log-toolbar">
      <input
        v-model="query"
        class="grow"
        type="search"
        placeholder="检索关键词"
        data-testid="knowledge-query"
        @keyup.enter="search"
      />
      <input v-model.number="topK" type="number" min="1" max="20" style="width: 80px" data-testid="knowledge-topk" />
      <button type="button" data-testid="knowledge-search" @click="search">检索</button>
      <button type="button" data-testid="knowledge-browse" @click="((query = ''), (searched = false), loadDocuments())">
        浏览文档
      </button>
    </div>

    <p v-if="error" class="error" data-testid="knowledge-error">{{ error }}</p>

    <section v-if="mode === 'browse'" class="panel">
      <div class="panel-head">
        <h3>文档浏览</h3>
        <span class="muted small">{{ documents.length }} 篇文档</span>
      </div>
      <div class="panel-body tight">
        <EmptyState
          v-if="loading"
          title="正在读取文档…"
          hint=""
          testid="knowledge-loading"
        />
        <EmptyState
          v-else-if="!documents.length"
          title="知识库为空"
          hint="还没有任何知识文档。目录里没有文档时，这里不会显示伪相关性分数。"
          testid="knowledge-documents-empty"
        />
        <table v-else class="grid" data-testid="knowledge-documents">
          <thead>
            <tr>
              <th>标题</th>
              <th>路径</th>
              <th>大小</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="doc in documents" :key="doc.source">
              <td>{{ doc.title || doc.source }}</td>
              <td class="mono muted">{{ doc.source }}</td>
              <td class="num muted">{{ size(doc.size_bytes) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section v-else class="panel">
      <div class="panel-head">
        <h3>检索结果</h3>
        <span class="muted small">{{ hits.length }} 条命中</span>
      </div>
      <div class="panel-body tight">
        <EmptyState
          v-if="loading"
          title="检索中…"
          hint=""
          testid="knowledge-searching"
        />
        <EmptyState
          v-else-if="!hits.length"
          title="没有命中"
          hint="知识库中没有匹配的文档，换个关键词再试。"
          testid="knowledge-empty"
        />
        <table v-else class="grid" data-testid="knowledge-list">
          <thead>
            <tr>
              <th>章节</th>
              <th>片段</th>
              <th>来源</th>
              <th>原始分数</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(hit, index) in hits" :key="`${hit.source}-${index}`">
              <td>{{ hit.title || '—' }}</td>
              <td class="snippet">{{ hit.text || '—' }}</td>
              <td class="mono muted">{{ hit.source }}</td>
              <td class="num muted">{{ Number.isFinite(hit.score) ? hit.score.toFixed(4) : '未知' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>

<style scoped>
.error {
  margin: 0 0 8px;
  color: var(--red);
}

.snippet {
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
