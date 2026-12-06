// API 封装：演练平台用 X-User-Id 切换身份，金额均为整数分
import React from 'react'

export type Role =
  | 'donor' | 'project_owner' | 'reviewer' | 'finance' | 'bank_operator' | 'admin'
  | 'supervisor' | 'partner' | 'verifier'

export interface User { id: number; username: string; display_name: string; role: Role }
export interface Fund {
  id: number; donor_id: number; project_id: number; arrival_notice_id: number
  currency: string; purpose_codes: string[]; valid_from: string; valid_to: string
  original_amount_cents: number; usable_cents: number; frozen_cents: number
  reserved_cents: number; paid_cents: number; refunded_cents: number; frozen_reason: string
}
export interface Expense {
  id: number; project_id: number; applicant_id: number; reviewer_id: number | null
  purpose_code: string; reason: string; service_date: string; payee: string
  amount_cents: number; approved_amount_cents: number | null; currency: string
  status: string; review_note: string; public: boolean
}
export interface Payment {
  id: number; payment_no: string; kind: string; expense_id: number | null
  amount_cents: number; currency: string; payee: string
  status: string; fail_reason: string; poll_count: number
}
export interface Share {
  id: number; expense_id: number; payment_id: number; fund_id: number
  amount_cents: number; refunded_cents: number; status: string
}
export interface Arrival {
  id: number; commitment_id: number; donor_id: number; external_ref: string
  notified_amount_cents: number; notified_currency: string; status: string
  reject_reason: string; duplicated: boolean; arrived_at: string
}
export interface Commitment {
  id: number; donor_id: number; project_id: number; amount_cents: number
  currency: string; purpose_codes: string[]; valid_from: string; valid_to: string; note: string
}
export interface Candidate {
  fund_id: number; usable_cents: number; purpose_codes: string[]
  valid_from: string; valid_to: string; eligible: boolean; ineligible_reason: string
}
export interface AllocationPreview {
  expense_id: number; needed_cents: number; eligible_total_cents: number
  fundable_cents: number; shortfall_cents: number; can_pay: boolean
  single_fund_capable: boolean; single_fund_fund_id: number | null
  candidates: Candidate[]; planned_shares: { fund_id: number; amount_cents: number }[]
  reason: string
}
export interface ConservationReport {
  all_balanced: boolean
  funds: {
    fund_id: number; original_amount_cents: number; usable_cents: number
    frozen_cents: number; reserved_cents: number; paid_cents: number
    refunded_cents: number; balanced: boolean; detail: string
  }[]
  totals: Record<string, number>
  blockers: string[]
}

