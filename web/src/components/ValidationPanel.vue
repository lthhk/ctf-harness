<script lang="ts">
/**
 * The verdict vocabulary shared by the header and the validation panel.
 *
 * Two facts are kept apart on purpose: the shape of a candidate (格式) and the
 * independent verdict (独立验收). Only the independent verdict can turn a
 * candidate into a solved task, so a format match is never rendered as a
 * success.
 *
 * The helpers live in the plain script block so that RunHeader can share the
 * exact same chips instead of re-implementing the mapping.
 */
import type { RunCandidate } from '../api/client'

export type VerdictDimension = 'format' | 'independent'

export interface VerdictChip {
  /** Which fact this chip reports. */
  dimension: VerdictDimension
  /** The visible dimension label. */
  label: string
  /** The status handed to StatusTag. */
  status: string
  kind: 'verification' | 'generic'
  /** The raw backend value, kept visible for precision. */
  raw: string
  /** The tooltip that spells the meaning out. */
  title: string
}

const DIMENSION_LABELS: Record<VerdictDimension, string> = {
  format: '格式',
  independent: '独立验收',
}

/** Map any backend verdict onto the canonical verification vocabulary. */
export function canonicalVerdict(raw: string | null | undefined): string {
  const value = (raw ?? '').trim().toUpperCase()
  switch (value) {
    case 'VERIFIED':
    case 'ACCEPTED':
      return 'VERIFIED'
    case 'FORMAT_VALID':
    case 'VALID':
      return 'FORMAT_VALID'
    case 'REJECTED':
    case 'INVALID':
      return 'REJECTED'
    case 'UNAVAILABLE':
      return 'UNAVAILABLE'
    case 'ERROR':
      return 'ERROR'
    case 'NOT_CHECKED':
    case 'PENDING':
    case 'UNKNOWN':
      return 'NOT_CHECKED'
    default:
      return value || 'NOT_CHECKED'
  }
}

/** The shape verdict of a candidate: a match is not a solution. */
export function formatVerdictStatus(candidate: RunCandidate | null): string {
  const value = (candidate?.format_verdict ?? '').trim().toLowerCase()
  if (value === 'valid') return 'FORMAT_VALID'
  if (value === 'invalid') return 'REJECTED'
  return 'NOT_CHECKED'
}

/** The independent verdict of a candidate. */
export function independentVerdictStatus(candidate: RunCandidate | null): string {
  const value = (candidate?.independent_verdict ?? '').trim().toLowerCase()
  switch (value) {
    case 'accepted':
      return 'VERIFIED'
    case 'rejected':
      return 'REJECTED'
    case 'error':
      return 'ERROR'
    case 'unavailable':
      return 'UNAVAILABLE'
    default:
      return 'NOT_CHECKED'
  }
}

/** The two chips of one candidate, in a fixed order. */
export function candidateVerdictChips(candidate: RunCandidate | null): VerdictChip[] {
  return [
    {
      dimension: 'format',
      label: DIMENSION_LABELS.format,
      status: formatVerdictStatus(candidate),
      kind: 'verification',
      raw: (candidate?.format_verdict ?? '').trim(),
      title: '仅表示候选形状匹配，不等于任务已解出',
    },
    {
      dimension: 'independent',
      label: DIMENSION_LABELS.independent,
      status: independentVerdictStatus(candidate),
      kind: 'verification',
      raw: (candidate?.independent_verdict ?? '').trim(),
      title: '独立验收结论，只有它能把候选变成已解出的任务',
    },
  ]
}

/** A chip built from a recorded validation row. */
export function verdictChip(dimension: VerdictDimension, raw: string | null | undefined): VerdictChip {
  return {
    dimension,
    label: DIMENSION_LABELS[dimension],
    status: canonicalVerdict(raw),
    kind: 'verification',
    raw: (raw ?? '').trim(),
    title: '验收记录结论',
  }
}

