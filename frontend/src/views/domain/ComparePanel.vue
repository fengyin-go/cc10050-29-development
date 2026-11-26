<template>
  <div class="domain-stack" data-testid="compare-workspace">
    <article
      v-for="row in rows"
      :key="String(row.id)"
      class="domain-card"
      :data-testid="`compare-card-${row.id}`"
    >
      <header class="domain-card-head">
        <div class="domain-title-line">
          <strong>#{{ row.id }} {{ row.比价批次 }}</strong>
          <span class="muted">{{ row.商品标识 }}</span>
          <span v-if="row.归一规格" class="scope-chip">{{ row.归一规格 }}</span>
          <span class="tag" :class="statusTone(row.status)">{{ row.status }}</span>
          <span v-if="row.claim_status" class="tag" :class="row.claim_status === '已领用' ? 'tag-ok' : 'tag-danger'">
            {{ row.claim_status }}
          </span>
        </div>
        <div class="domain-head-actions">
          <button class="btn" type="button" :data-testid="`claim-${row.id}`" @click="emit('action', '领用基线', row)">
            领用已确认基线
          </button>
          <button class="btn primary" type="button" :data-testid="`run-${row.id}`" @click="emit('action', '开始计算', row)">
            开始计算
          </button>
          <button class="btn ghost" type="button" :data-testid="`check-toggle-${row.id}`" @click="emit('toggle', Number(row.id))">
            基线依据核对
          </button>
        </div>
      </header>

      <p
        class="hint-line"
        :class="row.baseline_usable === false || row.status === '计算失败' ? 'tone-warn' : row.baseline_usable ? 'tone-ok' : 'tone-muted'"
        :data-testid="`compare-hint-${row.id}`"
      >
        <span class="hint-label">结果解释：</span>
        <span>{{ row.explanation || row.结果说明 || '尚未核对基线；比价只能使用已经核对签发确认的基线。' }}</span>
      </p>
      <p v-if="adopted(row).length" class="adopted-line">
        本轮基线依据样本身份：
        <span v-for="identity in adopted(row)" :key="identity" class="identity-chip">{{ identity }}</span>
      </p>

      <section v-if="activeId === Number(row.id)" class="review-body" :data-testid="`compare-check-panel-${row.id}`">
        <div v-if="loading" class="muted">正在从页面样本库复核基线依据…</div>
        <p v-else-if="error" class="error-text">{{ error }}</p>
        <template v-else-if="check">
          <p>
            <span class="tag" :class="check.usable ? 'tag-ok' : 'tag-danger'" data-testid="baseline-usable">
              {{ check.usable ? '基线可用' : '基线不可用 / 未确认' }}
            </span>
            <strong v-if="check.baseline_id">基线 #{{ check.baseline_id }}</strong>
            <span v-if="check.basis_no" class="muted">价格依据单 {{ check.basis_no }}</span>
          </p>
          <p class="basis-explain" data-testid="check-explanation">{{ check.explanation }}</p>
          <table class="mini-table" data-testid="sample-recheck-table">
            <thead><tr><th>依据样本</th><th>复核结果</th><th>说明</th></tr></thead>
            <tbody>
              <tr v-for="item in checks" :key="String(item.identity)" :data-testid="`recheck-${item.identity}`">
                <td class="identity-cell">{{ item.identity }}</td>
                <td>
                  <span class="tag" :class="item.ok ? 'tag-ok' : 'tag-danger'">{{ item.ok ? '仍有效' : '失效' }}</span>
                </td>
                <td>{{ item.reason }}</td>
              </tr>
              <tr v-if="!checks.length"><td colspan="3" class="muted">暂无依据样本复核记录（基线可能尚未签发）</td></tr>
            </tbody>
          </table>
        </template>
      </section>
    </article>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import { fetchCompareCheck } from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

type BaselineCheck = {
  usable: boolean
  explanation: string
  baseline_id?: number | null
  basis_no?: string | null
  adopted_identities?: string[]
  sample_check?: { checks?: Record<string, unknown>[] }
}

const props = defineProps<{
  rows: EntryRow[]
  activeId: number | null
  nonce: number
}>()

const emit = defineEmits<{
  (e: 'toggle', id: number): void
  (e: 'action', action: string, row: EntryRow): void
}>()

const check = ref<BaselineCheck | null>(null)
const loading = ref(false)
const error = ref('')

const checks = computed<Record<string, unknown>[]>(() => check.value?.sample_check?.checks ?? [])

async function load() {
  if (props.activeId == null) return
  loading.value = true
  error.value = ''
  try {
    const payload = await fetchCompareCheck(props.activeId)
    check.value = payload.check as BaselineCheck
  } catch (e) {
    error.value = e instanceof Error ? e.message : '基线核对读取失败'
  } finally {
    loading.value = false
  }
}

watch(() => [props.activeId, props.nonce] as const, () => void load(), { immediate: true })

function adopted(row: EntryRow): string[] {
  const list = row.adopted_identities
  return Array.isArray(list) ? (list as string[]) : []
}

function statusTone(status: unknown): string {
  if (status === '已计算') return 'tag-ok'
  if (status === '计算失败') return 'tag-danger'
  return 'tag-warn'
}
</script>
