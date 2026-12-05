<template>
  <section class="fm-panel" data-testid="fm-panel" :data-mode="mode">
    <header class="fm-head">
      <div class="fm-title">
        <h3>{{ mode === 'recovery' ? '恢复结算凭条迁移核销' : '经费迁移与付款历史' }}</h3>
        <p class="fm-sub">
          元 / 万元 / 备注并存的存量金额统一归一为整数元；「3万元」与「30000元」同一核销口径，
          旧原文始终可按原经费条目核对。预估、币种不清、含范围的文字只列审核复核，不生成可支付金额；
          同一旧凭条重复提交返回原回执，迁移重跑与重复提交都不会扣两次款。
        </p>
      </div>
      <div class="fm-stage-bar">
        <label class="fm-stage-input">
          <span>阶段号</span>
          <input v-model="stageNo" data-testid="fm-stage-input" placeholder="RH-2026-09" @change="reloadAll" />
        </label>
        <button class="btn primary" type="button" data-testid="fm-run-migration"
                :disabled="migrating" @click="runMigration">
          {{ migrating ? '迁移重跑中…' : '执行 / 重跑存量迁移' }}
        </button>
      </div>
    </header>

    <div v-if="notice" class="fm-notice" :class="notice.kind" data-testid="fm-notice">
      {{ notice.text }}
    </div>
    <div v-if="error" class="fm-error" data-testid="fm-error">{{ error }}</div>

    <div class="fm-cards">
      <article class="fm-card"><span>迁移记录</span><strong>{{ overview?.records_total ?? '—' }}</strong></article>
      <article class="fm-card"><span>待审核复核</span><strong>{{ overview?.review_pending ?? '—' }}</strong></article>
      <article class="fm-card"><span>恢复核销回执</span><strong>{{ overview?.receipts_total ?? '—' }}</strong></article>
      <article class="fm-card"><span>财务扣账总额（元）</span><strong>{{ overview?.deducted_total_yuan ?? '—' }}</strong></article>
      <article class="fm-card"><span>迁移批次</span><strong>{{ overview?.batches_total ?? '—' }}</strong></article>
    </div>

    <div v-if="mode === 'recovery'" class="fm-grid">
      <form class="fm-box" data-testid="fm-writeoff-form" @submit.prevent="submitWriteoff">
        <h4>从恢复页提交历史凭条核销</h4>
        <label class="fm-field">
          <span>旧凭条号 / 兼容旧号</span>
          <input v-model="form.voucher_no" data-testid="fm-writeoff-voucher"
                 placeholder="BG-JJ-2026-03 或 北沟旧凭条第3号" />
        </label>
        <label class="fm-field">
          <span>金额原文（元 / 万元 / 备注）</span>
          <input v-model="form.amount_text" data-testid="fm-writeoff-amount"
                 placeholder="如 3万元 或 30000元；估算文字请走审核" />
        </label>
        <div class="fm-row3">
          <label class="fm-field">
            <span>阶段号</span>
            <input v-model="stageNo" data-testid="fm-writeoff-stage" />
          </label>
          <label class="fm-field">
            <span>原经费条目 id</span>
            <input v-model.number="form.fund_entry_id" data-testid="fm-writeoff-fund"
                   inputmode="numeric" placeholder="4" />
          </label>
          <label class="fm-field">
            <span>恢复方案 id</span>
            <input v-model.number="form.rehab_id" data-testid="fm-writeoff-rehab"
                   inputmode="numeric" placeholder="3" />
          </label>
        </div>
        <div class="fm-actions">
          <button class="btn primary" type="submit" data-testid="fm-writeoff-submit" :disabled="submitting">
            {{ submitting ? '提交中…' : '提交核销' }}
          </button>
          <button class="btn" type="button" data-testid="fm-parse-button" @click="previewParse">
            归一预览
          </button>
        </div>

        <div v-if="parseResult" class="fm-parse" :class="parseResult.status" data-testid="fm-parse-result">
          <template v-if="parseResult.status === 'exact'">
            口径归一：<b>{{ parseResult.normalized_text }}</b>（整数 {{ parseResult.amount_yuan }} 元），可生成核销金额。
          </template>
          <template v-else>
            不能直接支付：{{ parseResult.issue_labels.join('；') || parseResult.reason }}。请转入审核复核。
          </template>
        </div>

        <div v-if="lastWriteoff" class="fm-result" :class="lastWriteoff.state" data-testid="fm-writeoff-result">
          <p class="fm-result-msg">{{ lastWriteoff.message }}</p>
          <p v-if="lastWriteoff.receipt" class="fm-result-line">
            核销回执 <b data-testid="fm-last-receipt-no">{{ lastWriteoff.receipt.receipt_no }}</b>
            ｜ {{ lastWriteoff.receipt.normalized_text }}
            ｜旧原文「{{ lastWriteoff.receipt.raw_amount_text }}」
          </p>
          <p v-if="lastWriteoff.review" class="fm-result-line">
            已列入审核队列 #{{ lastWriteoff.review.id }}（{{ lastWriteoff.review.reason }}）
          </p>
        </div>
      </form>

      <section class="fm-box">
        <h4>待审核复核 <span class="fm-badge" data-testid="fm-review-count">{{ reviews.length }}</span></h4>
        <div class="table-scroll">
          <table class="data-table fm-table" data-testid="fm-review-table">
            <thead>
              <tr><th>凭条 / 来源</th><th>金额原文</th><th>复核原因</th><th>状态</th><th>审核操作</th></tr>
            </thead>
            <tbody>
              <tr v-for="r in reviews" :key="r.id" :data-testid="`fm-review-row-${r.id}`">
                <td class="fm-nowrap">{{ r.voucher_no || r.source_key }}</td>
                <td>{{ r.raw_text }}</td>
                <td>
                  <span v-for="label in r.issue_labels" :key="label" class="fm-tag warn">{{ label }}</span>
                </td>
                <td>{{ reviewStatusLabel(r.status) }}</td>
                <td>
                  <template v-if="r.status === 'pending'">
                    <input v-model.number="resolveAmounts[r.id]" class="fm-amount-input"
                           data-testid="fm-resolve-amount" inputmode="numeric" placeholder="确认整数元" />
                    <button class="link" type="button" :data-testid="`fm-resolve-ok-${r.id}`"
                            @click="resolveReviewItem(r, 'confirm')">确认金额</button>
                    <button class="link danger" type="button" :data-testid="`fm-resolve-reject-${r.id}`"
                            @click="resolveReviewItem(r, 'reject')">驳回</button>
                  </template>
                  <span v-else class="fm-muted">{{ r.resolved_text || reviewStatusLabel(r.status) }}</span>
                </td>
              </tr>
              <tr v-if="!reviews.length">
                <td colspan="5" class="empty-state">暂无待审核记录（歧义金额会出现在这里）</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>

    <div class="fm-grid2">
      <section class="fm-box">
        <h4>最终恢复核销回执</h4>
        <div class="table-scroll">
          <table class="data-table fm-table" data-testid="fm-receipt-table">
            <thead>
              <tr><th>回执号</th><th>旧凭条号</th><th>旧原文</th><th>归一核销金额</th><th>出具时间</th></tr>
            </thead>
            <tbody>
              <tr v-for="rc in receipts" :key="rc.receipt_no" :data-testid="`fm-receipt-row-${rc.receipt_no}`">
                <td class="fm-nowrap"><b>{{ rc.receipt_no }}</b></td>
                <td class="fm-nowrap">{{ rc.voucher_no }}</td>
                <td>{{ rc.raw_amount_text }}</td>
                <td class="num">{{ rc.normalized_text }}（{{ rc.amount_yuan }} 元）</td>
                <td class="fm-nowrap">{{ rc.created_at }}</td>
              </tr>
              <tr v-if="!receipts.length">
                <td colspan="5" class="empty-state">暂无核销回执；从恢复页提交格式明确的历史凭条后生成</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="fm-box">
        <h4>财务端扣账流水（每笔凭条仅一次）</h4>
        <div class="table-scroll">
          <table class="data-table fm-table" data-testid="fm-ledger-table">
            <thead>
              <tr><th>旧凭条</th><th>核销回执</th><th>经费条目</th><th>扣账金额</th><th>扣后余额</th><th>时间</th></tr>
            </thead>
            <tbody>
              <tr v-for="entry in ledger" :key="entry.id" data-testid="fm-ledger-row">
                <td class="fm-nowrap">{{ entry.voucher_no }}</td>
                <td class="fm-nowrap">{{ entry.receipt_no }}</td>
                <td>{{ entry.fund_entry_id ?? '—' }}</td>
                <td class="num"><b>{{ entry.amount_yuan }}</b> 元</td>
                <td class="num">{{ entry.balance_after_yuan ?? '—' }} 元</td>
                <td class="fm-nowrap">{{ entry.created_at }}</td>
              </tr>
              <tr v-if="!ledger.length">
                <td colspan="6" class="empty-state">暂无扣账记录</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>

    <section class="fm-box">
      <h4>阶段号 <code>{{ stageNo }}</code> 迁移与付款历史</h4>
      <ol class="fm-timeline" data-testid="fm-history">
        <li v-for="(item, index) in history?.timeline ?? []" :key="`${item.kind}-${item.ref}-${index}`"
            class="fm-tl-item" :class="`kind-${item.kind}`">
          <span class="fm-tl-time">{{ item.time }}</span>
          <span class="fm-tl-dot" aria-hidden="true"></span>
          <div class="fm-tl-body">
            <strong>{{ item.title }}</strong>
            <span class="fm-tl-msg">{{ item.message }}</span>
          </div>
        </li>
        <li v-if="history && history.timeline.length === 0" class="empty-state">
          该阶段暂无历史，先执行存量迁移。
        </li>
      </ol>
    </section>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'

