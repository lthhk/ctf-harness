<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api/client'
import type { Task, TaskQueueState } from '../api/client'
import EmptyState from '../components/EmptyState.vue'

const router = useRouter()
const tasks = ref<Task[]>([])
const allTasks = ref<Task[]>([])
const challengeId = ref('')
const workspaceId = ref('')
const sourceKind = ref('')
const keyword = ref('')
const loading = ref(false)
const error = ref('')
const loaded = ref(false)
/** The selected tasks, deduplicated by task_id. */
const selected = ref<string[]>([])
/** What the task registry is being asked to do. */
const busy = ref('')
const notice = ref('')
const createKind = ref('catalog')
const createRef = ref('')
const createChallengeId = ref('')
const importPath = ref('')
/** The queue of consecutive tasks. */
const queue = ref<TaskQueueState | null>(null)
/** A trial run: the harness's mock backend, no model and no quota. */
const queueMock = ref(true)
/** When the last queue ended; the summary is reported once. */
const lastFinishedAt = ref('')
const fileInput = ref<HTMLInputElement | null>(null)
let queueTimer: number | null = null

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    allTasks.value =
      (await api.getTasks({
        challenge_id: challengeId.value.trim() || undefined,
        workspace_id: workspaceId.value.trim() || undefined,
        source_kind: sourceKind.value.trim() || undefined,
      })) ?? []
    tasks.value = allTasks.value
    loaded.value = true
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
    allTasks.value = []
    tasks.value = []
    loaded.value = true
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  await load()
  await loadQueue()
  queueTimer = window.setInterval(() => {
    void loadQueue()
  }, 1000)
})

onBeforeUnmount(() => {
  if (queueTimer !== null) {
    window.clearInterval(queueTimer)
    queueTimer = null
  }
})

async function loadQueue(): Promise<void> {
  try {
    const state = await api.getTaskQueue()
    // The queue drops its record when it ends; the summary of how it went is
    // reported once.
    const finished = state.last?.finished_at ?? ''
    if (finished && finished !== lastFinishedAt.value) {
      lastFinishedAt.value = finished
      const total = state.last?.total ?? 0
      const done = state.last?.done ?? 0
      const failed = state.last?.failed ?? 0
      notice.value = `连续执行完成：${total} 个任务，${done} 个通过${failed ? `，${failed} 个失败` : ''}`
    }
    queue.value = state
  } catch {
    /* the queue is optional; the list still works without it */
  }
}

/**
 * The text search is a view filter over the loaded tasks. The scope is shown
 * so the reader knows what the filter applies to.
 */
const filtered = computed(() => {
  const term = keyword.value.trim().toLowerCase()
  if (!term) return tasks.value
  return tasks.value.filter((task) =>
    [task.task_id, task.challenge_id, task.title, task.source_kind, task.workspace_id]
      .join(' ')
      .toLowerCase()
      .includes(term),
  )
})

const allSelected = computed(
  () => filtered.value.length > 0 && filtered.value.every((task) => selected.value.includes(task.task_id)),
)

/** The tasks the operator picked, in the order of the list. */
const selectedTasks = computed(() =>
  filtered.value.filter((task) => selected.value.includes(task.task_id)),
)

function toggle(task: Task): void {
  const index = selected.value.indexOf(task.task_id)
  if (index >= 0) selected.value.splice(index, 1)
  else selected.value.push(task.task_id)
}

function toggleAll(): void {
  if (allSelected.value) {
    const visible = new Set(filtered.value.map((task) => task.task_id))
    selected.value = selected.value.filter((id) => !visible.has(id))
    return
  }
  const merged = new Set(selected.value)
  for (const task of filtered.value) merged.add(task.task_id)
  selected.value = Array.from(merged)
}

function clearSelection(): void {
  selected.value = []
}

/** A run of one task: the workspace composer takes over from here. */
function startRun(): void {
  const task = selectedTasks.value[0]
  if (!task) return
  void router.push({ path: '/', query: { task_id: task.task_id } })
}

