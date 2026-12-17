<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import EmptyState from './EmptyState.vue'
import { api } from '../api/client'
import type { Artifact, ArtifactContent, RunCandidate } from '../api/client'

const props = withDefaults(
  defineProps<{
    artifacts: Artifact[]
    /** The run the artifacts belong to; the content is read per run. */
    runId?: string | null
    /** The run's candidates; they may reference an artifact. */
    candidates?: RunCandidate[]
    /** Injected reader so the panel can be used with a test double. */
    loadContent?: (runId: string, artifactId: string) => Promise<ArtifactContent>
  }>(),
  {
    candidates: () => [],
    runId: null,
    loadContent: (runId: string, artifactId: string) => api.getArtifactContent(runId, artifactId),
  },
)

type ArtifactWithBody = Artifact & {
  content?: string | null
  tool_call_id?: string | null
}

const selectedId = ref<string | null>(null)
/** The body read for the selected artifact, with its own loading and error state. */
const body = ref<string | null>(null)
const bodyError = ref<string>('')
const bodyLoading = ref(false)
const bodyMeta = ref<{ size: number; truncated: boolean; binary: boolean } | null>(null)

/** How much of a body is shown before it is clipped. */
const PREVIEW_LIMIT = 20000

function size(bytes: number): string {
  if (!Number.isFinite(bytes)) return '未知'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

function toolCallOf(artifact: Artifact): string {
  return (artifact as ArtifactWithBody).tool_call_id ?? ''
}

/** The candidates that point at this artifact. */
function candidatesOf(artifact: Artifact): RunCandidate[] {
  const keys = [artifact.uri, artifact.artifact_id, artifact.relative_key].filter(Boolean)
  return props.candidates.filter((candidate) =>
    keys.includes(candidate.first_seen_artifact_ref ?? ''),
  )
}

interface Preview {
  /** The rendered text. */
  text: string
  /** True when the content was clipped for display. */
  clipped: boolean
  /** The real number of characters of the content. */
  total: number
  /** True when the content is shown as pretty printed JSON. */
  json: boolean
}

/**
 * A type appropriate preview: pretty printed JSON when the content parses as
 * JSON, plain text otherwise. A clipped preview states the real total.
 */
function previewOf(raw: string): Preview | null {
  let text = raw
  let json = false
  const trimmed = raw.trim()
  if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
    try {
      text = JSON.stringify(JSON.parse(trimmed), null, 2)
      json = true
    } catch {
      text = raw
    }
  }
  const clipped = text.length > PREVIEW_LIMIT
  return {
    text: clipped ? text.slice(0, PREVIEW_LIMIT) : text,
    clipped,
    total: raw.length,
    json,
  }
}

const selected = computed<Artifact | null>(() => {
  const list = props.artifacts ?? []
  if (!selectedId.value) return null
  return list.find((artifact) => artifact.artifact_id === selectedId.value) ?? null
})

const selectedPreview = computed<Preview | null>(() =>
  body.value === null ? null : previewOf(body.value),
)

const selectedCandidates = computed<RunCandidate[]>(() => {
  const artifact = selected.value
  return artifact ? candidatesOf(artifact) : []
})

async function readBody(artifact: Artifact): Promise<void> {
  body.value = null
  bodyError.value = ''
  bodyMeta.value = null
  if (!props.runId) {
    bodyError.value = '缺少运行标识，无法读取产物内容。'
    return
  }
  bodyLoading.value = true
  try {
    const result = await props.loadContent(props.runId, artifact.artifact_id)
    body.value = result.content
    bodyMeta.value = {
      size: result.size_bytes,
      truncated: result.truncated,
      binary: result.binary,
    }
  } catch (error) {
    bodyError.value = error instanceof Error ? error.message : String(error)
  } finally {
    bodyLoading.value = false
  }
}

function select(artifact: Artifact): void {
  if (selectedId.value === artifact.artifact_id) {
    selectedId.value = null
    body.value = null
    bodyError.value = ''
    return
  }
  selectedId.value = artifact.artifact_id
  void readBody(artifact)
}

watch(
  () => props.runId,
  () => {
    if (!selected.value) return
    void readBody(selected.value)
  },
)

async function copyContent(): Promise<void> {
  if (body.value === null) return
  try {
    await navigator.clipboard.writeText(body.value)
  } catch {
    /* the clipboard is not available; the download button still works */
  }
}

