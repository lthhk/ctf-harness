<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api/client'
import { runStore } from '../stores/run'
import RunHeader from '../components/RunHeader.vue'
import AgentMessages from '../components/AgentMessages.vue'
import ActionLog from '../components/ActionLog.vue'
import TodoPanel from '../components/TodoPanel.vue'
import NotesPanel from '../components/NotesPanel.vue'
import ArtifactPanel from '../components/ArtifactPanel.vue'
import ValidationPanel from '../components/ValidationPanel.vue'
import ContextInspector from '../components/ContextInspector.vue'
import ModelCallInspector from '../components/ModelCallInspector.vue'
import RunComposer from '../components/RunComposer.vue'
import EmptyState from '../components/EmptyState.vue'

const route = useRoute()
const router = useRouter()
const store = runStore

const busy = ref(false)
const notice = ref('')
const error = ref('')
const composerRef = ref<InstanceType<typeof RunComposer> | null>(null)
/** The skill versions this run actually used; the registry may differ. */
const skillVersions = ref<Record<string, string> | null>(null)

const runId = computed(() => String(route.params.runId ?? ''))
const state = store.state

/**
 * The right column is a drawer below the wide breakpoint. It starts closed on
 * a narrow screen, because a drawer that covers the log on the first paint
 * hides the thing the user came to read.
 */
const narrow = ref(false)
const rightHidden = ref(false)

function syncViewport(): void {
  narrow.value = window.matchMedia('(max-width: 1100px)').matches
  if (narrow.value) rightHidden.value = true
}

const TERMINAL_EVENTS = new Set([
  'run.finished',
  'run.succeeded',
  'run.failed',
  'run.exhausted',
  'run.cancelled',
  'run.stopped',
  'run.interrupted',
])

async function subscribe(): Promise<void> {
  if (!runId.value) return
  error.value = ''
  skillVersions.value = null
  await store.subscribe(runId.value)
  void loadSkillVersions(runId.value)
}

/** The versions this run used; the registry may have moved on since. */
async function loadSkillVersions(id: string): Promise<void> {
  try {
    const result = await api.getRunSkills(id)
    skillVersions.value = result?.skill_versions ?? null
  } catch {
    skillVersions.value = null
  }
}

onMounted(() => {
  syncViewport()
  window.addEventListener('resize', syncViewport)
  void subscribe()
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', syncViewport)
  store.close()
})

watch(runId, () => {
  void subscribe()
})

// A terminal event means the backend finished the run: refresh the snapshot
// so the header shows the final status (not an inferred one).
watch(
  () => state.events.length,
  () => {
    const last = state.events[state.events.length - 1]
    if (last && TERMINAL_EVENTS.has(last.event_type)) {
      void store.refreshSnapshot()
    }
  },
)

async function sendSupplement(text: string): Promise<void> {
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    const queued = await store.sendMessage(text)
    notice.value = queued ? '补充已排队，将在模型请求边界生效。' : '补充已提交。'
    // The draft is cleared only after the backend accepted it.
    composerRef.value?.clearDraft()
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = false
  }
}

async function cancelRun(): Promise<void> {
  busy.value = true
  error.value = ''
  try {
    await store.cancel()
    notice.value = '已请求取消，等待后端确认终态。'
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = false
  }
}

async function rerunRun(payload: {
  model_profile?: string | null
  budget_profile?: string | null
  thinking_override?: boolean | null
}): Promise<void> {
  busy.value = true
  error.value = ''
  try {
    const newRunId = await store.rerun(payload)
    if (newRunId) {
      await router.push(`/runs/${encodeURIComponent(newRunId)}`)
    }
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = false
  }
}

/** A resource that failed to load: the reason, and a way to try again. */
const resourceErrors = computed(() =>
  Object.entries(state.resources)
    .filter(([, entry]) => entry.error)
    .map(([key, entry]) => ({ key, error: entry.error as string })),
)

async function retryResource(key: string): Promise<void> {
  await store.refreshResource(key as Parameters<typeof store.refreshResource>[0])
}

/** 404 means the run does not exist; anything else is a transport or server fault. */
const notFound = computed(() => state.errorKind === 'not_found')
const failed = computed(() => state.errorKind === 'failed')
</script>

