<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '../api/client'
import type { ConfigFile, ConfigGroup, SettingsStatus } from '../api/client'
import EmptyState from '../components/EmptyState.vue'
import StatusTag from '../components/StatusTag.vue'

const status = ref<SettingsStatus | null>(null)
const loading = ref(false)
const error = ref('')
/** The defaults a new run uses; they are what this page can change. */
const chosenModel = ref('')
const chosenBudget = ref('')
const saving = ref(false)
const saveMessage = ref('')
const saveError = ref('')
/** The configuration files and the fields the console may change. */
const configFiles = ref<Record<string, ConfigFile>>({})
/** The edited values, keyed by the field's full path. */
const configDraft = ref<Record<string, string>>({})
const configSaving = ref('')
const configMessage = ref('')
const configError = ref('')
/** The time this page was refreshed in the browser — not the server clock. */
const refreshedAt = ref<string>('')
/** How often the page reloads the service status on its own. */
const AUTO_REFRESH_MS = 5000
let autoRefresh: number | null = null

async function load(): Promise<void> {
  // A poll that starts while the previous one is still running would pile up
  // requests; the next tick will pick the values up anyway.
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    status.value = await api.getSettingsStatus()
    refreshedAt.value = new Date().toISOString()
    const overview = await api.getConfigOverview()
    configFiles.value = overview
    for (const file of Object.values(overview)) {
      for (const group of file.groups) {
        for (const field of group.fields) {
          if (configDraft.value[field.path] === undefined) {
            configDraft.value[field.path] = String(field.value)
          }
        }
      }
    }
    // The selectors follow what the service reports, unless the operator has
    // already picked something else in this session.
    if (!chosenModel.value) chosenModel.value = status.value.default_model_profile ?? ''
    if (!chosenBudget.value) chosenBudget.value = status.value.default_budget_profile ?? ''
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
    status.value = null
  } finally {
    loading.value = false
  }
}

/**
 * Save the defaults a new run uses when it names no profile.
 */
async function saveDefaults(): Promise<void> {
  saving.value = true
  saveMessage.value = ''
  saveError.value = ''
  try {
    status.value = await api.setSettingsDefaults({
      model_profile: chosenModel.value,
      budget_profile: chosenBudget.value,
    })
    saveMessage.value = '已保存：新建运行将使用该模型与预算档案'
  } catch (err) {
    saveError.value = err instanceof Error ? err.message : String(err)
  } finally {
    saving.value = false
  }
}

/**
 * The configuration fields of the *selected* profiles only.
 *
 * The whole registry has 59 editable fields; showing them all buries the ones
 * that belong to the profile in use. The model group follows the model selector,
 * the budget group follows the budget selector, and the global fields (they
 * belong to no profile) are always there.
 */
const visibleConfigFiles = computed<Record<string, ConfigFile>>(() => {
  const modelName = chosenModel.value || status.value?.active_model_profile || ''
  const budgetName = chosenBudget.value || status.value?.default_budget_profile || ''
  const out: Record<string, ConfigFile> = {}
  for (const [file, info] of Object.entries(configFiles.value)) {
    const groups = info.groups.filter((group) => {
      if (group.name === 'global') return true
      if (file.endsWith('models.yaml')) return group.name === modelName
      if (file.endsWith('policy.yaml')) return group.name === budgetName
      return false
    })
    if (groups.length) out[file] = { groups }
  }
  return out
})

/**
 * Write the edited fields of one group back to its configuration file.
 */
async function saveConfigGroup(file: string, group: ConfigGroup): Promise<void> {
  configSaving.value = group.name
  configMessage.value = ''
  configError.value = ''
  try {
    for (const field of group.fields) {
      const draft = configDraft.value[field.path]
      if (draft === undefined || draft === String(field.value)) continue
      const value = field.type === 'int' || field.type === 'float' ? Number(draft) : draft
      await api.setConfigValue(file, field.path, value)
      field.value = value
    }
    configMessage.value = `已保存 ${group.label}`
    // The service reads its configuration from disk; reload so the page shows it.
    await load()
  } catch (err) {
    configError.value = err instanceof Error ? err.message : String(err)
  } finally {
    configSaving.value = ''
  }
}

onMounted(() => {
  void load()
  autoRefresh = window.setInterval(() => {
    void load()
  }, AUTO_REFRESH_MS)
})

onBeforeUnmount(() => {
  if (autoRefresh !== null) {
    window.clearInterval(autoRefresh)
    autoRefresh = null
  }
})

/**
 * A configuration that exists is "已配置" — not "已验证". Whether a request
 * actually succeeds is a separate check that this endpoint does not perform.
 */
const configState = computed(() => {
  if (!status.value) return 'UNKNOWN'
  const state = String(status.value.config_state ?? '').toLowerCase()
  if (state === 'configured' || state === 'not_required') return 'CONFIGURED'
  if (state === 'missing') return 'MISSING'
  if (status.value.model_configured) return 'CONFIGURED'
  return 'UNKNOWN'
})
</script>