import {
  listLedger,
  listReviews,
  listReceipts,
  migrationHistory,
  migrationOverview,
  parseAmountText,
  resolveReview,
  runMigration as runMigrationApi,
  submitWriteoff as submitWriteoffApi,
  type AmountDecision,
  type LedgerEntry,
  type MigrationHistory,
  type MigrationOverview,
  type Receipt,
  type ReviewItem,
  type WriteoffResponse,
} from '@/api/fund-migration'

const props = defineProps<{ mode: 'recovery' | 'finance' }>()

const stageNo = ref('RH-2026-09')
const error = ref('')
const notice = ref<{ kind: 'ok' | 'err'; text: string } | null>(null)
const migrating = ref(false)
const submitting = ref(false)

const overview = ref<MigrationOverview | null>(null)
const reviews = ref<ReviewItem[]>([])
const receipts = ref<Receipt[]>([])
const ledger = ref<LedgerEntry[]>([])
const history = ref<MigrationHistory | null>(null)

const form = reactive({
  voucher_no: 'BG-JJ-2026-03',
  amount_text: '3万元',
  fund_entry_id: 4 as number | undefined,
  rehab_id: 3 as number | undefined,
})
const resolveAmounts = reactive<Record<number, number | undefined>>({})
const parseResult = ref<AmountDecision | null>(null)
const lastWriteoff = ref<WriteoffResponse | null>(null)

