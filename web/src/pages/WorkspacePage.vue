<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, newRequestId } from '../api/client'
import type { RunSnapshot, SettingsStatus, Task, Workspace } from '../api/client'
import EmptyState from '../components/EmptyState.vue'
import StatusTag from '../components/StatusTag.vue'

const route = useRoute()
const router = useRouter()

const workspaces = ref<Workspace[]>([])
const tasks = ref<Task[]>([])
const runs = ref<RunSnapshot[]>([])
const runTotal = ref(0)
const settings = ref<SettingsStatus | null>(null)
const loading = ref(false)
const error = ref('')
const creating = ref(false)

const PAGE_SIZE = 20
const offset = ref(0)
const statusFilter = ref('')
const challengeFilter = ref('')
/** The runs panel; the navigation links to it with `?section=runs`. */
const runsPanel = ref<HTMLElement | null>(null)

const selectedTaskId = ref('')
const modelProfile = ref('')
const budgetProfile = ref('')
const thinking = ref<'inherit' | 'on' | 'off'>('inherit')
const mock = ref(false)
const enableSubmission = ref(false)

const modelConfigured = computed(() => settings.value?.model_configured === true)
const createDisabled = computed(() => !modelConfigured.value || !selectedTaskId.value || creating.value)

/** The page shows N of M; the two numbers are never conflated. */
const runRange = computed(() => {
  const total = runTotal.value
  if (!total) return '0 条运行'
  const from = total ? offset.value + 1 : 0
  const to = Math.min(offset.value + PAGE_SIZE, total)
  return `本页 ${runs.value.length} 条（第 ${from}-${to} 条）/ 共 ${total} 条`
})

const canPrev = computed(() => offset.value > 0)
const canNext = computed(() => offset.value + PAGE_SIZE < runTotal.value)

watch(
  () => route.query.task_id,
  (value) => {
    if (typeof value === 'string' && value) selectedTaskId.value = value
  },
  { immediate: true },
)

// The filters and the page live in the URL, so returning from a run detail
// restores the position the reader left.
watch(
  () => [route.query.status, route.query.challenge_id, route.query.offset] as const,
  ([status, challenge, page]) => {
    statusFilter.value = typeof status === 'string' ? status : ''
    challengeFilter.value = typeof challenge === 'string' ? challenge : ''
    offset.value = Number(page ?? '0') || 0
  },
  { immediate: true },
)

/** `?section=runs` scrolls to the run history. */
watch(
  () => route.query.section,
  (section) => {
    if (section !== 'runs') return
    void nextTick(() => runsPanel.value?.scrollIntoView({ block: 'start' }))
  },
  { immediate: true },
)

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const [ws, ts, page] = await Promise.all([
      api.getWorkspaces(),
      api.getTasks(),
      api.getRuns({
        limit: PAGE_SIZE,
        offset: offset.value,
        status: statusFilter.value.trim() || undefined,
        challenge_id: challengeFilter.value.trim() || undefined,
      }),
    ])
    workspaces.value = ws ?? []
    tasks.value = ts ?? []
    runs.value = page?.items ?? []
    runTotal.value = page?.total ?? 0
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
    runs.value = []
    tasks.value = []
    workspaces.value = []
  } finally {
    loading.value = false
  }
  try {
    settings.value = await api.getSettingsStatus()
  } catch {
    settings.value = null
  }
}

onMounted(load)

async function applyFilters(): Promise<void> {
  offset.value = 0
  await router.replace({
    path: route.path,
    query: {
      ...route.query,
      offset: '0',
      status: statusFilter.value.trim() || undefined,
      challenge_id: challengeFilter.value.trim() || undefined,
    },
  })
  await load()
}

async function changePage(delta: number): Promise<void> {
  const next = Math.max(0, offset.value + delta * PAGE_SIZE)
  if (next >= runTotal.value && delta > 0) return
  offset.value = next
  await router.replace({ path: route.path, query: { ...route.query, offset: String(next) } })
  await load()
}

