import React, { useEffect, useState } from 'react'
import {
  Agreement, AgreementDetail, api, Plan, PURPOSE_LABEL, PURPOSES,
  STATUS_LABEL, User, yuan, useRefresh,
} from '../api'
import { Badge, Card, ErrorLine, Field, Table } from '../components/ui'

/** 主管端：批准伙伴/用途/支付计划/未核销上限，终止合作与未核销责任登记 */
export default function SupervisorPage() {
  const { tick, refresh } = useRefresh()
  const [agreements, setAgreements] = useState<Agreement[]>([])
  const [selected, setSelected] = useState<number | null>(null)
  const [detail, setDetail] = useState<AgreementDetail | null>(null)
  const [plans, setPlans] = useState<Plan[]>([])
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    api.get<Agreement[]>('/api/partner/agreements').then(setAgreements).catch((e) => setErr(e.message))
  }, [tick])
  useEffect(() => {
    if (selected == null) { setDetail(null); setPlans([]); return }
    api.get<AgreementDetail>(`/api/partner/agreements/${selected}`).then(setDetail).catch((e) => setErr(e.message))
    api.get<Plan[]>(`/api/partner/agreements/${selected}/plans`).then(setPlans).catch(() => undefined)
  }, [selected, tick])

  return (
    <div className="page-grid">
      <NewAgreementCard onDone={refresh} />
      <Card title="预拨协议（主管批准：伙伴 / 活动用途 / 已批准总额 / 未核销预拨上限；本平台采用定额补足法）">
        <Table
          columns={[
            { key: 'id', label: '协议#' },
            { key: 'partner_id', label: '合作方#' },
            { key: 'purpose_code', label: '活动用途', render: (r) => PURPOSE_LABEL[r.purpose_code] },
            { key: 'activity_start', label: '活动期', render: (r) => `${r.activity_start} ~ ${r.activity_end}` },
            { key: 'approved_total_cents', label: '已批准总额', render: (r) => yuan(r.approved_total_cents) },
            { key: 'unverified_limit_cents', label: '未核销上限', render: (r) => yuan(r.unverified_limit_cents) },
            { key: 'status', label: '状态', render: (r) => <Badge tone={r.status === 'active' ? 'ok' : r.status === 'closed' ? 'muted' : 'warn'}>{STATUS_LABEL[r.status] ?? r.status}</Badge> },
            { key: 'op', label: '操作', render: (r) => <button className="btn small" onClick={() => setSelected(r.id)}>额度与计划</button> },
          ]}
          rows={agreements}
        />
        <ErrorLine message={err} />
      </Card>
      {detail && (
        <>
          <PositionCard detail={detail} />
          <PlansCard agreementId={detail.agreement.id} plans={plans}
            purpose={detail.agreement.purpose_code} onDone={refresh} />
          <TerminateCard detail={detail} onDone={refresh} />
        </>
      )}
    </div>
  )
}

