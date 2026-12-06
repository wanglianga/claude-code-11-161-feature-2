import React, { useEffect, useState } from 'react'
import { api, PURPOSES, PURPOSE_LABEL, yuan, useRefresh } from '../api'
import { Badge, Card, ErrorLine, Field, Table } from '../components/ui'

interface DonorView {
  me: { id: number; display_name: string }
  arrivals: {
    external_ref: string; amount_cents: number; currency: string
    status: string; duplicated: boolean; reject_reason: string
  }[]
  funds: {
    fund_id: number; purpose_codes: string[]; valid_from: string; valid_to: string
    original_amount_cents: number; usable_cents: number; frozen_cents: number
    reserved_cents: number; paid_cents: number; refunded_cents: number
    frozen_reason: string
  }[]
  public_expenses: {
    expense_id: number; purpose_code: string; reason: string
    service_date: string; amount_cents: number; status: string
  }[]
  my_shares: {
    fund_id: number; expense_id: number; amount_cents: number
    refunded_cents: number; status: string
  }[]
}

export default function DonorPage() {
  const { tick, refresh } = useRefresh()
  const [view, setView] = useState<DonorView | null>(null)
  const [projects, setProjects] = useState<{ id: number; name: string }[]>([])
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.get<DonorView>('/api/donor/view').then(setView).catch((e) => setError(e.message))
    api.get<{ id: number; name: string }[]>('/api/projects').then(setProjects)
  }, [tick])

  if (!view) return <ErrorLine message={error ?? '加载中…'} />

  return (
    <div className="page-grid">
      <CommitmentForm projects={projects} onDone={refresh} />
      <ArrivalForm onDone={refresh} />
      <Card title="我的到账（承诺≠到账，核实后才形成余额）">
        <Table
          columns={[
            { key: 'external_ref', label: '外部流水号' },
            { key: 'amount_cents', label: '到账金额', render: (r) => yuan(r.amount_cents) },
            { key: 'currency', label: '币种' },
            {
              key: 'status', label: '状态', render: (r) => (
                <Badge tone={r.status === 'verified' ? 'ok' : r.status === 'rejected' ? 'bad' : 'warn'}>
                  {r.status}{r.duplicated ? '（重复通知只计一笔）' : ''}
                </Badge>
              ),
            },
            { key: 'reject_reason', label: '不符原因' },
          ]}
          rows={view.arrivals}
        />
      </Card>

      <Card title="我的基金与条件（整数分，逐基金独立判定，不与他人合并取宽）">
        <div className="stat-row">
          {view.funds.map((f) => (
            <div key={f.fund_id} className="stat-box" style={{ gridColumn: 'span 2' }}>
              <div className="stat-title">基金 #{f.fund_id} · 用途 {f.purpose_codes.map((p) => PURPOSE_LABEL[p] ?? p).join('/')}</div>
              <div className="stat-num">{yuan(f.original_amount_cents)}</div>
              <div className="stat-sub">
                有效 {f.valid_from} ~ {f.valid_to}
              </div>
              <div className="ledger">
                <span>可用 {yuan(f.usable_cents)}</span>
                <span>已占 {yuan(f.reserved_cents)}</span>
                <span>已付 {yuan(f.paid_cents)}</span>
                <span>已退 {yuan(f.refunded_cents)}</span>
                <span>冻结 {yuan(f.frozen_cents)}</span>
              </div>
              {f.frozen_cents > 0 && (
                <div className="warn-line">捐方改意冻结：{f.frozen_reason}（历史出款保留，未用余额转人工协商）</div>
              )}
              <FundActions fundId={f.fund_id} used={f.reserved_cents + f.paid_cents > 0}
                frozen={f.frozen_cents > 0} onDone={refresh} />
            </div>
          ))}
        </div>
      </Card>

      <Card title="我的钱用在了哪些获准公开的用途（看不到收款主体/受助名单与其他捐方）">
        <Table
          columns={[
            { key: 'expense_id', label: '支出#' },
            { key: 'purpose_code', label: '用途', render: (r) => PURPOSE_LABEL[r.purpose_code] },
            { key: 'reason', label: '事由（公开版）' },
            { key: 'service_date', label: '服务日期' },
            { key: 'amount_cents', label: '支出金额', render: (r) => yuan(r.amount_cents) },
            { key: 'status', label: '状态' },
          ]}
          rows={view.public_expenses}
        />
        <h4 className="mt16">本捐方承接份额（按基金/支出）</h4>
        <Table
          columns={[
            { key: 'fund_id', label: '基金#' },
            { key: 'expense_id', label: '支出#' },
            { key: 'amount_cents', label: '承接金额', render: (r) => yuan(r.amount_cents) },
            { key: 'refunded_cents', label: '其中已退回', render: (r) => yuan(r.refunded_cents) },
            { key: 'status', label: '份额状态' },
          ]}
          rows={view.my_shares}
        />
      </Card>
    </div>
  )
}

