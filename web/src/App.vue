<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { RouterLink, RouterView, useRoute } from 'vue-router'
import type { RouteLocationRaw } from 'vue-router'
import { api } from './api/client'
import type { RunSnapshot, Workspace } from './api/client'

const NARROW_QUERY = '(max-width: 860px)'
const DENSITY_KEY = 'ctf-harness.density'

type Density = 'comfortable' | 'compact'

interface NavItem {
  label: string
  to: RouteLocationRaw
  active: boolean
}

const route = useRoute()

const mediaQuery = typeof window === 'undefined' ? null : window.matchMedia(NARROW_QUERY)
/** Below 860px the sidebar becomes an overlay drawer, so it starts closed. */
const narrow = ref(mediaQuery?.matches ?? false)
const sideCollapsed = ref(mediaQuery?.matches ?? false)

const toggleRef = ref<HTMLButtonElement | null>(null)
const closeRef = ref<HTMLButtonElement | null>(null)

const workspaces = ref<Workspace[]>([])
const runs = ref<RunSnapshot[]>([])
const workspaceError = ref('')
const runsError = ref('')

const density = ref<Density>(readDensity())
if (typeof document !== 'undefined') {
  document.documentElement.dataset.density = density.value
}

/**
 * The navigation is grouped by purpose. There is no separate runs list route,
 * so 运行记录 points at the workspace page (its run history section).
 */
const navGroups = computed<{ title: string; items: NavItem[] }[]>(() => [
  {
    title: '工作',
    items: [
      {
        label: '工作空间概览',
        to: '/',
        active: route.path === '/' && route.query.section !== 'runs',
      },
      { label: '任务清单', to: '/tasks', active: route.path === '/tasks' },
      {
        label: '运行记录',
        to: { path: '/', query: { section: 'runs' } },
        active: route.path === '/' && route.query.section === 'runs',
      },
      { label: '评测中心', to: '/evaluations', active: route.path === '/evaluations' },
    ],
  },
  {
    title: '资源',
    items: [
      { label: '知识库', to: '/knowledge', active: route.path === '/knowledge' },
      { label: 'Skill', to: '/skills', active: route.path === '/skills' },
    ],
  },
  {
    title: '系统',
    items: [{ label: '配置与服务状态', to: '/settings', active: route.path === '/settings' }],
  },
])

function readDensity(): Density {
  try {
    return window.localStorage.getItem(DENSITY_KEY) === 'compact' ? 'compact' : 'comfortable'
  } catch {
    return 'comfortable'
  }
}

function setDensity(value: Density): void {
  density.value = value
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.density = value
  }
  try {
    window.localStorage.setItem(DENSITY_KEY, value)
  } catch {
    /* storage may be unavailable — the switch still applies for this session */
  }
}

function errorText(err: unknown): string {
  if (err instanceof Error && err.message) return err.message
  return String(err)
}

function shortId(id: string): string {
  return id.length > 8 ? id.slice(0, 8) : id
}

async function loadSidebar(): Promise<void> {
  try {
    workspaces.value = await api.getWorkspaces()
    workspaceError.value = ''
  } catch (err) {
    workspaces.value = []
    workspaceError.value = errorText(err)
  }
  try {
    const page = await api.getRuns({ limit: 8 })
    runs.value = page.items ?? []
    runsError.value = ''
  } catch (err) {
    runs.value = []
    runsError.value = errorText(err)
  }
}

function closeSidebar(): void {
  sideCollapsed.value = true
  nextTick(() => toggleRef.value?.focus())
}

function toggleSidebar(): void {
  sideCollapsed.value = !sideCollapsed.value
  if (narrow.value && !sideCollapsed.value) {
    nextTick(() => closeRef.value?.focus())
  }
}

function onNavClick(event: MouseEvent, navigate: (e?: MouseEvent) => void): void {
  navigate(event)
  if (narrow.value) closeSidebar()
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Escape') return
  if (narrow.value && !sideCollapsed.value) closeSidebar()
}

function onMediaChange(event: MediaQueryListEvent): void {
  narrow.value = event.matches
  if (event.matches) sideCollapsed.value = true
}

onMounted(() => {
  mediaQuery?.addEventListener('change', onMediaChange)
  window.addEventListener('keydown', onKeydown)
  void loadSidebar()
})

