<template>
  <div class="domain-card" data-testid="sample-workspace">
    <div class="domain-card-head">
      <div class="domain-title-line">
        <strong>样本资格与基线消耗关联</strong>
        <span class="muted">真实 0 元保留原始条目；空白、解析失败、无报价不得按 0 计算</span>
      </div>
    </div>
    <table class="mini-table" data-testid="sample-qualification-table">
      <thead>
        <tr>
          <th>样本身份</th><th>商品/规格/站点</th><th>原始报价</th>
          <th>资格</th><th>复核说明</th><th>基线消耗关联</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`sample-qual-${row.id}`" :data-code="row.qualification_code">
          <td class="identity-cell">
            {{ row.identity || row.样本编号 || row.样本指纹 || `样本#${row.id}` }}
          </td>
          <td>
            <div>{{ row.商品标识 || '—' }}</div>
            <div class="muted">{{ row.归一规格 || '—' }} · {{ row.站点范围 || row.站点名称 || '—' }}</div>
          </td>
          <td><code>{{ row.报价 ?? row.报价价格 ?? '—' }}</code></td>
          <td>
            <span class="tag" :class="qualTone(row)" :data-testid="`qual-tag-${row.id}`">{{ qualLabel(row) }}</span>
          </td>
          <td :class="row.qualified ? '' : 'warn-text'" :data-testid="`qual-reason-${row.id}`">{{ row.资格结论 || '—' }}</td>
          <td :data-testid="`sample-link-${row.id}`">
            <span v-if="row.基线消耗关联">{{ row.基线消耗关联 }}</span>
            <span v-else class="muted">尚未被基线轮次消耗</span>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<script setup lang="ts">
import type { EntryRow } from '@/data/types'

defineProps<{ rows: EntryRow[] }>()

function qualTone(row: EntryRow): string {
  if (row.qualification_code === 'true_zero') return 'tag-zero'
  if (row.qualified) return 'tag-ok'
  if (row.qualification_code === 'scope_mismatch') return 'tag-muted'
  return 'tag-danger'
}

function qualLabel(row: EntryRow): string {
  switch (row.qualification_code) {
    case 'true_zero':
      return '真零价'
    case 'qualified':
      return '报价有效'
    case 'blank_price':
      return '价格字段空白'
    case 'unparseable_price':
      return '报价解析失败'
    case 'parse_failed':
      return '解析失败'
    case 'no_quote':
      return '无可用报价'
    case 'expired':
      return '已过期'
    case 'scope_mismatch':
      return '范围不符'
    default:
      return row.qualified ? '合格' : '待复核'
  }
}
</script>