function reviewStatusLabel(status: string): string {
  if (status === 'pending') return '待审核'
  if (status === 'resolved') return '已复核'
  if (status === 'rejected') return '已驳回'
  return status
}

async function reloadAll(): Promise<void> {
  error.value = ''
  const stage = stageNo.value.trim()
  const results = await Promise.allSettled([
    migrationOverview(),
    listReviews('pending'),
    listReceipts(stage),
    listLedger(stage),
    migrationHistory(stage),
  ])
  const [overviewResult, reviewsResult, receiptsResult, ledgerResult, historyResult] = results
  if (overviewResult.status === 'fulfilled') overview.value = overviewResult.value
  if (reviewsResult.status === 'fulfilled') reviews.value = reviewsResult.value.items
  if (receiptsResult.status === 'fulfilled') receipts.value = receiptsResult.value.items
  if (ledgerResult.status === 'fulfilled') ledger.value = ledgerResult.value.items
  if (historyResult.status === 'fulfilled') history.value = historyResult.value
  const rejected = results.find((r) => r.status === 'rejected')
  if (rejected && rejected.status === 'rejected') {
    error.value = `部分迁移数据读取失败：${String(rejected.reason?.message ?? rejected.reason)}`
  }
}

async function runMigration(): Promise<void> {
  migrating.value = true
  notice.value = null
  error.value = ''
  try {
    const report = await runMigrationApi(stageNo.value.trim(), '恢复页手动迁移/重跑')
    notice.value = { kind: 'ok', text: report.message }
    await reloadAll()
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '迁移失败'
  } finally {
    migrating.value = false
  }
}