onBeforeUnmount(() => {
  mediaQuery?.removeEventListener('change', onMediaChange)
  window.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <div class="app-shell" :class="{ 'side-collapsed': sideCollapsed }">
    <aside id="app-sidebar" class="sidebar">
      <div class="side-head">
        <h1>CTF Harness</h1>
        <button
          ref="closeRef"
          type="button"
          class="icon-btn side-close"
          aria-label="关闭侧栏"
          data-testid="close-sidebar"
          @click="closeSidebar"
        >
          <svg viewBox="0 0 20 20" aria-hidden="true" focusable="false">
            <path
              d="M5 5l10 10M15 5L5 15"
              fill="none"
              stroke="currentColor"
              stroke-width="1.6"
              stroke-linecap="round"
            />
          </svg>
        </button>
      </div>

      <nav class="side-nav" aria-label="主导航">
        <div v-for="group in navGroups" :key="group.title" class="side-nav-group">
          <p class="side-section-title">{{ group.title }}</p>
          <template v-for="item in group.items" :key="item.label">
            <RouterLink v-slot="{ href, navigate }" :to="item.to" custom>
              <a
                :href="href"
                :class="{ 'is-active': item.active }"
                :aria-current="item.active ? 'page' : undefined"
                @click="onNavClick($event, navigate)"
              >
                {{ item.label }}
              </a>
            </RouterLink>
          </template>
        </div>
      </nav>

      <div class="side-section">
        <p class="side-section-title">工作空间</p>
        <ul class="side-list">
          <li v-if="workspaceError" class="side-error" role="status">加载失败：{{ workspaceError }}</li>
          <li v-else-if="!workspaces.length" class="muted">暂无工作空间</li>
          <li v-for="workspace in workspaces" :key="workspace.workspace_id">
            <b :title="workspace.workspace_id">{{ workspace.workspace_id }}</b>
            <span class="side-count"> · {{ workspace.run_count }} runs</span>
          </li>
        </ul>
      </div>

      <div class="side-section">
        <p class="side-section-title">最近运行</p>
        <ul class="side-list">
          <li v-if="runsError" class="side-error" role="status">加载失败：{{ runsError }}</li>
          <li v-else-if="!runs.length" class="muted">暂无运行</li>
          <li v-for="run in runs" :key="run.run_id">
            <RouterLink
              :to="`/runs/${encodeURIComponent(run.run_id)}`"
              :title="run.run_id"
              @click="narrow && closeSidebar()"
            >
              <b>{{ shortId(run.run_id) }}</b>
            </RouterLink>
            <span class="side-count"> · {{ run.status }}</span>
          </li>
        </ul>
      </div>

      <footer class="side-foot">
        <div class="density-group" role="radiogroup" aria-label="界面密度">
          <span class="side-section-title">界面密度</span>
          <label class="density-opt">
            <input
              type="radio"
              name="density"
              value="comfortable"
              :checked="density === 'comfortable'"
              @change="setDensity('comfortable')"
            />
            <span>舒适</span>
          </label>
          <label class="density-opt">
            <input
              type="radio"
              name="density"
              value="compact"
              :checked="density === 'compact'"
              @change="setDensity('compact')"
            />
            <span>紧凑</span>
          </label>
        </div>
      </footer>
    </aside>

    <div
      v-if="narrow && !sideCollapsed"
      class="side-backdrop"
      data-testid="side-backdrop"
      @click="closeSidebar"
    ></div>

    <main class="main-area">
      <div class="app-bar">
        <button
          ref="toggleRef"
          type="button"
          class="icon-btn"
          data-testid="toggle-sidebar"
          :aria-expanded="!sideCollapsed"
          aria-controls="app-sidebar"
          :aria-label="sideCollapsed ? '展开侧栏' : '收起侧栏'"
          @click="toggleSidebar"
        >
          <svg viewBox="0 0 20 20" aria-hidden="true" focusable="false">
            <path
              d="M3 5h14M3 10h14M3 15h14"
              fill="none"
              stroke="currentColor"
              stroke-width="1.6"
              stroke-linecap="round"
            />
          </svg>
        </button>
      </div>
      <RouterView />
    </main>
  </div>
</template>

<style scoped>
.app-bar {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-2) var(--page-pad-x) 0;
}

.icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: var(--control-h);
  height: var(--control-h);
  padding: 0;
  color: var(--muted);
}

.icon-btn:hover:not(:disabled) {
  color: var(--text);
}

.icon-btn svg {
  width: 18px;
  height: 18px;
}

.side-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-2);
}

.side-head h1 {
  margin: var(--sp-1) var(--sp-2) var(--sp-4);
}

.side-close {
  display: none;
}

.side-nav-group + .side-nav-group {
  margin-top: var(--sp-4);
}

.side-nav-group .side-section-title {
  margin-top: 0;
}

.side-error {
  color: var(--red);
  font-size: var(--fs-helper);
  white-space: normal;
}

.side-foot {
  margin-top: var(--sp-5);
  padding-top: var(--sp-3);
  border-top: 1px solid var(--border-subtle);
}

.density-group {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  flex-wrap: wrap;
  border: 0;
  margin: 0;
  padding: 0;
}

.density-group .side-section-title {
  margin: 0;
}

.density-opt {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-1);
  font-size: var(--fs-helper);
  color: var(--muted);
  cursor: pointer;
}

.side-backdrop {
  position: absolute;
  inset: 0;
  background: var(--overlay);
  z-index: 35;
}

@media (max-width: 860px) {
  .side-close {
    display: inline-flex;
  }
}
</style>
