<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          {{ createButtonLabel }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
        <button
          v-if="meta.key === 'price_baseline'"
          class="btn ghost"
          data-testid="seed-scenario"
          type="button"
          title="载入题面中的 Z19 真实零价与无合格报价走查数据"
          @click="loadScenario"
        >
          载入Z19走查场景
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <div
      v-if="okMessage"
      class="message-bar message-ok"
      data-testid="action-message"
      role="status"
    >
      {{ okMessage }}
    </div>
    <div
      v-if="errorMessage"
      class="message-bar message-error error-text"
      data-testid="action-error"
      role="alert"
    >
      {{ errorMessage }}
    </div>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
          <th v-if="hasInsightColumn">核对提示 / 依据</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
          <td v-if="hasInsightColumn" class="insight-cell" :data-testid="`insight-${row.id}`">
            <template v-if="meta.key === 'price_baseline'">
              <span class="insight-text" :class="baselineTone(row)" :data-testid="`baseline-hint-cell-${row.id}`">
                {{ baselineShort(row) }}
              </span>
              <button class="link" type="button" :data-testid="`insight-toggle-${row.id}`" @click="toggleInspect(Number(row.id))">
                核对/依据单
              </button>
            </template>
            <template v-else-if="meta.key === 'price_compare'">
              <span class="insight-text" :data-testid="`compare-hint-cell-${row.id}`">
                {{ compareShort(row) }}
              </span>
            </template>
            <template v-else-if="meta.key === 'sample_store'">
              <span class="tag" :class="sampleTone(row)" :data-testid="`sample-tag-cell-${row.id}`">
                {{ sampleLabel(row) }}
              </span>
              <span v-if="row.qualification_code === 'true_zero'" class="insight-sub">真实零价格：原始 0 元条目保留有效</span>
              <span v-if="row.基线消耗关联" class="insight-sub" :data-testid="`sample-link-cell-${row.id}`">{{ row.基线消耗关联 }}</span>
            </template>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + (hasInsightColumn ? 3 : 2)" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <!-- 领域核对工作台：基线核对/依据单、比价领用复核、样资格关联 -->
    <BaselinePanel
      v-if="meta.key === 'price_baseline'"
      :rows="rows"
      :active-id="inspectId"
      :nonce="detailNonce"
      @toggle="toggleInspect"
      @action="runAction"
      @changed="afterDomainChange"
    />
    <ComparePanel
      v-else-if="meta.key === 'price_compare'"
      :rows="rows"
      :active-id="inspectId"
      :nonce="detailNonce"
      @toggle="toggleInspect"
      @action="runAction"
    />
    <SamplePanel v-else-if="meta.key === 'sample_store'" :rows="rows" />

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal modal-wide" @submit.prevent="submitCreate">
        <h3>{{ createTitle }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="isRequiredField(field)" />
        </label>

        <template v-if="extraCreateFields.length">
          <div class="extra-fields-title">核对流程字段（可选，供候选报价/资格核对使用）</div>
          <label v-for="field in extraCreateFields" :key="field" class="create-field">
            <span>{{ field }}</span>
            <input
              v-if="field === '解析状态'"
              v-model="createValues[field]"
              :data-testid="`create-${field}`"
              list="create-parse-status"
              placeholder="解析成功 / 解析失败"
            />
            <input
              v-else
              v-model="createValues[field]"
              :data-testid="`create-${field}`"
              :placeholder="extraPlaceholder(field)"
            />
          </label>
          <datalist id="create-parse-status">
            <option value="解析成功"></option>
            <option value="解析失败"></option>
          </datalist>
        </template>

        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
  seedScenario,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'
import BaselinePanel from './domain/BaselinePanel.vue'
import ComparePanel from './domain/ComparePanel.vue'
import SamplePanel from './domain/SamplePanel.vue'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)

const EXTRA_CREATE_FIELDS: Record<string, string[]> = {
  price_baseline: ['站点范围', '申请类型'],
  price_compare: ['归一规格', '站点范围'],
  sample_store: ['样本编号', '商品标识', '归一规格', '站点范围', '报价价格', '报价', '候选报价', '价格', '解析状态'],
}

// 目标三模块按后端真实必填放开（无合格报价申请允许暂不填基线价格）；
// 其余 17 个模块保持脚手架原行为：标准字段全部必填。
const REQUIRED_CREATE_FIELDS: Record<string, string[]> = {
  price_baseline: ['商品标识', '归一规格'],
  price_compare: ['比价批次', '商品标识', '最低价站点'],
  sample_store: ['样本批次', '站点名称', '原始HTML摘要'],
}

function isRequiredField(field: string): boolean {
  const required = REQUIRED_CREATE_FIELDS[meta.key]
  return required ? required.includes(field) : true
}

const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const okMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const inspectId = ref<number | null>(null)
const detailNonce = ref(0)

const hasInsightColumn = ['price_baseline', 'price_compare', 'sample_store'].includes(meta.key)
const extraCreateFields = EXTRA_CREATE_FIELDS[meta.key] ?? []

const createButtonLabel = computed(() => {
  if (meta.key === 'price_baseline') return '提交基线申请'
  return `登记${meta.entity}`
})
const createTitle = computed(() => {
  if (meta.key === 'price_baseline') return '提交价格基线申请（签发前核对候选报价）'
  return `登记${meta.entity}`
})

const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === meta.statuses[meta.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  okMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

async function loadScenario() {
  errorMessage.value = ''
  okMessage.value = ''
  try {
    const result = await seedScenario()
    okMessage.value = result.message
    inspectId.value = null
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '场景载入失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  for (const field of extraCreateFields) createValues.value[field] = ''
  errorMessage.value = ''
  okMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  okMessage.value = ''
  try {
    // 渲染出的扩展字段（含空报价）原样提交：空白报价要被识别成“字段空白”，
    // 后端会在多个报价别名间跳过空白键并继续寻找可解析值。
    const result = await createEntry(meta.key, { ...createValues.value })
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    okMessage.value = result.message || `${meta.entity}已登记`
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

function toggleInspect(id: number) {
  inspectId.value = inspectId.value === id ? null : id
  detailNonce.value += 1
}

function afterDomainChange() {
  detailNonce.value += 1
  void reload()
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  okMessage.value = ''
  // 三个领域模块的核对类动作执行后展开对应工作台，直接展示依据/解释。
  if (hasInsightColumn) inspectId.value = Number(row.id)
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    okMessage.value = result.message
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  } finally {
    // 无论业务通过还是拦截，都刷新列表与详情，保留空态轮次/失败状态等持久结果。
    detailNonce.value += 1
    await reload()
  }
}

async function reload() {
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

function baselineCode(row: EntryRow): string {
  const basis = row.basis as { result_code?: string } | undefined
  const round = row.last_round as { result_code?: string } | undefined
  return basis?.result_code ?? round?.result_code ?? ''
}

function baselineShort(row: EntryRow): string {
  if (row.zero_price || row.is_true_zero || baselineCode(row) === 'zero') {
    const ids = row.adopted_identities as unknown as string[] | undefined
    return `真零价（真实零价格，原始0元有效）：采用 ${ids?.join('、') || '样本'}`
  }
  if (row.confirmed) return `已确认签发：${String(row.基线价格 ?? '')}，可被比价领用`
  if (baselineCode(row) === 'empty') return '暂无可用样本：重算当时范围内没有可比样本，不能按 0 计算'
  if (baselineCode(row) === 'unavailable') return '暂无可用报价 / 无合格报价：空白、解析失败均不能按 0 计算'
  return row.hint ? String(row.hint).slice(0, 60) : '尚未核对候选报价'
}

function baselineTone(row: EntryRow): string {
  const code = baselineCode(row)
  if (code === 'zero' || row.zero_price) return 'tone-zero'
  if (row.confirmed) return 'tone-ok'
  if (code === 'empty' || code === 'unavailable') return 'tone-warn'
  return 'tone-muted'
}

function compareShort(row: EntryRow): string {
  if (row.explanation) return String(row.explanation).slice(0, 120)
  if (row.status === '计算失败') return '基线未确认或依据不可用，本轮比价被拦截'
  return '开始计算后在此解释基线领用与结果'
}

function sampleTone(row: EntryRow): string {
  if (row.qualification_code === 'true_zero') return 'tag-zero'
  if (row.qualified) return 'tag-ok'
  if (row.qualification_code === 'scope_mismatch') return 'tag-muted'
  return 'tag-danger'
}

function sampleLabel(row: EntryRow): string {
  const labels: Record<string, string> = {
    true_zero: '真零价',
    qualified: '报价有效',
    blank_price: '字段空白',
    unparseable_price: '解析失败',
    parse_failed: '解析失败',
    no_quote: '无报价',
    expired: '已过期',
    scope_mismatch: '范围不符',
  }
  return labels[String(row.qualification_code)] ?? (row.qualified ? '合格' : '待复核')
}

function extraPlaceholder(field: string): string {
  if (field === '报价' || field === '报价价格' || field === '候选报价') {
    return '原始报价；填 0 表示真实零价'
  }
  if (field === '站点范围') return '例如：华东自营站'
  if (field === '商品标识') return '与基线申请一致'
  if (field === '归一规格') return '与基线规格一致'
  return ''
}

onMounted(reload)
</script>