async function previewParse(): Promise<void> {
  if (!form.amount_text.trim()) {
    parseResult.value = null
    return
  }
  try {
    parseResult.value = await parseAmountText(form.amount_text.trim())
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '归一预览失败'
  }
}

async function submitWriteoff(): Promise<void> {
  submitting.value = true
  notice.value = null
  error.value = ''
  try {
    const response = await submitWriteoffApi({
      voucher_no: form.voucher_no.trim() || undefined,
      amount_text: form.amount_text.trim(),
      stage_no: stageNo.value.trim(),
      fund_entry_id: form.fund_entry_id ? Number(form.fund_entry_id) : undefined,
      rehab_id: form.rehab_id ? Number(form.rehab_id) : undefined,
      submitter: props.mode === 'recovery' ? '审核员（恢复页）' : '财务（经费页）',
      source_page: props.mode === 'recovery' ? 'rehab_plan' : 'fund_expend',
    })
    lastWriteoff.value = response
    notice.value = { kind: response.ok ? 'ok' : 'err', text: response.message }
    await reloadAll()
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '核销提交失败'
  } finally {
    submitting.value = false
  }
}

async function resolveReviewItem(item: ReviewItem, action: 'confirm' | 'reject'): Promise<void> {
  notice.value = null
  error.value = ''
  const confirmed = resolveAmounts[item.id]
  if (action === 'confirm' && (confirmed === undefined || Number.isNaN(Number(confirmed)) || Number(confirmed) < 0)) {
    error.value = '请先在该行填写审核确认的整数元金额，再确认'
    return
  }
  try {
    const result = await resolveReview(item.id, {
      action,
      confirmed_amount_yuan: action === 'confirm' ? Number(confirmed) : undefined,
      resolver: '审核员（恢复页）',
      note: action === 'reject' ? '恢复页审核驳回' : '恢复页复核确认整数元',
    })
    notice.value = { kind: result.ok ? 'ok' : 'err', text: result.message }
    await reloadAll()
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '审核处理失败'
  }
}

onMounted(reloadAll)
</script>

