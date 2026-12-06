import React, { useEffect, useState } from 'react'
import { api, PURPOSE_LABEL, ReviewItem, STATUS_LABEL, yuan, useRefresh } from '../api'
import { Badge, Card, ErrorLine, Table } from '../components/ui'

/** 核销员端：逐项核用途、期间、金额与原凭证身份；核销不扣基金、不产生第二笔付款 */
export default function VerifierPage() {
  const { tick, refresh } = useRefresh()
  const [queue, setQueue] = useState<ReviewItem[]>([])
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    api.get<ReviewItem[]>('/api/partner/review-queue').then(setQueue).catch((e) => setErr(e.message))
  }, [tick])

  return (
    <div className="page-grid">
      <Card title={`待核费用（${queue.length}）· 核销只解释预拨金用途：不再扣基金余额，也不是第二笔银行支付`}>
        {queue.length === 0 && <p className="empty">暂无实支待核费用</p>}
        {queue.map((item) => (
          <ReviewRow key={item.expense.id} item={item} onDone={refresh} />
        ))}
        <ErrorLine message={err} />
      </Card>
      <ProcessedCard tick={tick} />
    </div>
  )
}

function CheckBadge({ ok, label }: { ok: boolean; label: string }) {
  return <Badge tone={ok ? 'ok' : 'bad'}>{ok ? '✓' : '✗'} {label}</Badge>
}

function ReviewRow({ item, onDone }: { item: ReviewItem; onDone: () => void }) {
  const [note, setNote] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const e = item.expense
  const c = item.checks

  async function decide(action: 'verify' | 'return') {
    setErr(null)
    try {
      await api.post(`/api/partner/expenses/${e.id}/${action}`,
        action === 'return' ? { note: note || '凭证/用途/期间/金额待补正' } : {})
      onDone()
    } catch (x: any) { setErr(x.message) }
  }

  return (
    <div className="review-row">
      <div>
        <b>费用 #{e.id}</b>（协议 #{e.agreement_id}）{PURPOSE_LABEL[e.purpose_code]} ·{' '}
        {yuan(e.amount_cents)} · 支出日 {e.spent_date} · 收款供应商 {e.payee}
        {e.replaces_id != null && <Badge tone="warn">替代被退回费用 #{e.replaces_id}</Badge>}
      </div>
      <div className="kv mt16">
        <CheckBadge ok={c.purpose_match} label={`用途（协议批准 ${PURPOSE_LABEL[item.agreement.purpose_code]}）`} />
        <CheckBadge ok={c.period_in_activity}
          label={`期间（活动期 ${item.agreement.activity_start}~${item.agreement.activity_end}）`} />
        <CheckBadge ok={c.voucher_complete}
          label={`凭证覆盖 ${yuan(item.covered_cents)}/${yuan(e.amount_cents)}`} />
        {item.plan && <CheckBadge ok={!c.over_plan} label={`金额 vs 计划 ${yuan(item.plan.amount_cents)}`} />}
        {item.plan && <CheckBadge ok={!c.date_far_from_plan} label={`日期 vs 计划 ${item.plan.planned_date}`} />}
        {item.plan && c.plan_cancelled && <Badge tone="bad">计划已取消</Badge>}
        {!item.plan && <Badge tone="muted">未关联计划</Badge>}
      </div>
      <h4 className="mt16">原凭证身份（逐张核对凭证号/开票方/票面/开票日）</h4>
      <Table
        columns={[
          { key: 'voucher_no', label: '凭证号' },
          { key: 'issuer', label: '开票方' },
          { key: 'amount_cents', label: '本费用占用', render: (r) => yuan(r.amount_cents) },
          { key: 'voucher_total_cents', label: '票面总额', render: (r) => yuan(r.voucher_total_cents) },
          { key: 'issued_date', label: '开票日' },
        ]}
        rows={item.vouchers}
      />
      {item.vouchers.length === 0 && (
        <div className="banner warn">尚未贴凭证：付款给供应商但凭证待补，保实支待核，不得核销。</div>
      )}
      <div className="review-actions">
        <input className="grow" placeholder="核销意见 / 退回原因" value={note}
          onChange={(x) => setNote(x.target.value)} />
        <button className="btn primary" disabled={!c.voucher_complete || !c.purpose_match}
          onClick={() => decide('verify')}>核销通过</button>
        <button className="btn danger" onClick={() => decide('return')}>退回（只撤核销资格）</button>
      </div>
      <ErrorLine message={err} />
    </div>
  )
}

function ProcessedCard({ tick }: { tick: number }) {
  const [rows, setRows] = useState<any[]>([])
  useEffect(() => {
    api.get<any[]>('/api/partner/agreements').then(async (ags) => {
      const all: any[] = []
      for (const a of ags) {
        const es = await api.get<any[]>(`/api/partner/agreements/${a.id}/expenses`)
        all.push(...es.filter((e) => e.status !== 'reported'))
      }
      setRows(all)
    }).catch(() => undefined)
  }, [tick])
  return (
    <Card title="已处理费用（退回只撤核销资格，不凭空收回已付供应商的钱）">
      <Table
        columns={[
          { key: 'id', label: '#' },
          { key: 'agreement_id', label: '协议#' },
          { key: 'spent_date', label: '支出日' },
          { key: 'amount_cents', label: '金额', render: (r) => yuan(r.amount_cents) },
          { key: 'status', label: '状态', render: (r) => <Badge tone={r.status === 'verified' ? 'ok' : r.status === 'returned' ? 'bad' : 'muted'}>{STATUS_LABEL[r.status] ?? r.status}</Badge> },
          { key: 'review_note', label: '核销意见' },
        ]}
        rows={rows}
      />
    </Card>
  )
}