function NewAgreementCard({ onDone }: { onDone: () => void }) {
  const [users, setUsers] = useState<User[]>([])
  const [projects, setProjects] = useState<{ id: number; name: string }[]>([])
  const [form, setForm] = useState({
    project_id: 2, partner_id: 0, purpose_code: 'venue',
    total_yuan: '180', limit_yuan: '120',
    activity_start: '2026-03-01', activity_end: '2026-03-31',
  })
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  useEffect(() => {
    api.get<User[]>('/api/users').then((us) => {
      setUsers(us)
      const p = us.find((u) => u.role === 'partner')
      if (p) setForm((f) => ({ ...f, partner_id: f.partner_id || p.id }))
    })
    api.get<{ id: number; name: string }[]>('/api/projects').then(setProjects)
  }, [])

  async function submit() {
    setErr(null); setMsg(null)
    try {
      await api.post('/api/partner/agreements', {
        project_id: form.project_id, partner_id: form.partner_id,
        purpose_code: form.purpose_code,
        approved_total_cents: Math.round(parseFloat(form.total_yuan) * 100),
        unverified_limit_cents: Math.round(parseFloat(form.limit_yuan) * 100),
        activity_start: form.activity_start, activity_end: form.activity_end,
      })
      setMsg('协议已批准：财务可按定额补足法拨付（未核销上限与批准总额双重约束）')
      onDone()
    } catch (e: any) { setErr(e.message) }
  }

  return (
    <Card title="批准新预拨协议（未核销上限 ≤ 已批准总额；合作方未交证据不能继续取款）">
      <div className="form-grid">
        <Field label="项目">
          <select value={form.project_id} onChange={(e) => setForm({ ...form, project_id: +e.target.value })}>
            {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </Field>
        <Field label="合作机构">
          <select value={form.partner_id} onChange={(e) => setForm({ ...form, partner_id: +e.target.value })}>
            {users.filter((u) => u.role === 'partner').map((u) => (
              <option key={u.id} value={u.id}>{u.display_name}</option>
            ))}
          </select>
        </Field>
        <Field label="活动用途">
          <select value={form.purpose_code} onChange={(e) => setForm({ ...form, purpose_code: e.target.value })}>
            {PURPOSES.map((p) => <option key={p} value={p}>{PURPOSE_LABEL[p]}</option>)}
          </select>
        </Field>
        <Field label="已批准总额（元）"><input value={form.total_yuan}
          onChange={(e) => setForm({ ...form, total_yuan: e.target.value })} /></Field>
        <Field label="未核销预拨上限（元）"><input value={form.limit_yuan}
          onChange={(e) => setForm({ ...form, limit_yuan: e.target.value })} /></Field>
        <Field label="活动起始"><input type="date" value={form.activity_start}
          onChange={(e) => setForm({ ...form, activity_start: e.target.value })} /></Field>
        <Field label="活动截止"><input type="date" value={form.activity_end}
          onChange={(e) => setForm({ ...form, activity_end: e.target.value })} /></Field>
      </div>
      <button className="btn primary" onClick={submit}>批准协议</button>
      {msg && <div className="ok-line">{msg}</div>}
      <ErrorLine message={err} />
    </Card>
  )
}

function PositionCard({ detail }: { detail: AgreementDetail }) {
  const p = detail.position
  return (
    <Card title={`协议 #${detail.agreement.id} 资金头寸（未核销 ${yuan(p.unverified_cents)} 是敞口而非损失，上限 ${yuan(p.unverified_limit_cents)}）`}>
      <div className="stat-row">
        <Stat label="已拨（真实转出）" value={yuan(p.advanced_cents)} />
        <Stat label="已实支" value={yuan(p.spent_cents)} />
        <Stat label="已核销" value={yuan(p.verified_cents)} tone="ok" />
        <Stat label="伙伴闲置（在手未用）" value={yuan(p.idle_cents)} tone="warn" />
        <Stat label="未核销敞口" value={yuan(p.unverified_cents)} tone="warn" />
        <Stat label="剩余已批准" value={yuan(p.remaining_approved_cents)} />
        <Stat label="已退回" value={yuan(p.returned_cents)} />
        <Stat label="在途指令" value={yuan(p.inflight_cents)} />
      </div>
      <div className="ledger">
        <span>实支待核 {yuan(p.pending_verify_cents)}</span>
        <span>被退回待结清 {yuan(p.returned_open_cents)}</span>
        <span>建议下次拨付（定额补足）{yuan(p.quote_cents)}</span>
      </div>
    </Card>
  )
}

function Stat({ label, value, tone }: { label: string; value: string; tone?: 'ok' | 'warn' }) {
  return (
    <div className="stat-box">
      <div className="stat-title">{label}</div>
      <div className={`stat-num ${tone === 'ok' ? 'ok-text' : tone === 'warn' ? 'warn-text' : ''}`}>{value}</div>
    </div>
  )
}

function PlansCard({ agreementId, plans, purpose, onDone }: {
  agreementId: number; plans: Plan[]; purpose: string; onDone: () => void
}) {
  const [form, setForm] = useState({ planned_date: '2026-03-02', amount_yuan: '60', note: '' })
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  async function add() {
    setErr(null); setMsg(null)
    try {
      await api.post(`/api/partner/agreements/${agreementId}/plans`, {
        planned_date: form.planned_date,
        amount_cents: Math.round(parseFloat(form.amount_yuan) * 100),
        note: form.note,
      })
      setMsg('支付计划已批准，作为核销员核对基准')
      onDone()
    } catch (e: any) { setErr(e.message) }
  }
  async function cancel(id: number) {
    setErr(null)
    try { await api.post(`/api/partner/plans/${id}/cancel`); onDone() }
    catch (e: any) { setErr(e.message) }
  }

  return (
    <Card title="未来支付计划（计划取消但钱已拨的，未核销余额仍须核清）">
      <Table
        columns={[
          { key: 'id', label: '计划#' },
          { key: 'planned_date', label: '计划支付日' },
          { key: 'purpose_code', label: '用途', render: (r) => PURPOSE_LABEL[r.purpose_code] },
          { key: 'amount_cents', label: '计划金额', render: (r) => yuan(r.amount_cents) },
          { key: 'note', label: '说明' },
          { key: 'status', label: '状态', render: (r) => <Badge tone={r.status === 'cancelled' ? 'bad' : 'ok'}>{STATUS_LABEL[r.status] ?? r.status}</Badge> },
          { key: 'op', label: '操作', render: (r) => r.status === 'approved'
            ? <button className="btn danger small" onClick={() => cancel(r.id)}>取消计划</button>
            : <span className="muted-text">—</span> },
        ]}
        rows={plans}
      />
      <div className="form-grid mt16">
        <Field label="计划支付日"><input type="date" value={form.planned_date}
          onChange={(e) => setForm({ ...form, planned_date: e.target.value })} /></Field>
        <Field label={`金额（元，用途固定为 ${PURPOSE_LABEL[purpose]}）`}>
          <input value={form.amount_yuan} onChange={(e) => setForm({ ...form, amount_yuan: e.target.value })} />
        </Field>
        <Field label="说明"><input value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} /></Field>
      </div>
      <button className="btn primary" onClick={add}>批准计划</button>
      {msg && <div className="ok-line">{msg}</div>}
      <ErrorLine message={err} />
    </Card>
  )
}