function CommitmentForm({ projects, onDone }: { projects: { id: number; name: string }[]; onDone: () => void }) {
  const [form, setForm] = useState({
    project_id: 1, amount_yuan: '50', purpose_codes: ['meal'],
    valid_from: '2026-01-01', valid_to: '2026-12-31', note: '',
  })
  const [msg, setMsg] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)

  async function submit() {
    setErr(null); setMsg(null)
    try {
      await api.post('/api/donor/commitments', {
        ...form,
        amount_cents: Math.round(parseFloat(form.amount_yuan) * 100),
      })
      setMsg('承诺已登记（承诺不形成余额，须到账并经财务核实）')
      onDone()
    } catch (e: any) { setErr(e.message) }
  }

  return (
    <Card title="① 登记捐赠承诺（声明项目/用途/有效日期/币种金额）">
      <div className="form-grid">
        <Field label="项目">
          <select value={form.project_id} onChange={(e) => setForm({ ...form, project_id: +e.target.value })}>
            {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </Field>
        <Field label="承诺金额（元，提交转整数分）">
          <input value={form.amount_yuan} onChange={(e) => setForm({ ...form, amount_yuan: e.target.value })} />
        </Field>
        <Field label="允许用途（可多选，逐基金独立生效）">
          <div className="checks">
            {PURPOSES.map((p) => (
              <label key={p}>
                <input type="checkbox" checked={form.purpose_codes.includes(p)}
                  onChange={(e) => setForm({
                    ...form,
                    purpose_codes: e.target.checked
                      ? [...form.purpose_codes, p]
                      : form.purpose_codes.filter((x) => x !== p),
                  })} />
                {PURPOSE_LABEL[p]}
              </label>
            ))}
          </div>
        </Field>
        <Field label="有效支出起始日"><input type="date" value={form.valid_from}
          onChange={(e) => setForm({ ...form, valid_from: e.target.value })} /></Field>
        <Field label="有效支出截止日"><input type="date" value={form.valid_to}
          onChange={(e) => setForm({ ...form, valid_to: e.target.value })} /></Field>
        <Field label="备注"><input value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} /></Field>
      </div>
      <button className="btn primary" onClick={submit}>提交承诺</button>
      {msg && <div className="ok-line">{msg}</div>}
      <ErrorLine message={err} />
    </Card>
  )
}