/** Which fact a validation row of this kind reports. */
export function dimensionOfKind(kind: string | null | undefined): VerdictDimension {
  const value = (kind ?? '').trim().toLowerCase()
  if (value.includes('format') || value.includes('shape')) return 'format'
  return 'independent'
}

/** The plain wording of a canonical verdict. */
export function verdictSummary(status: string): string {
  switch (status) {
    case 'VERIFIED':
      return '独立验收通过'
    case 'FORMAT_VALID':
      return '仅格式匹配'
    case 'REJECTED':
      return '已拒绝'
    case 'UNAVAILABLE':
      return '无验证器'
    case 'ERROR':
      return '验收出错'
    default:
      return '未验证'
  }
}
</script>

<script setup lang="ts">
import { computed } from 'vue'
import EmptyState from './EmptyState.vue'
import StatusTag from './StatusTag.vue'
import type { Validation } from '../api/client'

const props = withDefaults(
  defineProps<{
    validations: Validation[]
    /** The run's candidates; they are shown even without any validation row. */
    candidates?: RunCandidate[]
  }>(),
  { candidates: () => [] },
)

/** Rows without a candidate hash cannot be attached to a candidate. */
const UNKNOWN_KEY = 'unknown-candidate'

interface CandidateGroup {
  key: string
  hash: string
  candidate: RunCandidate | null
  rows: Validation[]
  firstSeen: string | null
  chips: VerdictChip[]
  summary: string
  validatorRef: string
  validatorVersion: string
}

const groups = computed<CandidateGroup[]>(() => {
  const rows = props.validations ?? []
  const candidates = props.candidates ?? []

  const rowsByKey = new Map<string, Validation[]>()
  for (const row of rows) {
    const key = (row.candidate_hash || '').trim() || UNKNOWN_KEY
    const bucket = rowsByKey.get(key)
    if (bucket) bucket.push(row)
    else rowsByKey.set(key, [row])
  }

  const candidateByKey = new Map<string, RunCandidate>()
  const keys: string[] = []
  for (const candidate of candidates) {
    const key = (candidate.candidate_hash || '').trim() || UNKNOWN_KEY
    if (!candidateByKey.has(key)) {
      candidateByKey.set(key, candidate)
      keys.push(key)
    }
  }
  for (const key of rowsByKey.keys()) {
    if (!keys.includes(key)) keys.push(key)
  }

  return keys.map((key) => {
    const candidate = candidateByKey.get(key) ?? null
    const groupRows = [...(rowsByKey.get(key) ?? [])].sort((a, b) =>
      (a.created_at || '').localeCompare(b.created_at || ''),
    )

    // The newest row of each kind decides the dimension it belongs to.
    const latest = new Map<VerdictDimension, Validation>()
    for (const row of groupRows) latest.set(dimensionOfKind(row.kind), row)

    const chips = candidateVerdictChips(candidate).map((chip) => {
      const row = latest.get(chip.dimension)
      return row ? verdictChip(chip.dimension, row.verdict) : chip
    })

    const independent = chips.find((chip) => chip.dimension === 'independent')?.status ?? 'NOT_CHECKED'
    const format = chips.find((chip) => chip.dimension === 'format')?.status ?? 'NOT_CHECKED'

    let summary: string
    if (independent === 'VERIFIED') summary = '已通过独立验收'
    else if (independent === 'REJECTED') summary = '独立验收已拒绝'
    else if (independent === 'ERROR') summary = '验收出错'
    else if (independent === 'UNAVAILABLE') summary = '无独立裁判，仅记录形状结果'
    else if (format === 'FORMAT_VALID') summary = '仅格式匹配，未通过独立验收'
    else summary = '尚未独立验收'

    const validatorRef = [...groupRows].reverse().find((row) => row.validator_ref)?.validator_ref ?? ''
    const validatorVersion =
      [...groupRows].reverse().find((row) => row.validator_version)?.validator_version ?? ''

    return {
      key,
      hash: (candidate?.candidate_hash || groupRows[0]?.candidate_hash || '').trim(),
      candidate,
      rows: groupRows,
      firstSeen: groupRows[0]?.created_at || null,
      chips,
      summary,
      validatorRef,
      validatorVersion,
    }
  })
})