/** The selection travels to the evaluation centre as task ids. */
function toEvaluation(): void {
  void router.push({ path: '/evaluations', query: { task_ids: selected.value.join(',') } })
}

// ---------- the task registry ----------
async function createTask(): Promise<void> {
  busy.value = 'create'
  error.value = ''
  notice.value = ''
  try {
    const task = await api.createTask({
      source_kind: createKind.value,
      source_ref: createRef.value.trim(),
      challenge_id: createChallengeId.value.trim() || undefined,
    })
    notice.value = `已登记任务 ${task.challenge_id}（${task.task_id}）`
    createRef.value = ''
    createChallengeId.value = ''
    await load()
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = ''
  }
}

async function importByPath(): Promise<void> {
  busy.value = 'import'
  error.value = ''
  notice.value = ''
  try {
    const result = await api.importTasks({ path: importPath.value.trim() })
    notice.value = importSummary(result.registered, result.failed)
    importPath.value = ''
    await load()
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = ''
  }
}

async function importFile(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  busy.value = 'import'
  error.value = ''
  notice.value = ''
  try {
    const content = await file.text()
    const result = await api.importTasks({ content, filename: file.name })
    notice.value = importSummary(result.registered, result.failed)
    await load()
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = ''
    input.value = ''
  }
}

function importSummary(registered: number, failed: number): string {
  const parts = [`已登记 ${registered} 个任务`]
  if (failed) parts.push(`${failed} 个失败（看下方错误）`)
  return parts.join('，')
}