function ArrivalForm({ onDone }: { onDone: () => void }) {
  const [commitments, setCommitments] = useState<any[]>([])
  const [form, setForm] = useState({
    commitment_id: 0, external_ref: `ARR-${Date.now()}`,
    amount_yuan: '50', currency: 'CNY', arrived_at: '2026-02-01',
  })
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  useEffect(() => {
    api.get<any[]>('/api/donor/commitments').then((cs) => {
      setCommitments(cs)
      if (cs.length && !form.commitment_id) setForm((f) => ({ ...f, commitment_id: cs[0].id }))
    })
  }, [])

  async function submit() {
    setErr(null); setMsg(null)
    try {
      await api.post('/api/donor/arrivals', {
        commitment_id: form.commitment_id, external_ref: form.external_ref,
        notified_amount_cents: Math.round(parseFloat(form.amount_yuan) * 100),
        notified_currency: form.currency, arrived_at: form.arrived_at,
      })
      setMsg('到账通知已提交，等待财务核实金额与币种；相同流水号重复通知只计一笔')
      onDone()
    } catch (e: any) { setErr(e.message) }
  }

  return (
    <Card title="② 提报到账通知（金额/币种核实通过才入账）">
      <div className="form-grid">
        <Field label="对应承诺">
          <select value={form.commitment_id} onChange={(e) => setForm({ ...form, commitment_id: +e.target.value })}>
            {commitments.map((c) => (
              <option key={c.id} value={c.id}>
                承诺#{c.id} {yuan(c.amount_cents)} / {c.purpose_codes.map((p: string) => PURPOSE_LABEL[p]).join(',')}
              </option>
            ))}
          </select>
        </Field>
        <Field label="银行外部流水号（唯一，重复幂等）">
          <input value={form.external_ref} onChange={(e) => setForm({ ...form, external_ref: e.target.value })} />
        </Field>
        <Field label="实际到账金额（元）">
          <input value={form.amount_yuan} onChange={(e) => setForm({ ...form, amount_yuan: e.target.value })} />
        </Field>
        <Field label="币种">
          <select value={form.currency} onChange={(e) => setForm({ ...form, currency: e.target.value })}>
            <option>CNY</option><option>USD</option>
          </select>
        </Field>
        <Field label="到账日期"><input type="date" value={form.arrived_at}
          onChange={(e) => setForm({ ...form, arrived_at: e.target.value })} /></Field>
      </div>
      <button className="btn primary" onClick={submit}>提报到账</button>
      {msg && <div className="ok-line">{msg}</div>}
      <ErrorLine message={err} />
    </Card>
  )
}

function FundActions({ fundId, used, frozen, onDone }: {
  fundId: number; used: boolean; frozen: boolean; onDone: () => void
}) {
  const [purposes, setPurposes] = useState<string[]>(['meal'])
  const [reason, setReason] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  async function correct() {
    setErr(null); setMsg(null)
    try {
      await api.post('/api/donor/funds/correct-purpose', { fund_id: fundId, purpose_codes: purposes })
      setMsg('用途已更正（仅付款前有效，已发生占用/付款则不可改）'); onDone()
    } catch (e: any) { setErr(e.message) }
  }
  async function freeze() {
    setErr(null); setMsg(null)
    if (!reason) { setErr('请填写改意原因'); return }
    try {
      await api.post('/api/donor/funds/freeze', { fund_id: fundId, reason })
      setMsg('未用余额已冻结转人工协商，历史出款与记录均保留'); onDone()
    } catch (e: any) { setErr(e.message) }
  }

  return (
    <div className="action-box">
      {!frozen && (
        <>
          <div className="checks">
            {PURPOSES.map((p) => (
              <label key={p}>
                <input type="checkbox" checked={purposes.includes(p)}
                  onChange={(e) => setPurposes(e.target.checked
                    ? [...purposes, p] : purposes.filter((x) => x !== p))} />
                {PURPOSE_LABEL[p]}
              </label>
            ))}
          </div>
          <button className="btn" onClick={correct} disabled={used}>
            {used ? '用途更正（已付款，锁定）' : '付款前更正用途'}
          </button>
          <input placeholder="改意原因（人工协商）" value={reason} onChange={(e) => setReason(e.target.value)} />
          <button className="btn warn" onClick={freeze}>捐方改意：冻结未用余额</button>
        </>
      )}
      {msg && <div className="ok-line">{msg}</div>}
      <ErrorLine message={err} />
    </div>
  )
}
