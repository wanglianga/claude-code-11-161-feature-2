import React, { useEffect, useState } from 'react'
import { api, Expense, PURPOSES, PURPOSE_LABEL, STATUS_LABEL, yuan, useRefresh } from '../api'
import { Badge, Card, ErrorLine, Field, Table } from '../components/ui'

interface Timeline {
  expense_id: number; purpose_code: string; reason: string; service_date: string
  payee: string; amount_cents: number; approved_amount_cents: number | null
  status: string; paid_total_cents: number; reserved_total_cents: number
  outstanding_cents: number
  payments: { payment_no: string; amount_cents: number; status: string; fail_reason: string; poll_count: number }[]
  attribution: { payment_id: number; fund_id: number; amount_cents: number; refunded_cents: number; status: string }[]
}

export default function OwnerPage() {
  const { tick, refresh } = useRefresh()
  const [expenses, setExpenses] = useState<Expense[]>([])
  const [projects, setProjects] = useState<{ id: number; name: string; status: string }[]>([])
  const [selected, setSelected] = useState<number | null>(null)
  const [timeline, setTimeline] = useState<Timeline | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.get<Expense[]>('/api/expenses').then(setExpenses).catch((e) => setError(e.message))
    api.get<{ id: number; name: string; status: string }[]>('/api/projects').then(setProjects)
  }, [tick])

  useEffect(() => {
    if (selected == null) { setTimeline(null); return }
    api.get<Timeline>(`/api/expenses/${selected}/timeline`).then(setTimeline).catch((e) => setError(e.message))
  }, [selected, tick])

  return (
    <div className="page-grid">
      <SubmitForm projects={projects} onDone={refresh} />
      <Card title="费用清单（批准金额 ≠ 已付款；按费用跟踪资金全生命周期）">
        <Table
          columns={[
            { key: 'id', label: '#' },
            { key: 'purpose_code', label: '用途', render: (r) => PURPOSE_LABEL[r.purpose_code] },
            { key: 'reason', label: '事由' },
            { key: 'service_date', label: '服务日期' },
            { key: 'payee', label: '收款主体' },
            { key: 'amount_cents', label: '申请', render: (r) => yuan(r.amount_cents) },
            { key: 'approved_amount_cents', label: '批准', render: (r) => yuan(r.approved_amount_cents) },
            {
              key: 'status', label: '状态',
              render: (r) => <Badge tone={toneOf(r.status)}>{STATUS_LABEL[r.status] ?? r.status}</Badge>,
            },
            {
              key: 'op', label: '时间线',
              render: (r) => <button className="btn small" onClick={() => setSelected(r.id)}>展开</button>,
            },
          ]}
          rows={expenses}
        />
        <ErrorLine message={error} />
      </Card>
      {timeline && <TimelineCard timeline={timeline} onClose={() => setSelected(null)} />}
    </div>
  )
}

function toneOf(status: string) {
  return status === 'paid' ? 'ok' : status === 'rejected' ? 'bad'
    : status === 'partially_paid' ? 'warn' : 'muted'
}

function SubmitForm({ projects, onDone }: { projects: { id: number; name: string }[]; onDone: () => void }) {
  const [form, setForm] = useState({
    project_id: 1, purpose_code: 'meal', reason: '', service_date: '2026-06-01',
    payee: '', amount_yuan: '100',
  })
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  async function submit() {
    setErr(null); setMsg(null)
    if (!form.reason || !form.payee) { setErr('请填写费用事由与收款主体'); return }
    try {
      await api.post('/api/expenses', {
        ...form,
        amount_cents: Math.round(parseFloat(form.amount_yuan) * 100),
      })
      setMsg('支出已提交，等待与申请人分离的审核人审批')
      onDone()
    } catch (e: any) { setErr(e.message) }
  }

  return (
    <Card title="项目方提交费用（事由 / 用途 / 服务日期 / 收款主体）">
      <div className="form-grid">
        <Field label="项目">
          <select value={form.project_id} onChange={(e) => setForm({ ...form, project_id: +e.target.value })}>
            {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </Field>
        <Field label="用途">
          <select value={form.purpose_code} onChange={(e) => setForm({ ...form, purpose_code: e.target.value })}>
            {PURPOSES.map((p) => <option key={p} value={p}>{PURPOSE_LABEL[p]}</option>)}
          </select>
        </Field>
        <Field label="费用事由"><input value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })} /></Field>
        <Field label="收款主体"><input value={form.payee} onChange={(e) => setForm({ ...form, payee: e.target.value })} /></Field>
        <Field label="服务日期"><input type="date" value={form.service_date}
          onChange={(e) => setForm({ ...form, service_date: e.target.value })} /></Field>
        <Field label="申请金额（元）"><input value={form.amount_yuan}
          onChange={(e) => setForm({ ...form, amount_yuan: e.target.value })} /></Field>
      </div>
      <button className="btn primary" onClick={submit}>提交支出申请</button>
      {msg && <div className="ok-line">{msg}</div>}
      <ErrorLine message={err} />
    </Card>
  )
}

function TimelineCard({ timeline, onClose }: { timeline: Timeline; onClose: () => void }) {
  return (
    <Card title={`费用 #${timeline.expense_id} 全生命周期（金额从基金与支出实时计算）`}
      extra={<button className="btn ghost small" onClick={onClose}>收起</button>}>
      <div className="kv">
        <span>用途：{PURPOSE_LABEL[timeline.purpose_code]}</span>
        <span>事由：{timeline.reason}</span>
        <span>服务日期：{timeline.service_date}</span>
        <span>收款主体：{timeline.payee}</span>
        <span>申请：{yuan(timeline.amount_cents)}</span>
        <span>批准：{yuan(timeline.approved_amount_cents)}</span>
        <span className="ok-text">已付净额：{yuan(timeline.paid_total_cents)}</span>
        <span className="warn-text">处理中占用：{yuan(timeline.reserved_total_cents)}</span>
        <span>待付：{yuan(timeline.outstanding_cents)}</span>
        <Badge tone={toneOf(timeline.status)}>{STATUS_LABEL[timeline.status] ?? timeline.status}</Badge>
      </div>
      <h4 className="mt16">付款单</h4>
      <Table
        columns={[
          { key: 'payment_no', label: '付款号（未知时凭此号查询，禁止重发）' },
          { key: 'amount_cents', label: '金额', render: (r) => yuan(r.amount_cents) },
          { key: 'status', label: '状态', render: (r) => <Badge tone={r.status === 'success' ? 'ok' : r.status === 'failed' ? 'bad' : 'warn'}>{STATUS_LABEL[r.status] ?? r.status}</Badge> },
          { key: 'poll_count', label: '查询次数' },
          { key: 'fail_reason', label: '失败原因' },
        ]}
        rows={timeline.payments}
      />
      <h4 className="mt16">基金承接归属（逐份额，可多条；退回按原归属逐份还原）</h4>
      <Table
        columns={[
          { key: 'payment_id', label: '付款单#' },
          { key: 'fund_id', label: '承接基金#' },
          { key: 'amount_cents', label: '份额金额', render: (r) => yuan(r.amount_cents) },
          { key: 'refunded_cents', label: '已退回', render: (r) => yuan(r.refunded_cents) },
          { key: 'status', label: '份额状态', render: (r) => STATUS_LABEL[r.status] ?? r.status },
        ]}
        rows={timeline.attribution}
      />
    </Card>
  )
}