function downloadContent(): void {
  const artifact = selected.value
  if (!artifact || body.value === null) return
  const blob = new Blob([body.value], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = artifact.relative_key || artifact.artifact_id || 'artifact.txt'
  link.click()
  URL.revokeObjectURL(url)
}

function timeText(value: string | null | undefined): string {
  if (!value) return '—'
  const stamp = Date.parse(value)
  if (Number.isNaN(stamp)) return value
  return new Date(stamp).toLocaleString()
}
</script>

<template>
  <details class="collapse" data-testid="artifact-panel">
    <summary>Artifacts（{{ artifacts.length }}）</summary>
    <div class="collapse-body stack">
      <EmptyState
        v-if="!artifacts.length"
        title="暂无产物"
        hint="该运行还没有生成任何文件或报告产物。"
        testid="artifact-empty"
      />

      <div v-else class="stack" data-testid="artifact-list">
        <button
          v-for="artifact in artifacts"
          :key="artifact.artifact_id"
          type="button"
          class="artifact-item"
          :class="{ active: selectedId === artifact.artifact_id }"
          :data-artifact-id="artifact.artifact_id"
          data-testid="artifact-item"
          @click="select(artifact)"
        >
          <span class="mono">{{ artifact.kind || '未知类型' }}</span>
          <span class="mono muted">{{ size(artifact.size_bytes) }}</span>
          <span class="mono muted">{{ (artifact.digest || '').slice(0, 12) || '无摘要' }}</span>
          <span class="mono artifact-key" :title="artifact.relative_key || artifact.uri">
            {{ artifact.relative_key || artifact.uri || '—' }}
          </span>
        </button>
      </div>

      <div v-if="selected" class="stack artifact-viewer" data-testid="artifact-viewer">
        <div class="row">
          <span class="mono">{{ selected.kind || '未知类型' }}</span>
          <span class="mono muted">{{ size(selected.size_bytes) }}</span>
          <span class="mono muted">{{ selected.artifact_id }}</span>
        </div>
        <div class="small">
          <div><span class="muted">相对路径：</span><span class="mono">{{ selected.relative_key || '—' }}</span></div>
          <div><span class="muted">URI：</span><span class="mono">{{ selected.uri || '—' }}</span></div>
          <div><span class="muted">摘要：</span><span class="mono">{{ selected.digest || '—' }}</span></div>
          <div><span class="muted">创建时间：</span><span class="mono">{{ timeText(selected.created_at) }}</span></div>
          <div>
            <span class="muted">来源调用：</span>
            <span class="mono">{{ toolCallOf(selected) || '未记录' }}</span>
          </div>
        </div>

        <div v-if="selectedCandidates.length" class="row small">
          <span class="muted">引用该产物的候选：</span>
          <span v-for="candidate in selectedCandidates" :key="candidate.candidate_id" class="mono">
            {{ candidate.candidate_id }}
          </span>
        </div>

        <template v-if="bodyLoading">
          <div class="small muted" data-testid="artifact-loading">读取内容中…</div>
        </template>
        <div v-else-if="bodyError" class="small error" data-testid="artifact-content-error">
          读取失败：{{ bodyError }}
        </div>
        <template v-else-if="selectedPreview">
          <div class="row">
            <span class="small muted">
              {{ selectedPreview.json ? 'JSON 预览' : '文本预览' }}
            </span>
            <span class="grow"></span>
            <button type="button" data-testid="artifact-copy" @click="copyContent">复制内容</button>
            <button type="button" data-testid="artifact-download" @click="downloadContent">
              下载内容
            </button>
          </div>
          <pre class="artifact-content mono" data-testid="artifact-content">{{ selectedPreview.text }}</pre>
          <div v-if="selectedPreview.clipped" class="small muted" data-testid="artifact-clipped">
            已截断显示前 {{ PREVIEW_LIMIT }} 字符，内容共 {{ selectedPreview.total }} 字符
            （文件大小 {{ size(bodyMeta?.size ?? selected.size_bytes) }}）。
          </div>
        </template>
        <div v-else class="small muted" data-testid="artifact-no-content">
          该产物没有可读取的文本内容。
        </div>
      </div>
    </div>
  </details>
</template>

<style scoped>
.artifact-item {
  display: grid;
  grid-template-columns: 84px 76px 84px minmax(0, 1fr);
  gap: 8px;
  align-items: baseline;
  width: 100%;
  text-align: left;
  font-size: 11px;
}

.artifact-item.active {
  border-color: var(--purple);
}

.artifact-key {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.artifact-viewer {
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  padding: 8px;
}

.artifact-content {
  margin: 0;
  padding: 6px 8px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--bg);
  max-height: 40vh;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
}

.error {
  margin: 0;
  color: var(--red);
}
</style>
