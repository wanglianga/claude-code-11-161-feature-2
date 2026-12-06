import React, { useEffect, useState } from 'react'
import { api, Payment, yuan, useRefresh } from '../api'
import { Badge, Card, ErrorLine, Field, Table } from '../components/ui'

interface BankRecord {
  id: number; ref_no: string; record_type: string; amount_cents: number
  declared_outcome: string; note: string
}

const OUTCOMES = [
  { v: 'success', label: '确认成功' },
  { v: 'failed', label: '明确失败' },
  { v: 'unknown', label: '暂未知（继续占款）' },
]

export default function BankPage() {
  const { tick, refresh } = useRefresh()
  const [records, setRecords] = useState<BankRecord[]>([])
  const [payments, setPayments] = useState<Payment[]>([])
  const [form, setForm] = useState({
    ref_no: '', record_type: 'payment', amount_yuan: '100',
    declared_outcome: 'unknown', note: '',
  })
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  useEffect(() => {
    api.get<BankRecord[]>('/api/bank/records').then(setRecords).catch(() => undefined)
    api.get<Payment[]>('/api/finance/payments').then(setPayments).catch(() => undefined)
  }, [tick])

  async function save() {
    setErr(null); setMsg(null)
    if (!form.ref_no) { setErr('请填写付款号/退款流水号'); return }
    try {
      await api.post('/api/bank/records', {
        ref_no: form.ref_no,
        record_type: form.record_type,
        amount_cents: Math.round(parseFloat(form.amount_yuan) * 100),
        declared_outcome: form.declared_outcome,
        note: form.note,
      })
      setMsg(form.record_type === 'refund'
        ? '退款到账已登记；财务凭该流水号确认合作方退款'
        : '虚构银行结果已登记/更正；财务须凭同一付款号查询')
      refresh()
    } catch (e: any) { setErr(e.message) }
  }

  function pick(p: Payment) {
    setForm((f) => ({
      ...f, ref_no: p.payment_no, record_type: 'payment',
      amount_yuan: String(p.amount_cents / 100),
    }))
  }

  return (
    <div className="page-grid">
      <Card title="虚构银行操作端：登记/更正付款结果或合作方退款到账（成功 / 明确失败 / 暂未知）">
        <div className="form-grid">
          <Field label="业务类型">
            <select value={form.record_type}
              onChange={(e) => setForm({ ...form, record_type: e.target.value })}>
              <option value="payment">我方付款（费用/预拨）</option>
              <option value="refund">合作方退回到账</option>
            </select>
          </Field>
          <Field label="付款号 / 退款流水号（未知后仍凭原号查，不发新号）">
            <input value={form.ref_no} onChange={(e) => setForm({ ...form, ref_no: e.target.value })} />
          </Field>
          <Field label="金额（元）">
            <input value={form.amount_yuan} onChange={(e) => setForm({ ...form, amount_yuan: e.target.value })} />
          </Field>
          <Field label="银行结果">
            <select value={form.declared_outcome}
              onChange={(e) => setForm({ ...form, declared_outcome: e.target.value })}>
              {OUTCOMES.map((o) => <option key={o.v} value={o.v}>{o.label}</option>)}
            </select>
          </Field>
          <Field label="备注（如失败原因 / 回执补登记）">
            <input value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} />
          </Field>
        </div>
        <button className="btn primary" onClick={save}>登记结果</button>
        {msg && <div className="ok-line">{msg}</div>}
        <ErrorLine message={err} />
      </Card>

      <Card title="现有付款单（点击可把付款号带入上表）">
        <Table
          columns={[
            { key: 'payment_no', label: '付款号' },
            { key: 'kind', label: '类型', render: (r: any) => r.kind === 'advance' ? '合作预拨' : '费用付款' },
            { key: 'amount_cents', label: '金额', render: (r) => yuan(r.amount_cents) },
            { key: 'status', label: '财务侧状态', render: (r) => <Badge tone={r.status === 'success' ? 'ok' : r.status === 'failed' ? 'bad' : 'warn'}>{r.status}</Badge> },
            { key: 'poll_count', label: '被查询次数' },
            { key: 'op', label: '操作', render: (r) => <button className="btn small" onClick={() => pick(r)}>带入</button> },
          ]}
          rows={payments}
        />
      </Card>

      <Card title="银行端登记记录">
        <Table
          columns={[
            { key: 'ref_no', label: '参考号' },
            { key: 'record_type', label: '类型', render: (r) => r.record_type === 'refund' ? '退回到账' : '付款' },
            { key: 'amount_cents', label: '金额', render: (r) => yuan(r.amount_cents) },
            { key: 'declared_outcome', label: '声明结果', render: (r) => <Badge tone={r.declared_outcome === 'success' ? 'ok' : r.declared_outcome === 'failed' ? 'bad' : 'warn'}>{r.declared_outcome}</Badge> },
            { key: 'note', label: '备注' },
          ]}
          rows={records}
        />
      </Card>
    </div>
  )
}