/* ------------------------------------------------ 合作机构预拨与核销 */
export interface Agreement {
  id: number; project_id: number; partner_id: number; supervisor_id: number
  purpose_code: string; approved_total_cents: number; unverified_limit_cents: number
  activity_start: string; activity_end: string; replenishment: string; status: string
  advanced_cents: number; inflight_cents: number; verified_cents: number
  returned_cents: number; terminate_responsible: string; terminate_deadline: string
}
export interface Position {
  agreement_id: number; status: string
  approved_total_cents: number; unverified_limit_cents: number
  advanced_cents: number; inflight_cents: number; spent_cents: number
  verified_cents: number; returned_cents: number
  pending_verify_cents: number; returned_open_cents: number
  idle_cents: number; unverified_cents: number
  remaining_approved_cents: number; quote_cents: number
}
export interface FundPreview {
  fund_id: number; usable_cents: number; purpose_codes: string[]
  eligible: boolean; ineligible_reason: string
}
export interface AgreementDetail {
  agreement: Agreement; position: Position; fund_preview: FundPreview[]
}
export interface Plan {
  id: number; agreement_id: number; purpose_code: string
  planned_date: string; amount_cents: number; note: string; status: string
}
export interface Advance {
  id: number; agreement_id: number; payment_id: number; amount_cents: number
  payment_no: string; payment_status: string; poll_count: number; created_at: string
}
export interface Voucher {
  id: number; voucher_no: string; issuer: string
  total_amount_cents: number; used_cents: number; available_cents: number
  issued_date: string; note: string
}
export interface PartnerExpense {
  id: number; agreement_id: number; plan_id: number | null
  purpose_code: string; amount_cents: number; spent_date: string; payee: string
  note: string; status: string; review_note: string
  verifier_id: number | null; replaces_id: number | null
  covered_cents: number; created_at: string
}
export interface PartnerReturn {
  id: number; agreement_id: number; amount_cents: number; external_ref: string
  status: string; fail_reason: string; settles_expense_id: number | null
  created_at: string
}
export interface ReviewItem {
  expense: PartnerExpense
  agreement: {
    id: number; purpose_code: string; activity_start: string
    activity_end: string; status: string
  }
  plan: { id: number; planned_date: string; amount_cents: number; status: string; note: string } | null
  vouchers: {
    voucher_no: string; issuer: string; amount_cents: number
    voucher_total_cents: number; issued_date: string
  }[]
  covered_cents: number
  checks: {
    purpose_match: boolean; period_in_activity: boolean; voucher_complete: boolean
    over_plan: boolean; plan_cancelled: boolean; date_far_from_plan: boolean
  }
}
export interface Reconciliation {
  agreement_id: number; all_balanced: boolean
  layers: { layer: string; balanced: boolean; detail: string }[]
  fund_net_by_fund: { fund_id: number; net_paid_cents: number }[]
  expense_by_status: Record<string, number>
  position: Position
}

const TOKEN_KEY = 'grant.user_id'
export const getUserId = () => localStorage.getItem(TOKEN_KEY)
export const setUserId = (id: string | null) =>
  id ? localStorage.setItem(TOKEN_KEY, id) : localStorage.removeItem(TOKEN_KEY)

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const uid = getUserId()
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(options.headers as Record<string, string> | undefined),
  }
  if (uid) headers['X-User-Id'] = uid
  const res = await fetch(path, { ...options, headers })
  const text = await res.text()
  const data = text ? JSON.parse(text) : null
  if (!res.ok) {
    throw new Error(data?.detail ?? `请求失败 ${res.status}`)
  }
  return data as T
}

export const api = {
  get: <T,>(p: string) => request<T>(p),
  post: <T,>(p: string, body?: unknown) =>
    request<T>(p, { method: 'POST', body: body ? JSON.stringify(body) : undefined }),
}

export const PURPOSE_LABEL: Record<string, string> = {
  meal: '餐食', transport: '交通', medicine: '药品', tuition: '学费', venue: '场地',
}
export const PURPOSES = ['meal', 'transport', 'medicine', 'tuition', 'venue']

export const yuan = (cents: number | null | undefined): string =>
  cents == null ? '—' : `¥${(cents / 100).toLocaleString('zh-CN', { minimumFractionDigits: 2 })}`

export const STATUS_LABEL: Record<string, string> = {
  submitted: '待审核', approved: '已批准待付', partially_paid: '部分已付',
  paid: '已付清', rejected: '已驳回', closed: '已关闭',
  processing: '处理中', unknown: '暂未知', success: '成功', failed: '失败',
  reserved: '已占用', released: '已释放',
  pending: '待核实', verified: '已核实',
  active: '进行中', terminating: '终止待办', terminated: '已终止',
  reported: '实支待核', returned: '已退回待处理', replaced: '已换购结清',
  settled: '退款结清', declared: '已声明待确认', confirmed: '已确认',
  consumed: '已核销消耗', applied: '占用中', cancelled: '已取消',
  float: '定额补足',
}

export function useRefresh() {
  const [tick, setTick] = React.useState(0)
  return { tick, refresh: () => setTick((t) => t + 1) }
}
