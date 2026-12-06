import React, { useEffect, useState } from 'react'
import { api, Expense, PURPOSE_LABEL, STATUS_LABEL, yuan, useRefresh } from '../api'
import { Badge, Card, ErrorLine, Table } from '../components/ui'

export default function ReviewerPage() {
  const { tick, refresh } = useRefresh()
  const [expenses, setExpenses] = useState<Expense[]>([])
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.get<Expense[]>('/api/expenses').then(setExpenses).catch((e) => setError(e.message))
  }, [tick])

  const pending = expenses.filter((e) => e.status === 'submitted')
  const others = expenses.filter((e) => e.status !== 'submitted')

  return (
    <div className="page-grid">
      <Card title={`待我审核（${pending.length}）· 审核人与申请人必须分离；批准金额独立，批准≠已付`}>
        {pending.map((e) => <ReviewRow key={e.id} expense={e} onDone={refresh} />)}
        {pending.length === 0 && <p className="empty">暂无待审支出</p>}
      </Card>
      <Card title="已处理支出">
        <Table
          columns={[
            { key: 'id', label: '#' },
            { key: 'purpose_code', label: '用途', render: (r) => PURPOSE_LABEL[r.purpose_code] },
            { key: 'reason', label: '事由' },
            { key: 'amount_cents', label: '申请', render: (r) => yuan(r.amount_cents) },
            { key: 'approved_amount_cents', label: '批准', render: (r) => yuan(r.approved_amount_cents) },
            { key: 'status', label: '状态', render: (r) => <Badge tone={r.status === 'rejected' ? 'bad' : 'muted'}>{STATUS_LABEL[r.status] ?? r.status}</Badge> },
            { key: 'public', label: '对捐方公开', render: (r) => (r.public ? '是' : '否') },
            { key: 'review_note', label: '审核意见' },
          ]}
          rows={others}
        />
        <ErrorLine message={error} />
      </Card>
    </div>
  )
}

function ReviewRow({ expense, onDone }: { expense: Expense; onDone: () => void }) {
  const [approvedYuan, setApprovedYuan] = useState(String(expense.amount_cents / 100))
  const [note, setNote] = useState('')
  const [publicView, setPublicView] = useState(true)
  const [err, setErr] = useState<string | null>(null)

  async function decide(approved: boolean) {
    setErr(null)
    try {
      await api.post('/api/expenses/review', {
        expense_id: expense.id,
        approved,
        approved_amount_cents: Math.round(parseFloat(approvedYuan) * 100),
        review_note: note,
        public: publicView,
      })
      onDone()
    } catch (e: any) { setErr(e.message) }
  }

  return (
    <div className="review-row">
      <div>
        <b>#{expense.id}</b> {PURPOSE_LABEL[expense.purpose_code]} · {expense.reason}
        <span className="muted-text">（服务日 {expense.service_date}，收款主体 {expense.payee}，申请 {yuan(expense.amount_cents)}）</span>
      </div>
      <div className="review-actions">
        <label>批准金额（元）
          <input className="small-input" value={approvedYuan}
            onChange={(e) => setApprovedYuan(e.target.value)} />
        </label>
        <label>
          <input type="checkbox" checked={publicView} onChange={(e) => setPublicView(e.target.checked)} />
          获准对捐方公开用途
        </label>
        <input className="grow" placeholder="审核意见" value={note} onChange={(e) => setNote(e.target.value)} />
        <button className="btn primary" onClick={() => decide(true)}>批准</button>
        <button className="btn danger" onClick={() => decide(false)}>驳回</button>
      </div>
      <ErrorLine message={err} />
    </div>
  )
}