async function createRun(): Promise<void> {
  if (!modelConfigured.value) return
  if (!selectedTaskId.value) return
  creating.value = true
  error.value = ''
  try {
    const result = await api.createRun({
      task_id: selectedTaskId.value,
      model_profile: modelProfile.value.trim() || null,
      budget_profile: budgetProfile.value.trim() || null,
      thinking_override:
        thinking.value === 'inherit' ? null : thinking.value === 'on' ? true : false,
      request_id: newRequestId('create'),
      mock: mock.value,
    })
    await router.push(`/runs/${encodeURIComponent(result.run_id)}`)
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    creating.value = false
  }
}
</script>

<template>
  <div class="page" data-testid="workspace-page">
    <div class="page-head">
      <h2>工作空间</h2>
      <span class="sub">最近运行、任务与实验入口</span>
    </div>

    <p v-if="error" class="error" data-testid="page-error">{{ error }}</p>

    <div class="stack">
      <section ref="runsPanel" class="panel" data-testid="runs-panel">
        <div class="panel-head">
          <h3>最近运行</h3>
          <span class="muted small" data-testid="runs-range">{{ runRange }}</span>
        </div>
        <div class="panel-body tight">
          <div class="log-toolbar">
            <input
              v-model="statusFilter"
              placeholder="按状态过滤（如 RUNNING）"
              data-testid="runs-status-filter"
            />
            <input
              v-model="challengeFilter"
              placeholder="按 challenge_id 过滤"
              data-testid="runs-challenge-filter"
            />
            <button type="button" data-testid="runs-filter-apply" @click="applyFilters">筛选</button>
            <button type="button" data-testid="runs-filter-reset" @click="((statusFilter = ''), (challengeFilter = ''), applyFilters())">
              清除筛选
            </button>
            <span class="grow"></span>
            <button type="button" :disabled="!canPrev" data-testid="runs-prev" @click="changePage(-1)">
              上一页
            </button>
            <span class="muted small">第 {{ Math.floor(offset / PAGE_SIZE) + 1 }} 页</span>
            <button type="button" :disabled="!canNext" data-testid="runs-next" @click="changePage(1)">
              下一页
            </button>
          </div>

          <EmptyState
            v-if="loading"
            title="正在读取运行…"
            hint=""
            testid="runs-loading"
          />
          <EmptyState
            v-else-if="!runs.length"
            title="暂无运行"
            :hint="statusFilter || challengeFilter
              ? '当前筛选条件下没有运行记录。清除筛选即可看到全部记录。'
              : '还没有任何真实运行。创建一次运行后这里会显示真实记录。'"
            testid="runs-empty"
          />
          <table v-else class="grid" data-testid="runs-list">
            <thead>
              <tr>
                <th>运行</th>
                <th>任务</th>
                <th>状态</th>
                <th>验收</th>
                <th>来源</th>
                <th>创建时间</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="run in runs" :key="run.run_id">
                <td>
                  <RouterLink :to="`/runs/${encodeURIComponent(run.run_id)}`" class="mono">
                    {{ run.run_id }}
                  </RouterLink>
                </td>
                <td :title="run.task_id ?? ''">{{ run.task_title || run.challenge_id || run.task_id || '—' }}</td>
                <td><StatusTag :status="run.status" kind="run" /></td>
                <td><StatusTag :status="run.verification_status" kind="verification" /></td>
                <td>
                  <StatusTag
                    :status="run.source === 'legacy' ? 'IMPORTED' : run.execution_origin === 'test' ? 'MOCK' : 'NATIVE'"
                    kind="source"
                  />
                </td>
                <td class="mono muted">{{ run.created_at || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="panel">
        <div class="panel-head">
          <h3>创建运行</h3>
          <span class="muted small">从已登记任务开始</span>
        </div>
        <div class="panel-body stack">
          <p v-if="!modelConfigured" class="banner warn" data-testid="model-not-configured">
            未配置模型：后端未配置模型后端，无法创建真实运行。请先在系统设置中确认模型配置。
          </p>

          <div class="row">
            <label class="field">
              <span>任务</span>
              <select v-model="selectedTaskId" data-testid="create-task-select">
                <option value="">选择任务</option>
                <option v-for="task in tasks" :key="task.task_id" :value="task.task_id"
                        :title="task.task_id">
                  {{ task.title || task.challenge_id }} · {{ task.task_id }}
                </option>
              </select>
            </label>
            <label class="field">
              <span>模型配置</span>
              <input v-model="modelProfile" placeholder="model_profile" data-testid="create-model-profile" />
            </label>
            <label class="field">
              <span>预算配置</span>
              <input v-model="budgetProfile" placeholder="budget_profile" data-testid="create-budget-profile" />
            </label>
            <label class="field">
              <span>thinking</span>
              <select v-model="thinking" data-testid="create-thinking">
                <option value="inherit">继承默认</option>
                <option value="on">开启</option>
                <option value="off">关闭</option>
              </select>
            </label>
          </div>

          <details class="advanced">
            <summary>高级配置</summary>
            <div class="row" style="margin-top: 6px">
              <label class="row" style="gap: 4px">
                <input v-model="mock" type="checkbox" data-testid="create-mock" />
                <span class="muted small">模拟执行</span>
              </label>
              <label class="row" style="gap: 4px">
                <input v-model="enableSubmission" type="checkbox" data-testid="create-enable-submission" />
                <span class="muted small">允许提交答案</span>
              </label>
            </div>
          </details>

          <div class="row">
            <button
              type="button"
              class="primary"
              :disabled="createDisabled"
              data-testid="create-run"
              @click="createRun"
            >
              创建运行
            </button>
            <span class="muted small">创建请求使用幂等 request_id；重跑会生成新的运行 ID。</span>
          </div>
        </div>
      </section>

      <section class="panel">
        <div class="panel-head">
          <h3>工作空间</h3>
          <span class="muted small">{{ workspaces.length }} 个</span>
        </div>
        <div class="panel-body tight">
          <EmptyState
            v-if="!workspaces.length"
            title="暂无工作空间"
            hint="后端没有登记任何工作空间。先登记任务后再创建运行。"
            testid="workspaces-empty"
          />
          <table v-else class="grid" data-testid="workspaces-list">
            <thead>
              <tr>
                <th>ID</th>
                <th>描述</th>
                <th>运行数</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="workspace in workspaces" :key="workspace.workspace_id">
                <td class="mono">{{ workspace.workspace_id }}</td>
                <td>{{ workspace.description || '—' }}</td>
                <td class="num">{{ workspace.run_count }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="panel">
        <div class="panel-head">
          <h3>已登记任务</h3>
          <span class="muted small">{{ tasks.length }} 个</span>
          <RouterLink to="/tasks" class="muted small">在任务清单中管理</RouterLink>
        </div>
        <div class="panel-body tight">
          <EmptyState
            v-if="!tasks.length"
            title="暂无任务"
            hint="没有已登记的任务，无法创建真实运行。"
            testid="tasks-empty"
          />
          <table v-else class="grid" data-testid="tasks-list">
            <thead>
              <tr>
                <th>任务</th>
                <th>挑战</th>
                <th>标题</th>
                <th>来源</th>
                <th>网络</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="task in tasks" :key="task.task_id">
                <td class="mono">{{ task.task_id }}</td>
                <td class="mono">{{ task.challenge_id }}</td>
                <td>{{ task.title || '—' }}</td>
                <td class="muted">{{ task.source_kind || '—' }}</td>
                <td class="muted">{{ task.network_profile || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.banner {
  margin: 0;
  padding: 6px 9px;
  border-radius: var(--radius-control);
  border: 1px solid var(--amber);
  color: var(--amber);
  font-size: var(--fs-helper);
}

.error {
  margin: 0 0 8px;
  color: var(--red);
}

.field {
  display: inline-flex;
  flex-direction: column;
  gap: 2px;
  font-size: var(--fs-helper);
  color: var(--text-secondary);
}
</style>
