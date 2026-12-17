<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, newRequestId } from '../api/client'
import type { EvaluationBatch, EvaluationComparison, EvaluationDetail, Task } from '../api/client'
import EmptyState from '../components/EmptyState.vue'
import StatusTag from '../components/StatusTag.vue'

const route = useRoute()

const batches = ref<EvaluationBatch[]>([])
const tasks = ref<Task[]>([])
const loading = ref(false)
const error = ref('')
const creating = ref(false)
const created = ref<string>('')

const datasetVersion = ref('')
const taskIds = ref('')
const repeats = ref(1)
const modelProfile = ref('')
const budgetProfile = ref('')

/** Batch detail. */
const detail = ref<EvaluationDetail | null>(null)
const detailLoading = ref(false)
const detailError = ref('')

/** Comparison. */
const compareIds = ref<string[]>([])
const comparison = ref<EvaluationComparison | null>(null)
const compareLoading = ref(false)
const compareError = ref('')

/** The plan as the operator stated it: unique tasks × positive repeats. */
const planTaskIds = computed(() =>
  Array.from(
    new Set(
      taskIds.value
        .split(/[,\s]+/)
        .map((value) => value.trim())
        .filter(Boolean),
    ),
  ),
)

const planProblems = computed(() => {
  const problems: string[] = []
  if (!planTaskIds.value.length) problems.push('至少选择一个任务')
  const value = Number(repeats.value)
  if (!Number.isInteger(value) || value < 1) problems.push('重复次数必须是正整数')
  const known = new Set(tasks.value.map((task) => task.task_id))
  const unknown = planTaskIds.value.filter((id) => known.size && !known.has(id))
  if (unknown.length) problems.push(`任务不存在：${unknown.join('、')}`)
  return problems
})

const plannedSlots = computed(() => planTaskIds.value.length * Math.max(0, Number(repeats.value) || 0))

/** The name of a task, so the reader does not have to look up ids. */
function taskName(taskId: string | null | undefined): string {
  if (!taskId) return '—'
  const task = tasks.value.find((item) => item.task_id === taskId)
  return task?.title || task?.challenge_id || taskId
}

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const [batchList, taskList] = await Promise.all([api.getEvaluations(), api.getTasks()])
    batches.value = batchList ?? []
    tasks.value = taskList ?? []
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
    batches.value = []
    tasks.value = []
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  const fromTasks = route.query.task_ids
  if (typeof fromTasks === 'string' && fromTasks) taskIds.value = fromTasks
  await load()
})

watch(
  () => route.query.task_ids,
  (value) => {
    if (typeof value === 'string' && value) taskIds.value = value
  },
)

async function createBatch(): Promise<void> {
  if (planProblems.value.length) return
  creating.value = true
  error.value = ''
  created.value = ''
  try {
    const batch = await api.createEvaluation({
      dataset_version: datasetVersion.value.trim() || 'unknown',
      config: { request_id: newRequestId('eval') },
      task_ids: planTaskIds.value,
      repeats: Number(repeats.value),
      model_profile: modelProfile.value.trim() || null,
      budget_profile: budgetProfile.value.trim() || null,
    })
    created.value = batch.batch_id
    await load()
    await openDetail(batch.batch_id)
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    creating.value = false
  }
}

async function openDetail(batchId: string): Promise<void> {
  detailLoading.value = true
  detailError.value = ''
  detail.value = null
  try {
    detail.value = await api.getEvaluation(batchId)
  } catch (err) {
    detailError.value = err instanceof Error ? err.message : String(err)
  } finally {
    detailLoading.value = false
  }
}

function toggleCompare(batchId: string): void {
  const index = compareIds.value.indexOf(batchId)
  if (index >= 0) compareIds.value.splice(index, 1)
  else compareIds.value.push(batchId)
}