<template>
  <div data-testid="run-page">
    <div v-if="state.loading" class="page muted" data-testid="run-loading">加载运行快照…</div>

    <div v-else-if="failed" class="page" data-testid="run-failed">
      <EmptyState
        title="无法读取该运行"
        hint="后端没有返回这个运行的快照。可能是网络或服务故障，稍后可重试；这不代表运行不存在。"
        testid="run-failed-state"
      >
        <button type="button" data-testid="run-retry" @click="subscribe">重试</button>
      </EmptyState>
    </div>

    <EmptyState
      v-else-if="notFound || (!state.snapshot && state.errorKind === null && !state.loading)"
      title="未找到该运行"
      hint="后端没有这个运行的记录，可能运行 ID 有误或记录已被清理。"
      testid="run-missing"
    />

    <template v-else-if="state.snapshot">
      <div class="page" style="padding-bottom: 0">
        <div class="page-head">
          <h2>运行工作台</h2>
          <span class="sub mono">{{ state.runId }}</span>
          <span class="grow"></span>
          <button
            type="button"
            data-testid="toggle-right"
            :aria-expanded="!rightHidden"
            aria-controls="run-right-column"
            @click="rightHidden = !rightHidden"
          >
            {{ rightHidden ? '显示右栏' : '隐藏右栏' }}
          </button>
        </div>
        <p v-if="error" class="error" data-testid="run-error">{{ error }}</p>
        <p v-if="notice" class="notice" data-testid="run-notice">{{ notice }}</p>
        <p v-if="state.syncing" class="muted small" data-testid="run-syncing-note">
          正在同步详情…
        </p>
        <ul v-if="resourceErrors.length" class="resource-errors" data-testid="resource-errors">
          <li v-for="item in resourceErrors" :key="item.key">
            <span>{{ item.key }} 读取失败：{{ item.error }}</span>
            <button type="button" :data-testid="`resource-retry-${item.key}`" @click="retryResource(item.key)">
              重试
            </button>
          </li>
        </ul>
      </div>

      <div class="workbench" :class="{ 'right-hidden': rightHidden }">
        <div class="center-col">
          <RunHeader
            :snapshot="state.snapshot"
            :connected="state.connected"
            :connecting="state.connecting"
            :syncing="state.syncing"
            :skill-versions="skillVersions"
          />
          <AgentMessages :messages="state.messages" :events="state.events" />
          <ActionLog
            :events="state.events"
            :connected="state.connected"
            :last-seq="state.snapshot?.last_seq ?? null"
          />
        </div>

        <aside
          id="run-right-column"
          class="right-col"
          :class="{ 'drawer-open': !rightHidden }"
          data-testid="right-column"
        >
          <div v-if="narrow" class="row drawer-head">
            <strong>关联详情</strong>
            <span class="grow"></span>
            <button type="button" data-testid="close-right" @click="rightHidden = true">关闭</button>
          </div>
          <TodoPanel :todos="state.todos" />
          <NotesPanel :notes="state.notes" />
          <ArtifactPanel
            :artifacts="state.artifacts"
            :candidates="state.snapshot.candidates ?? []"
            :run-id="state.runId"
          />
          <ValidationPanel
            :validations="state.validations"
            :candidates="state.snapshot.candidates ?? []"
          />
          <ContextInspector :model-calls="state.modelCalls" :load="store.loadContext" />
          <ModelCallInspector :model-calls="state.modelCalls" />
        </aside>
      </div>

      <RunComposer
        ref="composerRef"
        class="composer"
        :snapshot="state.snapshot"
        :busy="busy"
        @send="sendSupplement"
        @cancel="cancelRun"
        @rerun="rerunRun"
      />
    </template>
  </div>
</template>

<style scoped>
.error {
  margin: 0 0 6px;
  color: var(--red);
}

.notice {
  margin: 0 0 6px;
  color: var(--green);
}

.resource-errors {
  list-style: none;
  margin: 6px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.resource-errors li {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--fs-helper);
  color: var(--amber);
}

.drawer-head {
  padding-bottom: 4px;
  border-bottom: 1px solid var(--border-subtle);
}
</style>