<style scoped>
.fm-panel {
  background: #fff;
  border: 1px solid var(--border, #cfdbd5);
  border-radius: 12px;
  padding: 16px 18px;
  margin: 0 0 18px;
  box-shadow: 0 6px 22px rgb(23 60 50 / 6%);
}
.fm-head { display: flex; justify-content: space-between; gap: 16px; align-items: flex-start; flex-wrap: wrap; }
.fm-title h3 { margin: 0 0 6px; font-size: 19px; color: #163e32; }
.fm-sub { margin: 0; max-width: 860px; font-size: 12.5px; line-height: 1.7; color: var(--muted, #50665e); }
.fm-stage-bar { display: flex; gap: 10px; align-items: flex-end; flex-wrap: wrap; }
.fm-stage-input { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted, #50665e); }
.fm-stage-input input { min-width: 170px; padding: 8px 10px; border: 1px solid #9eafa4; border-radius: 6px; font: inherit; }
.fm-notice { margin: 12px 0 0; padding: 10px 12px; border-radius: 8px; font-size: 13px; line-height: 1.6; }
.fm-notice.ok { background: #e9f5ec; border: 1px solid #b7dcc0; color: #1d5c33; }
.fm-notice.err { background: #fdeceb; border: 1px solid #f3c2bd; color: #b42318; }
.fm-error { margin: 10px 0 0; color: #b42318; font-size: 13px; }
.fm-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 10px; margin: 14px 0; }
.fm-card { background: #f4f8f5; border: 1px solid var(--border, #cfdbd5); border-top: 3px solid #708c70; border-radius: 10px; padding: 10px 14px; }
.fm-card span { display: block; font-size: 12px; color: var(--muted, #50665e); }
.fm-card strong { display: block; font: 600 22px/1.5 'IBM Plex Mono', monospace; color: #163e32; }
.fm-grid { display: grid; grid-template-columns: minmax(360px, 5fr) minmax(420px, 7fr); gap: 14px; align-items: start; }
.fm-grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; align-items: start; margin-top: 14px; }
.fm-box { background: #fbfdfc; border: 1px solid var(--border, #cfdbd5); border-radius: 10px; padding: 14px; min-width: 0; }
.fm-box h4 { margin: 0 0 12px; font-size: 15px; color: #163e32; display: flex; align-items: center; gap: 8px; }
.fm-badge { background: #f0a23a; color: #fff; border-radius: 999px; font-size: 12px; padding: 1px 9px; }
.fm-field { display: flex; flex-direction: column; gap: 4px; margin-bottom: 10px; font-size: 12px; color: var(--muted, #50665e); }
.fm-field input { padding: 8px 10px; border: 1px solid #9eafa4; border-radius: 6px; font: inherit; width: 100%; }
.fm-row3 { display: grid; grid-template-columns: 1.4fr 1fr 1fr; gap: 10px; }
.fm-actions { display: flex; gap: 10px; margin: 4px 0 10px; flex-wrap: wrap; }
.fm-parse { font-size: 13px; line-height: 1.7; padding: 8px 10px; border-radius: 8px; margin-bottom: 8px; }
.fm-parse.exact { background: #e9f5ec; color: #1d5c33; }
.fm-parse.review { background: #fff4e5; color: #8a4b08; }
.fm-result { border-radius: 8px; padding: 10px 12px; font-size: 13px; line-height: 1.7; }
.fm-result.receipt_issued, .fm-result.already_written_off { background: #e9f5ec; border: 1px solid #b7dcc0; color: #1d5c33; }
.fm-result.pending_review, .fm-result.review_resolved { background: #fff4e5; border: 1px solid #f0d2a3; color: #8a4b08; }
.fm-result.invalid { background: #fdeceb; border: 1px solid #f3c2bd; color: #b42318; }
.fm-result-msg { margin: 0 0 4px; font-weight: 600; }
.fm-result-line { margin: 0; }
.fm-table th { white-space: nowrap; }
.fm-table .num { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
.fm-nowrap { white-space: nowrap; }
.fm-muted { color: var(--muted, #50665e); font-size: 12px; }
.fm-tag { display: inline-block; margin: 1px 4px 1px 0; padding: 2px 8px; border-radius: 999px; font-size: 11.5px; line-height: 1.5; }
.fm-tag.warn { background: #fff1e0; color: #9a5b06; border: 1px solid #f0d2a3; }
.fm-amount-input { width: 110px; padding: 5px 8px; border: 1px solid #9eafa4; border-radius: 6px; font: inherit; margin-right: 6px; }
.fm-table .link { margin-right: 8px; font-size: 12.5px; }
.fm-table .link.danger { color: #b42318; }
.fm-timeline { list-style: none; margin: 0; padding: 0; max-height: 360px; overflow-y: auto; }
.fm-tl-item { position: relative; display: grid; grid-template-columns: 148px 18px 1fr; gap: 8px; padding: 8px 0; border-bottom: 1px solid #eef2ef; align-items: start; }
.fm-tl-time { font-size: 12px; color: var(--muted, #50665e); font-variant-numeric: tabular-nums; padding-top: 2px; }
.fm-tl-dot { width: 10px; height: 10px; border-radius: 50%; background: #708c70; margin-top: 5px; justify-self: center; }
.kind-receipt .fm-tl-dot { background: #1d7a44; }
.kind-ledger_deduction .fm-tl-dot { background: #175849; }
.kind-review .fm-tl-dot { background: #d98a1f; }
.kind-migration_batch .fm-tl-dot { background: #1f6feb; }
.fm-tl-body { min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.fm-tl-body strong { font-size: 13px; color: #192e27; }
.fm-tl-msg { font-size: 12.5px; color: #50665e; line-height: 1.6; word-break: break-word; }
@media (max-width: 1100px) {
  .fm-grid, .fm-grid2 { grid-template-columns: 1fr; }
}
@media (max-width: 640px) {
  .fm-row3 { grid-template-columns: 1fr; }
  .fm-tl-item { grid-template-columns: 1fr; }
  .fm-tl-dot { display: none; }
}
</style>