async function runComparison(): Promise<void> {
  if (compareIds.value.length < 1) return
  compareLoading.value = true
  compareError.value = ''
  comparison.value = null
  try {
    comparison.value = await api.compareEvaluations(compareIds.value)
  } catch (err) {
    compareError.value = err instanceof Error ? err.message : String(err)
  } finally {
    compareLoading.value = false
  }
}

/** A rate is shown with its denominator; a missing metric stays missing. */
function rate(value: unknown): string {
  if (value === null || value === undefined) return '未知'
  const number = Number(value)
  if (!Number.isFinite(number)) return '未知'
  return `${(number * 100).toFixed(1)}%`
}

function metric(metrics: Record<string, unknown> | undefined, key: string): string {
  return rate(metrics ? metrics[key] : null)
}
</script>

<template>
  <div class="page" data-testid="evaluation-page">
    <div class="page-head">
      <h2>评测中心</h2>
      <span class="sub">创建计划、查看批次、比较批次</span>
    </div>

    <p v-if="error" class="error" data-testid="eval-error">{{ error }}</p>

    <div class="stack">
      <!-- 1. 创建计划 -->
      <section class="panel">
        <div class="panel-head">
          <h3>创建计划</h3>
          <span class="muted small">去重任务数 × 重复次数</span>
        </div>
        <div class="panel-body stack">
          <div class="row">
            <label class="field">
              <span>数据集版本</span>
              <input v-model="datasetVersion" placeholder="dataset_version" data-testid="eval-dataset-version" />
            </label>
            <label class="field grow-field">
              <span>任务 ID（逗号或空格分隔）</span>
              <input v-model="taskIds" class="grow" placeholder="task_ids" data-testid="eval-task-ids" />
            </label>
            <label class="field">
              <span>重复次数</span>
              <input v-model.number="repeats" type="number" min="1" style="width: 90px" data-testid="eval-repeats" />
            </label>
            <label class="field">
              <span>模型配置</span>
              <input v-model="modelProfile" placeholder="model_profile" data-testid="eval-model-profile" />
            </label>
            <label class="field">
              <span>预算配置</span>
              <input v-model="budgetProfile" placeholder="budget_profile" data-testid="eval-budget-profile" />
            </label>
          </div>

          <p class="muted small" data-testid="eval-plan-summary">
            去重任务 {{ planTaskIds.length }} 个 × 重复 {{ Number(repeats) || 0 }} 次 = 计划 {{ plannedSlots }} 个槽位
          </p>

          <ul v-if="planProblems.length" class="plan-problems" data-testid="eval-plan-problems">
            <li v-for="problem in planProblems" :key="problem">{{ problem }}</li>
          </ul>

          <div class="row">
            <button
              type="button"
              class="primary"
              :disabled="creating || planProblems.length > 0"
              data-testid="eval-create"
              @click="createBatch"
            >
              创建批次
            </button>
            <span v-if="created" class="muted small" data-testid="eval-created">
              已创建批次 {{ created }}
            </span>
          </div>
        </div>
      </section>

      <!-- 2. 批次详情 -->
      <section class="panel">
        <div class="panel-head">
          <h3>批次</h3>
          <span class="muted small">{{ batches.length }} 个</span>
        </div>
        <div class="panel-body tight">
          <EmptyState
            v-if="loading"
            title="正在读取批次…"
            hint=""
            testid="evaluations-loading"
          />
          <EmptyState
            v-else-if="!batches.length"
            title="暂无评测批次"
            hint="还没有创建过实验批次。"
            testid="evaluations-empty"
          />
          <table v-else class="grid" data-testid="evaluations-list">
            <thead>
              <tr>
                <th>比较</th>
                <th>批次</th>
                <th>数据集</th>
                <th>配置摘要</th>
                <th>状态</th>
                <th>成员运行</th>
                <th>创建时间</th>
                <th>完成时间</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="batch in batches" :key="batch.batch_id">
                <td>
                  <input
                    type="checkbox"
                    :checked="compareIds.includes(batch.batch_id)"
                    :data-batch="batch.batch_id"
                    data-testid="eval-compare-select"
                    :aria-label="`选择批次 ${batch.batch_id} 进行比较`"
                    @change="toggleCompare(batch.batch_id)"
                  />
                </td>
                <td class="mono">{{ batch.batch_id }}</td>
                <td class="mono">{{ batch.dataset_version || '—' }}</td>
                <td class="mono muted">{{ (batch.frozen_config_digest || '').slice(0, 16) || '—' }}</td>
                <td><StatusTag :status="batch.status || 'UNKNOWN'" kind="run" /></td>
                <td class="num">{{ batch.member_run_ids?.length ?? 0 }}</td>
                <td class="mono muted">{{ batch.created_at || '—' }}</td>
                <td class="mono muted">{{ batch.finished_at || '—' }}</td>
                <td>
                  <button type="button" :data-batch="batch.batch_id" data-testid="eval-open-detail" @click="openDetail(batch.batch_id)">
                    详情
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section v-if="detail || detailLoading || detailError" class="panel">
        <div class="panel-head">
          <h3>批次详情</h3>
          <span class="grow"></span>
          <span v-if="detail" class="muted small" data-testid="eval-detail-plan">
            计划 {{ detail.plan.planned_slots }} · 已启动 {{ detail.plan.started }} ·
            未启动 {{ detail.plan.not_started }} · 启动失败 {{ detail.plan.failed }}
          </span>
        </div>
        <div class="panel-body tight">
          <div v-if="detailLoading" class="muted" data-testid="eval-detail-loading">读取批次详情…</div>
          <p v-else-if="detailError" class="error" data-testid="eval-detail-error">{{ detailError }}</p>
          <template v-else-if="detail">
            <table class="grid" data-testid="eval-detail-slots">
              <thead>
                <tr>
                  <th>槽位</th>
                  <th>任务</th>
                  <th>运行</th>
                  <th>槽位状态</th>
                  <th>运行终态</th>
                  <th>验收</th>
                  <th>失败原因</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="slot in detail.slots" :key="slot.slot_id">
                  <td class="mono">{{ slot.slot_id }}</td>
                  <td :title="slot.task_id ?? ''">{{ taskName(slot.task_id) }}</td>
                  <td class="mono">
                    <RouterLink v-if="slot.run_id" :to="`/runs/${encodeURIComponent(slot.run_id)}`">
                      {{ slot.run_id }}
                    </RouterLink>
                    <span v-else class="muted">未启动</span>
                  </td>
                  <td class="muted">{{ slot.slot_status }}</td>
                  <td>
                    <StatusTag v-if="slot.status" :status="slot.status" kind="run" />
                    <span v-else class="muted">—</span>
                  </td>
                  <td>
                    <StatusTag
                      v-if="slot.verification_status"
                      :status="slot.verification_status"
                      kind="verification"
                    />
                    <span v-else class="muted">—</span>
                  </td>
                  <td class="muted small">{{ slot.error_reason || '—' }}</td>
                </tr>
              </tbody>
            </table>
            <div class="panel-body">
              <h4 class="section-title">指标</h4>
              <table class="grid" data-testid="eval-detail-metrics">
                <tbody>
                  <tr>
                    <th>指标版本</th>
                    <td class="mono">{{ detail.metrics_schema_version || '未知' }}</td>
                  </tr>
                  <tr>
                    <th>任务达成率</th>
                    <td>
                      {{ metric(detail.metrics as Record<string, unknown>, 'task_success_rate') }}
                      <span class="muted small">
                        （{{ detail.metrics?.planned_runs ?? '未知' }} 个计划）
                      </span>
                    </td>
                  </tr>
                  <tr>
                    <th>条件正确率</th>
                    <td>{{ metric(detail.metrics as Record<string, unknown>, 'conditional_accuracy') }}</td>
                  </tr>
                  <tr>
                    <th>独立验收覆盖率</th>
                    <td>{{ metric(detail.metrics as Record<string, unknown>, 'independent_verdict_coverage') }}</td>
                  </tr>
                  <tr>
                    <th>结构化输出合规率</th>
                    <td>{{ metric(detail.metrics as Record<string, unknown>, 'structured_output_compliance') }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </template>
        </div>
      </section>

      <!-- 3. 实验比较 -->
      <section class="panel">
        <div class="panel-head">
          <h3>实验比较</h3>
          <span class="muted small">已选 {{ compareIds.length }} 个批次</span>
        </div>
        <div class="panel-body stack">
          <div class="row">
            <button
              type="button"
              :disabled="compareLoading || !compareIds.length"
              data-testid="eval-compare-run"
              @click="runComparison"
            >
              比较所选批次
            </button>
            <span class="muted small">基线为第一个选中的批次；不可直接比较时会说明原因。</span>
          </div>

          <p v-if="compareError" class="error" data-testid="eval-compare-error">{{ compareError }}</p>
          <div v-else-if="compareLoading" class="muted" data-testid="eval-compare-loading">比较中…</div>

          <template v-if="comparison">
            <p
              :class="comparison.comparable ? 'notice' : 'warn-banner'"
              data-testid="eval-compare-comparable"
            >
              {{ comparison.comparable ? '这些批次可以直接比较。' : '这些批次不能直接比较。' }}
            </p>
            <ul v-if="comparison.reasons.length" class="plan-problems" data-testid="eval-compare-reasons">
              <li v-for="reason in comparison.reasons" :key="reason">{{ reason }}</li>
            </ul>

            <table class="grid" data-testid="eval-compare-table">
              <thead>
                <tr>
                  <th>批次</th>
                  <th>数据集</th>
                  <th>任务达成率</th>
                  <th>条件正确率</th>
                  <th>独立验收覆盖率</th>
                  <th>计划 / 已启动</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in comparison.batches" :key="row.batch_id">
                  <td class="mono">{{ row.batch_id }}</td>
                  <td class="mono">{{ row.dataset_version }}</td>
                  <td>{{ rate(row.metrics.task_success_rate) }}</td>
                  <td>{{ rate(row.metrics.conditional_accuracy) }}</td>
                  <td>{{ rate(row.metrics.independent_verdict_coverage) }}</td>
                  <td class="num">{{ row.plan.planned_slots }} / {{ row.plan.started }}</td>
                </tr>
              </tbody>
            </table>

            <h4 class="section-title">同题比较</h4>
            <table class="grid" data-testid="eval-compare-per-task">
              <thead>
                <tr>
                  <th>任务</th>
                  <th v-for="batchId in compareIds" :key="batchId" class="mono">{{ batchId }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in comparison.per_task" :key="row.task_id">
                  <td :title="row.task_id || ''">{{ taskName(row.task_id) }}</td>
                  <td v-for="batchId in compareIds" :key="batchId" class="small">
                    <template v-if="row.batches[batchId]">
                      <StatusTag
                        v-if="row.batches[batchId].status"
                        :status="String(row.batches[batchId].status)"
                        kind="run"
                      />
                      <div class="muted">
                        {{ row.batches[batchId].verification_status || '未验证' }}
                      </div>
                    </template>
                    <span v-else class="muted">未运行</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </template>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.error {
  margin: 0;
  color: var(--red);
}

.notice {
  margin: 0;
  color: var(--green);
}

.warn-banner {
  margin: 0;
  color: var(--amber);
}

.plan-problems {
  margin: 0;
  padding-left: 18px;
  color: var(--amber);
  font-size: var(--fs-helper);
}

.field {
  display: inline-flex;
  flex-direction: column;
  gap: 2px;
  font-size: var(--fs-helper);
  color: var(--text-secondary);
}

.grow-field {
  flex: 1;
}

.section-title {
  margin: 0 0 6px;
  font-size: var(--fs-section);
  color: var(--text-primary);
}
</style>