<template>
  <div class="page" data-testid="settings-page">
    <div class="page-head">
      <h2>系统设置</h2>
      <span class="sub">模型配置、运行环境与服务状态</span>
      <span class="grow"></span>
      <button type="button" data-testid="settings-refresh" @click="load">刷新</button>
      <span class="muted small" data-testid="settings-auto-refresh">
        每 {{ Math.round(AUTO_REFRESH_MS / 1000) }} 秒自动刷新
      </span>
    </div>

    <p v-if="error" class="error" data-testid="settings-error">
      读取失败：{{ error }}
      <button type="button" data-testid="settings-retry" @click="load">重试</button>
    </p>

    <section class="panel" data-testid="config-panel">
      <div class="panel-head">
        <h3>配置文件</h3>
        <span class="muted small">
          只显示当前选择的档案：模型 {{ chosenModel || status?.active_model_profile || '（默认）' }} ·
          预算 {{ chosenBudget || status?.default_budget_profile || '（默认）' }}
        </span>
      </div>
      <div class="panel-body tight">
        <p v-if="configMessage" class="muted small" data-testid="config-message">{{ configMessage }}</p>
        <p v-if="configError" class="error small" data-testid="config-error">{{ configError }}</p>
        <div v-for="(file, fileName) in visibleConfigFiles" :key="fileName" class="config-file">
          <h4 class="config-file-name mono">{{ fileName }}</h4>
          <div v-for="group in file.groups" :key="group.name" class="config-group">
            <div class="row">
              <span class="grow config-group-name">{{ group.label }}</span>
              <button
                type="button"
                :disabled="configSaving === group.name"
                :data-testid="`config-save-${group.name}`"
                @click="saveConfigGroup(fileName, group)"
              >
                {{ configSaving === group.name ? '保存中…' : '保存' }}
              </button>
            </div>
            <div v-for="field in group.fields" :key="field.path" class="row">
              <label class="grow" :for="`cfg-${field.path}`">{{ field.label }}</label>
              <input
                v-if="field.type === 'bool'"
                :id="`cfg-${field.path}`"
                type="checkbox"
                :data-testid="`config-field-${field.path}`"
                :checked="configDraft[field.path] === 'true'"
                @change="configDraft[field.path] = ($event.target as HTMLInputElement).checked ? 'true' : 'false'"
              />
              <input
                v-else
                :id="`cfg-${field.path}`"
                type="text"
                :inputmode="field.type === 'int' || field.type === 'float' ? 'numeric' : 'text'"
                :data-testid="`config-field-${field.path}`"
                :value="configDraft[field.path] ?? ''"
                @input="configDraft[field.path] = ($event.target as HTMLInputElement).value"
              />
              <span class="muted small mono config-path">{{ field.path }}</span>
            </div>
          </div>
        </div>
      </div>
    </section>

    <section v-if="status" class="panel">
      <div class="panel-head">
        <h3>运行默认配置</h3>
        <span class="muted small">新建运行时若未指定档案，就用这里的设置</span>
      </div>
      <div class="panel-body tight">
        <div class="row">
          <label class="grow" for="settings-model-profile">模型档案</label>
          <select id="settings-model-profile" v-model="chosenModel" data-testid="settings-model-profile">
            <option value="">（用 config/models.yaml 的默认）</option>
            <option v-for="m in status.model_profiles ?? []" :key="m.name" :value="m.name">
              {{ m.name }} — {{ m.model_id }}（{{ m.credentials === 'configured' ? '已配置' : m.credentials === 'missing' ? '缺凭据' : m.credentials }} · thinking {{ m.thinking_default ? '开' : '关' }}）
            </option>
          </select>
        </div>
        <div class="row">
          <label class="grow" for="settings-budget-profile">预算档案</label>
          <select id="settings-budget-profile" v-model="chosenBudget" data-testid="settings-budget-profile">
            <option value="">（用 policy.yaml 的默认）</option>
            <option v-for="b in status.budget_profiles ?? []" :key="b.name" :value="b.name">
              {{ b.name }} — Token {{ b.max_tokens }} · 工具 {{ b.max_tool_calls }} · 轮次 {{ b.max_steps }} · 时限 {{ b.max_wall_time_s }}s
            </option>
          </select>
        </div>
        <div class="row">
          <button type="button" data-testid="settings-save-defaults" :disabled="saving" @click="saveDefaults">
            {{ saving ? '保存中…' : '保存' }}
          </button>
          <span v-if="saveMessage" class="muted small" data-testid="settings-save-message">{{ saveMessage }}</span>
          <span v-if="saveError" class="error small" data-testid="settings-save-error">{{ saveError }}</span>
        </div>
        <p class="muted small">
          当前默认：模型 {{ status.default_model_profile || '（未设置）' }} ·
          预算 {{ status.default_budget_profile || '（未设置）' }} ·
          最近一次运行用的是 {{ status.active_model_profile || '—' }}
        </p>
      </div>
    </section>

    <div v-if="loading && !status" class="muted" data-testid="settings-loading">读取服务状态…</div>

    <EmptyState
      v-else-if="!loading && !status"
      title="无法获取服务状态"
      hint="后端没有返回设置状态，请确认 API 服务已启动。"
      testid="settings-empty"
    />

    <section v-else-if="status" class="panel">
      <div class="panel-head">
        <h3>服务状态</h3>
        <span class="row">
          <StatusTag :status="configState" kind="config" />
          <span class="muted small">
            {{ configState === 'CONFIGURED' ? '配置存在（未做连通性检查）' : configState === 'MISSING' ? '未配置模型' : '配置状态未知' }}
          </span>
        </span>
      </div>
      <div class="panel-body tight">
        <table class="grid" data-testid="settings-table">
          <tbody>
            <tr>
              <td>实际模型</td>
              <td data-testid="settings-model">
                {{ status.model_id || '未知' }}
                <span class="muted small">（thinking {{ status.thinking ? 'on' : 'off' }}）</span>
                <span class="muted small" data-testid="settings-live-run">
                  · 最近一次运行 {{ status.live_run_id || '—' }}
                </span>
              </td>
            </tr>
            <tr>
              <td>预算</td>
              <td data-testid="settings-budget">
                Token {{ status.token_limit ?? '未知' }} · 工具 {{ status.tool_call_limit ?? '未知' }} ·
                轮次 {{ status.max_steps ?? '未知' }} · 时限 {{ status.wall_limit_s ?? '未知' }}s
              </td>
            </tr>
            <tr>
              <td>模型请求</td>
              <td data-testid="settings-calls">
                请求 {{ status.model_requests ?? 0 }} · 修复 {{ status.repair_requests ?? 0 }} ·
                重试 {{ status.retried_requests ?? 0 }} · 用量未知 {{ status.unknown_usage_calls ?? 0 }}
              </td>
            </tr>
            <tr>
              <td>批次槽位</td>
              <td data-testid="settings-slots">
                计划 {{ status.planned_slots ?? 0 }} · 失败 {{ status.failed_slots ?? 0 }}
              </td>
            </tr>
            <tr>
              <th>模型已配置</th>
              <td>{{ status.model_configured ? '是' : '否（未配置模型）' }}</td>
            </tr>
            <tr>
              <th>模型后端</th>
              <td class="mono">{{ status.backend || '未知' }}</td>
            </tr>
            <tr>
              <th>执行器后端</th>
              <td class="mono">{{ status.executor_backend || '未知' }}</td>
            </tr>
            <tr>
              <th>运行时隔离</th>
              <td class="mono">{{ status.runtime_isolation || '未知' }}</td>
            </tr>
            <tr>
              <th>数据库</th>
              <td class="mono">{{ status.database || '未知' }}</td>
            </tr>
            <tr>
              <th>测试数据库</th>
              <td class="mono">{{ status.test_database || '未知' }}</td>
            </tr>
            <tr>
              <th>运行数</th>
              <td>{{ status.runs }}</td>
            </tr>
            <tr>
              <th>任务数</th>
              <td>{{ status.tasks }}</td>
            </tr>
            <tr>
              <th>项目标识</th>
              <td class="mono">{{ status.server_time || '未知' }}</td>
            </tr>
            <tr>
              <th>服务时间</th>
              <td class="mono" data-testid="settings-service-time">
                {{ status.service_time || '未提供' }}
              </td>
            </tr>
            <tr>
              <th>本页刷新时间</th>
              <td class="mono" data-testid="settings-refreshed-at">
                {{ refreshedAt || '—' }}（浏览器时间）
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>

<style scoped>
/* The rows of a group fill the panel edge to edge; a little padding keeps
   the field path from touching the frame. */
[data-testid='config-panel'] .panel-body {
  padding: var(--sp-2);
}

.config-file {
  margin-bottom: var(--sp-4);
}

.config-file-name {
  margin: 0 0 var(--sp-2);
  color: var(--muted);
}

.config-group {
  border-top: 1px solid var(--border-subtle);
  padding-top: var(--sp-2);
  margin-bottom: var(--sp-3);
  /* The rows of one group are stacked: without a gap they touch each other
     and the labels of two neighbouring fields read as one line. */
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.config-group-name {
  font-weight: 600;
}

.config-group input[type='text'] {
  min-width: 18rem;
}

/* The path names the field; it has to stay readable even when the row is
   narrow, so it breaks instead of running past the panel. */
.config-path {
  overflow-wrap: anywhere;
  min-width: 0;
}

.config-group .row > label {
  min-width: 0;
}

.error {
  margin: 0 0 8px;
  color: var(--red);
}
</style>