function shortHash(hash: string): string {
  if (!hash) return '—'
  const value = hash.startsWith('sha256:') ? hash.slice(7) : hash
  return value.length > 16 ? `${value.slice(0, 16)}…` : value
}

function kindLabel(kind: string): string {
  switch ((kind || '').toLowerCase()) {
    case 'independent':
      return '独立验收'
    case 'format':
      return '格式校验'
    case 'unavailable':
    case 'none':
      return '无可用验证器'
    default:
      return kind || '未知类型'
  }
}

function timeText(value: string | null): string {
  if (!value) return '—'
  const stamp = Date.parse(value)
  if (Number.isNaN(stamp)) return value
  return new Date(stamp).toLocaleString()
}
</script>

<template>
  <details class="collapse" data-testid="validation-panel">
    <summary>
      验收记录（{{ validations.length }} 条 · {{ groups.length }} 个候选）
    </summary>
    <div class="collapse-body stack">
      <EmptyState
        v-if="!groups.length"
        title="暂无验收记录"
        hint="该运行还没有产生任何独立验收或格式校验记录，也没有登记候选。"
        testid="validation-empty"
      />
      <div v-else class="stack" data-testid="validation-candidates">
        <div
          v-for="group in groups"
          :key="group.key"
          class="candidate-row stack"
          data-testid="candidate-verdict-row"
          :data-candidate-hash="group.hash || group.key"
        >
          <div class="row">
            <b class="mono" :title="group.hash">{{ shortHash(group.hash) }}</b>
            <span v-if="group.candidate?.candidate_id" class="mono small muted">
              {{ group.candidate.candidate_id }}
            </span>
            <span v-if="group.candidate?.origin" class="small muted">
              来源 {{ group.candidate.origin }}
            </span>
            <span class="small muted">首次出现 {{ timeText(group.firstSeen) }}</span>
            <span v-if="group.candidate?.first_seen_attempt_id" class="small muted mono">
              首次见 {{ group.candidate.first_seen_attempt_id }}
            </span>
          </div>

          <div class="row">
            <span v-for="chip in group.chips" :key="chip.dimension" class="row verdict-chip">
              <span class="small muted">{{ chip.label }}</span>
              <StatusTag :status="chip.status" :kind="chip.kind" :title="chip.title" />
              <span v-if="chip.raw" class="mono small muted">{{ chip.raw }}</span>
            </span>
          </div>

          <div class="row small">
            <span class="muted">{{ group.summary }}</span>
            <span class="muted">验证器 {{ group.validatorRef || '—' }}</span>
            <span v-if="group.validatorVersion" class="mono muted">{{ group.validatorVersion }}</span>
          </div>

          <div v-if="group.rows.length" class="stack" data-testid="validation-list">
            <div class="small muted">检查历史</div>
            <div v-for="row in group.rows" :key="row.validation_id" class="row history-row">
              <span class="mono small muted">{{ timeText(row.created_at) }}</span>
              <span class="small">{{ kindLabel(row.kind) }}</span>
              <StatusTag :status="row.verdict" kind="verification" />
              <span class="mono small muted">{{ row.validator_ref || '—' }}</span>
              <span v-if="row.validator_version" class="mono small muted">{{ row.validator_version }}</span>
              <span v-if="row.trace" class="small muted">trace {{ row.trace }}</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  </details>
</template>

<style scoped>
.candidate-row {
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  padding: 8px;
}

.verdict-chip {
  gap: 4px;
}

.history-row {
  gap: 8px;
  border-top: 1px solid var(--line);
  padding-top: 4px;
}
</style>