function TerminateCard({ detail, onDone }: { detail: AgreementDetail; onDone: () => void }) {
  const [form, setForm] = useState({ responsible: '', deadline: '' })
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const a = detail.agreement

  async function terminate() {
    setErr(null); setMsg(null)
    try {
      const r = await api.post<{ status: string; finalized: boolean; blockers: string[] }>(
        `/api/partner/agreements/${a.id}/terminate`, form)
      setMsg(r.finalized ? '合作已终止结清（全部核清）'
        : `进入终止待办：${r.blockers.length} 项待核清（已停止新预拨）`)
      onDone()
    } catch (e: any) { setErr(e.message) }
  }

  if (a.status === 'closed') {
    return <Card title="终止合作"><div className="banner ok">本协议已终止结清，全部资金核清。</div></Card>
  }
  return (
    <Card title="终止合作（停止新预拨；查在途指令、伙伴未用款与未知退款；未核销须责任人与截止说明）">
      {a.terminate_responsible && (
        <div className="banner warn">
          已登记：责任人 {a.terminate_responsible}；截止说明 {a.terminate_deadline}
        </div>
      )}
      <div className="form-grid">
        <Field label="未核销责任人"><input value={form.responsible}
          onChange={(e) => setForm({ ...form, responsible: e.target.value })} /></Field>
        <Field label="截止说明"><input value={form.deadline}
          onChange={(e) => setForm({ ...form, deadline: e.target.value })} /></Field>
      </div>
      <button className="btn danger" onClick={terminate}>申请终止合作检查</button>
      {msg && <div className="ok-line">{msg}</div>}
      <ErrorLine message={err} />
    </Card>
  )
}
