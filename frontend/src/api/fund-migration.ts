/** 经费存量迁移 / 恢复结算核销接口封装（与后端 /api/fund-migration 对应）。 */
import { request } from './client'

export type ReviewStatus = 'pending' | 'resolved' | 'rejected'
export type WriteoffState =
  | 'receipt_issued'
  | 'already_written_off'
  | 'pending_review'
  | 'review_resolved'
  | 'invalid'

export interface AmountDecision {
  raw: string
  status: 'exact' | 'review'
  amount_yuan: number | null
  normalized_text: string | null
  unit?: string | null
  issues: string[]
  issue_labels: string[]
  reason: string
  payable: boolean
}

export interface VoucherSignoff {
  result?: string
  signed?: boolean
  signed_by?: string | null
  signed_at?: string | null
  old_signoff_no?: string | null
  note?: string
}

export interface MigrationRecord {
  source_key: string
  kind: string
  voucher_no: string | null
  old_no: string | null
  stage_no: string
  stage_label?: string
  region?: string | null
  title?: string
  fund_entry_id: number | null
  rehab_id: number | null
  raw_amount_text: string
  amount_yuan: number | null
  parse_status: 'exact' | 'review' | string
  state: string
  receipt_no: string | null
  issues: string[]
  issue_labels?: string[]
  signoff: VoucherSignoff | null
  migrated_batch_no?: string | null
  created_at?: string
  updated_at?: string
}

export interface ReviewItem {
  id: number
  review_key: string
  source_key?: string | null
  voucher_no: string | null
  stage_no: string
  title?: string | null
  raw_text: string
  candidate_yuan: number | null
  issues: string[]
  issue_labels: string[]
  reason: string
  status: ReviewStatus
  resolver?: string | null
  resolved_amount_yuan?: number | null
  resolved_text?: string | null
  note?: string | null
  created_at: string
  updated_at?: string
  resolved_at?: string | null
}

export interface Receipt {
  receipt_no: string
  voucher_no: string
  source_key?: string
  stage_no: string
  fund_entry_id: number | null
  rehab_id: number | null
  amount_yuan: number
  raw_amount_text: string
  normalized_text: string
  submitter?: string
  source_page?: string
  created_at: string
}

export interface LedgerEntry {
  id: number
  idem_key: string
  receipt_no: string
  voucher_no: string
  fund_entry_id: number | null
  stage_no: string
  amount_yuan: number
  event_type: string
  balance_after_yuan: number | null
  note: string
  created_at: string
}

export interface WriteoffResponse {
  ok: boolean
  state: WriteoffState | string
  replayed?: boolean
  replay_reason?: string | null
  message: string
  receipt: Receipt | null
  review: ReviewItem | null
  voucher: MigrationRecord | null
  payable?: boolean
  needs_review?: boolean
  confirmed_amount_yuan?: number | null
}

export interface MigrationCounts {
  scanned: number
  exact: number
  review: number
  inserted: number
  updated: number
  review_items: number
}

export interface MigrationReport {
  ok: boolean
  batch_no: string
  stage_no: string
  counts: MigrationCounts
  message: string
  items: MigrationRecord[]
}

export interface StageStat {
  stage_no: string
  record_count: number
  review_count: number
  receipt_count: number
  receipt_total_yuan: number
  deduction_count: number
  deducted_total_yuan: number
}

export interface MigrationOverview {
  records_total: number
  records_exact: number
  records_review: number
  review_pending: number
  receipts_total: number
  ledger_events: number
  deducted_total_yuan: number
  batches_total: number
  stages: StageStat[]
}

export interface HistoryTimelineItem {
  time: string
  kind: 'migration_batch' | 'migration_record' | 'review' | 'receipt' | 'ledger_deduction' | string
  title: string
  ref: string
  amount_yuan?: number | null
  raw_text?: string
  message: string
  [key: string]: unknown
}

export interface MigrationHistory {
  stage_no: string
  stage_label: string
  timeline: HistoryTimelineItem[]
  summary: {
    migration_batches: number
    migration_records: number
    review_pending: number
    receipts: number
    deduction_events: number
    deducted_total_yuan: number
    receipt_total_yuan: number
  }
}

async function jsonRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  if (!response.ok) {
    let detail = `接口返回 ${response.status}`
    try {
      const body = await response.json()
      if (body && typeof body.detail === 'string') detail = body.detail
      if (body && typeof body.message === 'string') detail = body.message
    } catch {
      /* ignore */
    }
    throw new Error(detail)
  }
  return (await response.json()) as T
}

function postJson<T>(path: string, body: Record<string, unknown>): Promise<T> {
  return jsonRequest<T>(path, { method: 'POST', body: JSON.stringify(body) })
}

export function parseAmountText(amountText: string): Promise<AmountDecision> {
  return postJson<AmountDecision>('/api/fund-migration/parse', { amount_text: amountText })
}

export function runMigration(stageNo: string, note?: string): Promise<MigrationReport> {
  return postJson<MigrationReport>('/api/fund-migration/migrate', { stage_no: stageNo, note })
}

export function submitWriteoff(payload: {
  voucher_no?: string
  old_no?: string
  amount_text: string
  stage_no: string
  fund_entry_id?: number
  rehab_id?: number
  submitter?: string
  source_page?: string
}): Promise<WriteoffResponse> {
  return postJson<WriteoffResponse>('/api/fund-migration/writeoff', payload)
}

export function listReviews(status = 'pending'): Promise<{ items: ReviewItem[]; total: number; pending: number }> {
  return jsonRequest(`/api/fund-migration/reviews?status=${encodeURIComponent(status)}`)
}

export function resolveReview(
  reviewId: number,
  payload: { action: 'confirm' | 'reject'; confirmed_amount_yuan?: number; resolver?: string; note?: string },
): Promise<{ ok: boolean; message: string; review?: ReviewItem }> {
  return postJson(`/api/fund-migration/reviews/${reviewId}/resolve`, payload)
}

export function listReceipts(stageNo?: string, voucherNo?: string): Promise<{ items: Receipt[]; total: number }> {
  const params = new URLSearchParams()
  if (stageNo) params.set('stage_no', stageNo)
  if (voucherNo) params.set('voucher_no', voucherNo)
  const query = params.toString() ? `?${params.toString()}` : ''
  return jsonRequest(`/api/fund-migration/receipts${query}`)
}

export function listLedger(stageNo?: string, fundEntryId?: number): Promise<{
  items: LedgerEntry[]
  total: number
  deducted_total_yuan: number
}> {
  const params = new URLSearchParams()
  if (stageNo) params.set('stage_no', stageNo)
  if (fundEntryId !== undefined) params.set('fund_entry_id', String(fundEntryId))
  const query = params.toString() ? `?${params.toString()}` : ''
  return jsonRequest(`/api/fund-migration/ledger${query}`)
}

export function migrationHistory(stageNo: string): Promise<MigrationHistory> {
  return jsonRequest(`/api/fund-migration/history?stage_no=${encodeURIComponent(stageNo)}`)
}

export function migrationOverview(): Promise<MigrationOverview> {
  return jsonRequest('/api/fund-migration/overview')
}