async function downloadTemplate(): Promise<void> {
  busy.value = 'template'
  error.value = ''
  try {
    const template = await api.getTaskTemplate()
    const blob = new Blob([JSON.stringify(template, null, 2) + '\n'], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = 'task-template.json'
    link.click()
    URL.revokeObjectURL(url)
    notice.value = '已下载任务文件模板（三种任务通用，改里面的 mode 决定必填字段）'
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = ''
  }
}

/** Delete every selected task; the ones that cannot go report why. */
async function deleteSelected(): Promise<void> {
  busy.value = 'delete'
  error.value = ''
  notice.value = ''
  const targets = selectedTasks.value
  if (!targets.length) return
  const deleted: string[] = []
  const refused: string[] = []
  for (const task of targets) {
    try {
      await api.deleteTask(task.task_id, true)
      deleted.push(task.challenge_id || task.task_id)
    } catch (err) {
      refused.push(`${task.challenge_id || task.task_id}：${err instanceof Error ? err.message : String(err)}`)
    }
  }
  notice.value = deleted.length ? `已删除 ${deleted.length} 个任务` : ''
  if (refused.length) error.value = refused.join('；')
  selected.value = []
  await load()
}

// ---------- consecutive runs ----------
async function startQueue(): Promise<void> {
  busy.value = 'queue'
  error.value = ''
  notice.value = ''
  try {
    queue.value = await api.startTaskQueue({ task_ids: selected.value, mock: queueMock.value })
    notice.value = `已排入 ${selected.value.length} 个任务，按顺序一个个执行` +
      (queueMock.value ? '（试跑：不调模型）' : '')
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = ''
  }
}

async function clearQueue(): Promise<void> {
  error.value = ''
  try {
    queue.value = await api.clearTaskQueue()
    lastFinishedAt.value = ''
    notice.value = '已清除连续执行的记录'
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  }
}

async function stopQueue(): Promise<void> {
  error.value = ''
  try {
    queue.value = await api.stopTaskQueue()
    notice.value = '队列已停止：正在跑的任务跑完后不再排下一个'
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  }
}

/** One line about the queue; the details are in the run list. */
const queueLine = computed(() => {
  const items = queue.value?.items ?? []
  if (!items.length) return ''
  const done = items.filter((item) => item.status === 'done').length
  const failed = items.filter((item) => item.status === 'failed').length
  const current = queue.value?.current
  const parts = [`连续执行 ${done + failed}/${items.length}`]
  if (current?.challenge_id) parts.push(`当前 ${current.challenge_id}`)
  if (failed) parts.push(`${failed} 个失败`)
  return parts.join(' · ')
})

/** How far the queue got, in percent. */
const queuePercent = computed(() => {
  const items = queue.value?.items ?? []
  if (!items.length) return 0
  const finished = items.filter((item) =>
    ['done', 'failed', 'timeout', 'skipped'].includes(item.status)).length
  return Math.round((finished / items.length) * 100)
})

const queueRunning = computed(() => Boolean(queue.value?.items?.length))
</script>

<template>
  <div class="page" data-testid="task-page">
    <div class="page-head">
      <h2>任务清单</h2>
      <span class="sub">已登记任务，可搜索、筛选、导入导出，并批量进入评测</span>
      <span class="grow"></span>
      <span class="muted small" data-testid="task-count">
        {{ filtered.length }} / {{ tasks.length }} 个任务
      </span>
    </div>

    <section class="panel" data-testid="task-registry">
      <div class="panel-head">
        <h3>登记任务</h3>
        <span class="muted small">任务文件是一个 JSON 清单：填好后整份导入</span>
      </div>
      <div class="panel-body">
        <p v-if="notice" class="muted small" data-testid="task-notice">{{ notice }}</p>
        <p v-if="error" class="error" data-testid="task-error">{{ error }}</p>

        <div class="row registry-row">
          <select v-model="createKind" data-testid="task-create-kind" aria-label="任务来源">
            <option value="catalog">任务文件</option>
            <option value="local_dir">本地题目目录</option>
          </select>
          <input
            v-model="createRef"
            class="grow"
            placeholder="任务文件路径（natas-tasks.json）或题目目录"
            data-testid="task-create-ref"
          />
          <input
            v-if="createKind === 'catalog'"
            v-model="createChallengeId"
            placeholder="任务 id"
            data-testid="task-create-challenge"
          />
          <button
            type="button"
            :disabled="busy === 'create'"
            data-testid="task-create-submit"
            @click="createTask"
          >
            {{ busy === 'create' ? '登记中…' : '新建任务' }}
          </button>
        </div>

        <div class="row registry-row">
          <input
            v-model="importPath"
            class="grow"
            placeholder="服务器上的任务文件路径"
            data-testid="task-import-path"
          />
          <button
            type="button"
            :disabled="busy === 'import'"
            data-testid="task-import-submit"
            @click="importByPath"
          >
            按路径导入
          </button>
          <input
            ref="fileInput"
            type="file"
            accept="application/json,.json"
            class="hidden-file"
            data-testid="task-import-file"
            @change="importFile"
          />
          <button type="button" data-testid="task-import-file-button" @click="fileInput?.click()">
            导入文件
          </button>
          <button type="button" data-testid="task-template-download" @click="downloadTemplate">
            下载模板
          </button>
        </div>
      </div>
    </section>

    <div class="log-toolbar">
      <input
        v-model="challengeId"
        placeholder="challenge_id"
        data-testid="task-challenge-filter"
      />
      <input
        v-model="workspaceId"
        placeholder="工作空间"
        data-testid="task-workspace-filter"
      />
      <input
        v-model="sourceKind"
        placeholder="来源"
        data-testid="task-source-filter"
      />
      <button type="button" data-testid="task-filter-apply" @click="load">筛选</button>
      <input
        v-model="keyword"
        class="grow"
        type="search"
        placeholder="搜索标题 / 标识（只影响显示）"
        data-testid="task-keyword"
      />
    </div>

    <div class="log-toolbar" v-if="selected.length">
      <span class="muted small" data-testid="task-selected-count">已选 {{ selected.length }} 个任务</span>
      <button type="button" data-testid="task-clear-selection" @click="clearSelection">清除选择</button>
      <button
        type="button"
        :disabled="selectedTasks.length !== 1"
        title="只能对单个任务创建运行；多个任务用「连续执行所选」"
        data-testid="task-start-run"
        @click="startRun"
      >
        创建运行
      </button>
      <button
        type="button"
        :disabled="busy === 'queue'"
        data-testid="task-start-queue"
        @click="startQueue"
      >
        连续执行所选
      </button>
      <label class="muted small">
        <input v-model="queueMock" type="checkbox" data-testid="task-queue-mock" />
        试跑（不调模型）
      </label>
      <button
        v-if="queue?.items.length"
        type="button"
        :disabled="busy === 'queue'"
        data-testid="task-queue-stop"
        @click="stopQueue"
      >
        停止队列
      </button>
      <button
        type="button"
        :disabled="busy === 'delete'"
        data-testid="task-delete-selected"
        @click="deleteSelected"
      >
        删除所选
      </button>
      <button type="button" class="primary" data-testid="task-to-evaluation" @click="toEvaluation">
        用所选任务创建评测计划
      </button>
      <span v-if="queueRunning" class="progress" data-testid="task-queue-progress"
            role="progressbar" :aria-valuenow="queuePercent" aria-valuemin="0" aria-valuemax="100">
        <span class="progress-fill" :style="{ width: queuePercent + '%' }"></span>
      </span>
      <span v-if="queueLine" class="muted small" data-testid="task-queue-status">{{ queueLine }}</span>
      <button
        v-if="queue?.items.length || queue?.last?.total"
        type="button"
        data-testid="task-queue-clear"
        @click="clearQueue"
      >
        清除记录
      </button>
    </div>

    <section class="panel">
      <div class="panel-body tight">
        <EmptyState
          v-if="loading"
          title="正在读取任务…"
          hint=""
          testid="tasks-loading"
        />
        <EmptyState
          v-else-if="!tasks.length"
          title="暂无任务"
          hint="没有匹配的已登记任务。用上面的「导入文件」导入一个任务清单，或「新建任务」登记一个。"
          testid="tasks-empty"
        />
        <EmptyState
          v-else-if="!filtered.length"
          title="没有匹配的任务"
          hint="当前关键词在已加载的任务中没有匹配项。搜索只影响显示，后台记录未被删除。"
          testid="tasks-filtered-empty"
        />
        <table v-else class="grid" data-testid="task-table">
          <thead>
            <tr>
              <th>
                <input
                  type="checkbox"
                  :checked="allSelected"
                  data-testid="task-select-all"
                  aria-label="选择本页任务"
                  @change="toggleAll"
                />
              </th>
              <th>任务</th>
              <th>挑战</th>
              <th>标题</th>
              <th>工作空间</th>
              <th>来源</th>
              <th>网络</th>
              <th>登记时间</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="task in filtered" :key="task.task_id">
              <td>
                <input
                  type="checkbox"
                  :checked="selected.includes(task.task_id)"
                  :data-task="task.task_id"
                  data-testid="task-select"
                  :aria-label="`选择任务 ${task.task_id}`"
                  @change="toggle(task)"
                />
              </td>
              <td class="mono">{{ task.task_id }}</td>
              <td class="mono">{{ task.challenge_id }}</td>
              <td>{{ task.title || '—' }}</td>
              <td class="muted">{{ task.workspace_id || '—' }}</td>
              <td class="muted">
                {{ task.source_kind || '—' }}
                <div v-if="task.source_ref" class="mono small muted">{{ task.source_ref }}</div>
              </td>
              <td class="muted">{{ task.network_profile || '—' }}</td>
              <td class="mono muted">{{ task.created_at || '—' }}</td>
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

.registry-row {
  margin-bottom: var(--sp-2);
}

.hidden-file {
  display: none;
}

/* The progress of the consecutive runs. */
.progress {
  width: 120px;
  height: 6px;
  border-radius: 3px;
  background: var(--border-subtle);
  overflow: hidden;
}

.progress-fill {
  display: block;
  height: 100%;
  background: var(--accent);
  transition: width 0.3s ease;
}
</style>
