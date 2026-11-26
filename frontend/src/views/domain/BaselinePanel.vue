<template>
  <div class="domain-stack" data-testid="baseline-workspace">
    <article
      v-for="row in rows"
      :key="String(row.id)"
      class="domain-card"
      :data-testid="`baseline-card-${row.id}`"
    >
      <header class="domain-card-head">
        <div class="domain-title-line">
          <strong>#{{ row.id }} {{ row.商品标识 }}</strong>
          <span class="muted">{{ row.归一规格 }}</span>
          <span v-if="row.站点范围" class="scope-chip">站点范围：{{ row.站点范围 }}</span>
          <span class="tag" :class="statusTone(row.status)">{{ row.status }}</span>
          <span v-if="row.zero_price || row.is_true_zero" class="tag tag-zero" data-testid="zero-tag">真零价</span>
          <span v-else-if="row.confirmed" class="tag tag-ok">已确认签发</span>
        </div>
        <div class="domain-head-actions">
          <button
            class="btn"
            type="button"
            :data-testid="`review-${row.id}`"
            @click="emit('toggle', Number(row.id))"
          >
            {{ activeId === Number(row.id) ? '收起核对面板' : '核对候选报价 / 价格依据单' }}
          </button>
          <button
            class="btn primary"
            type="button"
            :data-testid="`issue-${row.id}`"
            @click="emit('action', '生效基线', row)"
          >
            签发并生效
          </button>
        </div>
      </header>

      <!-- 基线页两种核心提示：真零价 / 暂无可用报价 -->
      <p
        class="hint-line"
        :class="hintTone(row)"
        :data-testid="`baseline-hint-${row.id}`"
      >
        <span class="hint-label">{{ hintTitle(row) }}</span>
        <span>{{ row.hint || '尚未核对候选报价' }}</span>
      </p>
      <p v-if="adopted(row).length" class="adopted-line" :data-testid="`adopted-inline-${row.id}`">
        本轮采用样本身份：
        <span v-for="identity in adopted(row)" :key="identity" class="identity-chip">{{ identity }}</span>
      </p>

      <section v-if="activeId === Number(row.id)" class="review-body" :data-testid="`review-panel-${row.id}`">
        <div v-if="loading" class="muted">正在从页面样本库核对候选报价…</div>
        <p v-else-if="error" class="error-text">{{ error }}</p>

        <template v-else-if="data">
          <div class="review-grid">
            <div class="review-block">
              <h4>同规格候选报价（同商品 · 同归一规格 · 同站点范围）</h4>
              <table class="mini-table" data-testid="candidate-table">
                <thead>
                  <tr>
                    <th>样本身份</th><th>批次/站点</th><th>原始报价条目</th>
                    <th>解析/状态</th><th>资格结论</th><th>是否采用</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="q in data.review?.candidates ?? []"
                    :key="`c-${q.sample_id}-${q.identity}`"
                    :data-testid="`candidate-${q.identity}`"
                    :data-code="q.code"
                  >
                    <td class="identity-cell">{{ q.identity }}</td>
                    <td>{{ q.batch || '—' }}<br /><span class="muted">{{ q.site || '—' }}</span></td>
                    <td><code>{{ q.raw_price === '' ? '（空白）' : q.raw_price }}</code></td>
                    <td>{{ q.code }}<br /><span class="muted">{{ q.status }}</span></td>
                    <td :class="q.eligible ? 'ok-text' : 'warn-text'">{{ q.reason }}</td>
                    <td>
                      <span v-if="q.eligible" class="tag tag-ok">采用</span>
                      <span v-else class="tag tag-muted">不采用</span>
                    </td>
                  </tr>
                  <tr v-if="!(data.review?.candidates ?? []).length">
                    <td colspan="6" class="empty-state">该范围当前没有任何样本（空态，不是 0 元）</td>
                  </tr>
                </tbody>
              </table>

              <h4>范围排除（其他规格/站点的报价，0 元也不能影响本行）</h4>
              <table class="mini-table" data-testid="scope-excluded-table">
                <tbody>
                  <tr
                    v-for="q in data.review?.scope_excluded ?? []"
                    :key="`x-${q.sample_id}-${q.identity}`"
                    :data-testid="`scope-excluded-${q.identity}`"
                  >
                    <td class="identity-cell">{{ q.identity }}</td>
                    <td>{{ q.spec }}</td>
                    <td><code>{{ q.raw_price }}</code></td>
                    <td class="warn-text">{{ q.reason }}</td>
                  </tr>
                  <tr v-if="!(data.review?.scope_excluded ?? []).length">
                    <td class="muted">无范围排除样本</td>
                  </tr>
                </tbody>
              </table>
            </div>

            <div class="review-side">
              <div class="basis-sheet" data-testid="basis-sheet" :data-confirmed="basis?.confirmed ? 'true' : 'false'">
                <h4>价格依据单</h4>
                <template v-if="basis">
                  <p><strong>单号：</strong><span data-testid="basis-no">{{ basis.basis_no }}</span>
                    <span class="tag" :class="basis.confirmed ? 'tag-ok' : 'tag-warn'">
                      {{ basis.confirmed ? '已签发确认' : '草稿·未确认' }}
                    </span>
                  </p>
                  <p><strong>结论类型：</strong>{{ resultLabel(basis.result_code) }}</p>
                  <p><strong>基线价格：</strong>
                    <span data-testid="basis-price">{{ basis.baseline_price_text ?? '无数值' }}</span>
                    <span v-if="basis.is_true_zero" class="tag tag-zero">真零价（原始0元有效）</span>
                  </p>
                  <p><strong>采用样本：</strong>
                    <span data-testid="adopted-list">{{ (basis.adopted_identities ?? []).join('、') || '无' }}</span>
                  </p>
                  <p><strong>本轮核对过的样本身份：</strong>{{ (basis.considered_identities ?? []).join('、') || '无' }}</p>
                  <p class="basis-explain" data-testid="basis-explanation">{{ basis.explanation }}</p>
                </template>
                <p v-else class="muted">尚未生成依据单，请点击“重算基线”或“核对候选报价”。</p>
              </div>

              <div class="round-list" data-testid="round-list">
                <h4>重算轮次（可解释当时为何无数）</h4>
                <ol>
                  <li v-for="r in data.rounds ?? []" :key="Number(r.round)" :data-testid="`round-${r.round}`">
                    <strong>第 {{ r.round }} 轮 · {{ resultLabel(String(r.result_code)) }}</strong>
                    <p>{{ r.message }}</p>
                    <p class="muted">采用：{{ ((r.adopted_identities as string[]) ?? []).join('、') || '无' }}</p>
                  </li>
                  <li v-if="!(data.rounds ?? []).length" class="muted">还没有重算轮次</li>
                </ol>
              </div>

              <form class="backfill-form" data-testid="backfill-form" @submit.prevent="submitBackfill">
                <h4>补录同规格样本（返回重算入口可复核资格）</h4>
                <label><span>样本编号/指纹</span>
                  <input v-model="backfill.identity" :data-testid="`backfill-identity-${row.id}`" placeholder="例如 Z20" />
                </label>
                <label><span>站点（默认沿用基线范围）</span>
                  <input v-model="backfill.site" :data-testid="`backfill-site-${row.id}`" />
                </label>
                <label><span>原始报价（0 是真实零价；留空即空白字段）</span>
                  <input v-model="backfill.price" :data-testid="`backfill-price-${row.id}`" placeholder="例如 0 / ¥12.5 / 留空" />
                </label>
                <label><span>解析状态</span>
                  <input v-model="backfill.parseStatus" list="parse-status-options" :data-testid="`backfill-parse-${row.id}`" placeholder="解析成功 / 解析失败" />
                  <datalist id="parse-status-options">
                    <option value="解析成功"></option>
                    <option value="解析失败"></option>
                  </datalist>
                </label>
                <button class="btn" type="submit" :data-testid="`submit-backfill-${row.id}`" :disabled="submitting">
                  {{ submitting ? '补录中…' : '补录并复核资格' }}
                </button>
                <p v-if="backfillMessage" class="hint-line" :class="backfillOk ? 'tone-ok' : 'tone-warn'" data-testid="backfill-result">
                  {{ backfillMessage }}
                </p>
              </form>
            </div>
          </div>
        </template>
      </section>
    </article>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import {
  backfillBaselineSample,
  fetchBaselineReview,
  type BasisSheet,
  type ReviewPayload,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const props = defineProps<{
  rows: EntryRow[]
  activeId: number | null
  nonce: number
}>()

const emit = defineEmits<{
  (e: 'toggle', id: number): void
  (e: 'action', action: string, row: EntryRow): void
  (e: 'changed'): void
}>()

const data = ref<ReviewPayload | null>(null)
const loading = ref(false)
const error = ref('')
const backfill = ref({ identity: '', site: '', price: '', parseStatus: '解析成功' })
const backfillMessage = ref('')
const backfillOk = ref(false)
const submitting = ref(false)

const basis = computed<BasisSheet | null>(() => {
  if (!data.value) return null
  return (data.value.basis as BasisSheet | null | undefined) ?? null
})

async function load() {
  if (props.activeId == null) return
  loading.value = true
  error.value = ''
  try {
    data.value = await fetchBaselineReview(props.activeId)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '核对数据读取失败'
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.activeId, props.nonce] as const,
  () => {
    backfillMessage.value = ''
    void load()
  },
  { immediate: true },
)

function confirmed(row: EntryRow): boolean {
  return Boolean(row.status === '已生效' && (row.confirmed || row.confirmed_basis))
}

function statusTone(status: unknown): string {
  if (status === '已生效') return 'tag-ok'
  if (status === '待重算') return 'tag-warn'
  return 'tag-muted'
}

function adopted(row: EntryRow): string[] {
  const list = row.adopted_identities
  return Array.isArray(list) ? (list as string[]) : []
}

function hintTone(row: EntryRow): string {
  const code = (row.basis as unknown as BasisSheet | undefined)?.result_code
    ?? ((row.last_round as { result_code?: string } | undefined)?.result_code)
  if (row.zero_price || code === 'zero') return 'tone-zero'
  if (row.confirmed) return 'tone-ok'
  if (code === 'empty' || code === 'unavailable') return 'tone-warn'
  return 'tone-muted'
}

function hintTitle(row: EntryRow): string {
  const code = (row.basis as unknown as BasisSheet | undefined)?.result_code
    ?? ((row.last_round as { result_code?: string } | undefined)?.result_code)
  if (row.zero_price || code === 'zero') return '【真零价】'
  if (code === 'empty') return '【暂无可用样本】'
  if (code === 'unavailable') return '【暂无可用报价 / 无合格报价】'
  if (row.confirmed) return '【已确认签发】'
  return '【待核对】'
}

function resultLabel(code: string): string {
  return ({
    empty: '范围内没有样本（空态，不能按 0）',
    unavailable: '有样本但无合格报价',
    zero: '真实零价',
    priced: '有效报价（均值基线）',
  } as Record<string, string>)[code] ?? code
}

async function submitBackfill() {
  if (props.activeId == null) return
  submitting.value = true
  backfillMessage.value = ''
  try {
    const identity = backfill.value.identity.trim()
    const result = await backfillBaselineSample(props.activeId, {
      样本编号: identity,
      样本指纹: identity,
      站点范围: backfill.value.site.trim(),
      站点名称: backfill.value.site.trim(),
      报价: backfill.value.price,
      解析状态: backfill.value.parseStatus,
    })
    backfillOk.value = result.ok
    backfillMessage.value = result.message
    if (result.ok) {
      backfill.value = { identity: '', site: '', price: '', parseStatus: '解析成功' }
      emit('changed')
      await load()
    }
  } catch (e) {
    backfillOk.value = false
    backfillMessage.value = e instanceof Error ? e.message : '补录失败'
  } finally {
    submitting.value = false
  }
}
</script>
