import React, { useEffect, useMemo, useState } from 'react'
import {
  Advance, Agreement, AgreementDetail, AllocationPreview, api, ConservationReport,
  Expense, Fund, PartnerReturn, Payment, PURPOSE_LABEL, Reconciliation,
  STATUS_LABEL, yuan, useRefresh,
} from '../api'
import { Badge, Card, ErrorLine, Field, Table } from '../components/ui'

export default function FinancePage({ adminMode = false }: { adminMode?: boolean }) {
  const { tick, refresh } = useRefresh()
  const [tab, setTab] = useState('verify')
  const tabs = [
    ['verify', '到账核实'], ['funds', '基金与承接'], ['pay', '付款与查询'],
    ['partner', '合作预拨与退回'], ['refund', '真实退回'], ['conservation', '守恒与结项'],
    ...(adminMode ? [['audit', '审计日志']] : []),
  ] as const

  return (
    <div>
      <div className="tabs">
        {tabs.map(([k, label]) => (
          <button key={k} className={`tab ${tab === k ? 'active' : ''}`} onClick={() => setTab(k)}>{label}</button>
        ))}
      </div>
      {tab === 'verify' && <VerifyTab tick={tick} refresh={refresh} />}
      {tab === 'funds' && <FundsTab tick={tick} />}
      {tab === 'pay' && <PayTab tick={tick} refresh={refresh} />}
      {tab === 'partner' && <PartnerAdvanceTab tick={tick} refresh={refresh} />}
      {tab === 'refund' && <RefundTab tick={tick} refresh={refresh} />}
      {tab === 'conservation' && <ConservationTab tick={tick} refresh={refresh} />}
      {tab === 'audit' && <AuditTab tick={tick} />}
    </div>
  )
}

/* ----------------------------------------------------------- 到账核实 */
function VerifyTab({ refresh }: { tick: number; refresh: () => void }) {
  const [rows, setRows] = useState<any[]>([])
  const [err, setErr] = useState<string | null>(null)
  const load = () => api.get<any[]>('/api/finance/arrivals/pending').then(setRows).catch((e) => setErr(e.message))
  useEffect(() => { load() }, [])

  async function verify(id: number) {
    setErr(null)
    try { await api.post(`/api/finance/arrivals/${id}/verify`); refresh(); load() }
    catch (e: any) { setErr(e.message); load() }
  }

  return (
    <Card title="到账核实：金额与币种均与承诺相符才形成基金余额（不符拒绝、不入余额）">
      <Table
        columns={[
          { key: 'id', label: '#' },
          { key: 'external_ref', label: '外部流水号' },
          { key: 'notified_amount_cents', label: '到账金额', render: (r) => yuan(r.notified_amount_cents) },
          { key: 'notified_currency', label: '币种' },
          { key: 'duplicated', label: '重复通知', render: (r) => (r.duplicated ? '是（只计一笔）' : '否') },
          { key: 'status', label: '状态', render: (r) => <Badge tone={r.status === 'verified' ? 'ok' : r.status === 'rejected' ? 'bad' : 'warn'}>{STATUS_LABEL[r.status] ?? r.status}</Badge> },
          { key: 'reject_reason', label: '不符原因' },
          { key: 'op', label: '操作', render: (r) => r.status === 'pending'
            ? <button className="btn primary small" onClick={() => verify(r.id)}>核实入账</button>
            : <span className="muted-text">已处理</span> },
        ]}
        rows={rows}
      />
      <ErrorLine message={err} />
    </Card>
  )
}

/* ----------------------------------------------------------- 基金与承接预览 */
function FundsTab({ tick }: { tick: number }) {
  const [funds, setFunds] = useState<Fund[]>([])
  const [expenses, setExpenses] = useState<Expense[]>([])
  const [previewFor, setPreviewFor] = useState<number | null>(null)
  const [preview, setPreview] = useState<AllocationPreview | null>(null)

  useEffect(() => {
    api.get<Fund[]>('/api/finance/funds').then(setFunds)
    api.get<Expense[]>('/api/expenses').then(setExpenses)
  }, [tick])
  useEffect(() => {
    if (previewFor == null) { setPreview(null); return }
    api.get<AllocationPreview>(`/api/finance/expenses/${previewFor}/allocation`).then(setPreview)
  }, [previewFor, tick])

  return (
    <div className="page-grid">
      <Card title="基金总览（核可用 / 已占 / 已付 / 已退 / 冻结；逐基金守恒）">
        <Table
          columns={[
            { key: 'id', label: '基金#' },
            { key: 'donor_id', label: '捐方#' },
            { key: 'purpose_codes', label: '声明用途', render: (r) => r.purpose_codes.map((p: string) => PURPOSE_LABEL[p] ?? p).join('/') },
            { key: 'valid_from', label: '有效起' },
            { key: 'valid_to', label: '有效止' },
            { key: 'original_amount_cents', label: '原始', render: (r) => yuan(r.original_amount_cents) },
            { key: 'usable_cents', label: '可用', render: (r) => <b className="ok-text">{yuan(r.usable_cents)}</b> },
            { key: 'reserved_cents', label: '已占', render: (r) => <span className="warn-text">{yuan(r.reserved_cents)}</span> },
            { key: 'paid_cents', label: '已付', render: (r) => yuan(r.paid_cents) },
            { key: 'refunded_cents', label: '已退', render: (r) => yuan(r.refunded_cents) },
            { key: 'frozen_cents', label: '冻结', render: (r) => yuan(r.frozen_cents) },
          ]}
          rows={funds}
        />
      </Card>
      <Card title="承接预览（每只基金独立满足全部条件；不合格份额不可参与）">
        <Field label="选择已批准支出">
          <select value={previewFor ?? ''} onChange={(e) => setPreviewFor(e.target.value ? +e.target.value : null)}>
            <option value="">— 请选择 —</option>
            {expenses.filter((e) => ['approved', 'partially_paid'].includes(e.status))
              .map((e) => <option key={e.id} value={e.id}>#{e.id} {PURPOSE_LABEL[e.purpose_code]} {e.reason}（待付）</option>)}
          </select>
        </Field>
        {preview && (
          <div>
            <div className={`banner ${preview.can_pay ? 'ok' : 'warn'}`}>
              待付 {yuan(preview.needed_cents)}；合格基金可用合计 {yuan(preview.eligible_total_cents)}；
              缺口 {yuan(preview.shortfall_cents)}；
              {preview.single_fund_capable
                ? `存在可独立全额承担的基金 #${preview.single_fund_fund_id}（单基金 1 条归属）`
                : '无任一基金可独立全额（须多基金分担，多条归属）'}
              <div>{preview.reason}</div>
            </div>
            <Table
              columns={[
                { key: 'fund_id', label: '基金#' },
                { key: 'usable_cents', label: '可用', render: (r) => yuan(r.usable_cents) },
                { key: 'purpose_codes', label: '用途', render: (r) => r.purpose_codes.map((p: string) => PURPOSE_LABEL[p] ?? p).join('/') },
                { key: 'eligible', label: '是否合格', render: (r) => r.eligible
                  ? <Badge tone="ok">合格</Badge>
                  : <Badge tone="bad">不合格</Badge> },
                { key: 'ineligible_reason', label: '不合格原因' },
              ]}
              rows={preview.candidates}
            />
            <h4 className="mt16">greedy 一次锁齐方案（{preview.planned_shares.length} 条份额）</h4>
            <Table
              columns={[
                { key: 'fund_id', label: '基金#' },
                { key: 'amount_cents', label: '承接份额', render: (r) => yuan(r.amount_cents) },
              ]}
              rows={preview.planned_shares}
            />
          </div>
        )}
      </Card>
    </div>
  )
}

/* ----------------------------------------------------------- 付款与查询 */
function PayTab({ refresh }: { tick: number; refresh: () => void }) {
  const [expenses, setExpenses] = useState<Expense[]>([])
  const [payments, setPayments] = useState<Payment[]>([])
  const [sharesByPay, setSharesByPay] = useState<Record<number, any[]>>({})
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [eid, setEid] = useState<number | ''>('')
  const [outcome, setOutcome] = useState('unknown')
  const [preview, setPreview] = useState<AllocationPreview | null>(null)
  const [customShares, setCustomShares] = useState<Record<number, string>>({})

  const load = () => {
    api.get<Expense[]>('/api/expenses').then(setExpenses)
    api.get<Payment[]>('/api/finance/payments').then(setPayments)
  }
  useEffect(load, [])

  const payable = expenses.filter((e) => ['approved', 'partially_paid'].includes(e.status))
  useEffect(() => {
    if (eid === '') { setPreview(null); return }
    api.get<AllocationPreview>(`/api/finance/expenses/${eid}/allocation`).then((p) => {
      setPreview(p)
      const init: Record<number, string> = {}
      p.planned_shares.forEach((s) => { init[s.fund_id] = String(s.amount_cents / 100) })
      setCustomShares(init)
    })
  }, [eid])

  async function loadShares(paymentId: number) {
    const rows = await api.get<any[]>(`/api/finance/payments/${paymentId}/shares`)
    setSharesByPay((m) => ({ ...m, [paymentId]: rows }))
  }

  async function pay() {
    setErr(null); setMsg(null)
    if (eid === '') { setErr('请选择支出'); return }
    const shares = preview!.planned_shares.map((s) => ({
      fund_id: s.fund_id,
      amount_cents: Math.round(parseFloat(customShares[s.fund_id] || '0') * 100),
    })).filter((s) => s.amount_cents > 0)
    try {
      const p = await api.post<Payment>('/api/finance/payments', {
        expense_id: eid, sim_outcome: outcome, shares,
      })
      setMsg(`付款单 ${p.payment_no} 已创建并锁定 ${shares.length} 条份额；请在下方凭原付款号查询结果`)
      refresh(); load()
    } catch (e: any) { setErr(e.message) }
  }

  async function poll(paymentNo: string, force?: string) {
    setErr(null)
    try {
      const p = await api.post<Payment>('/api/finance/payments/poll',
        { payment_no: paymentNo, outcome: force ?? null })
      setMsg(`付款 ${p.payment_no} 当前状态：${STATUS_LABEL[p.status] ?? p.status}`)
      refresh(); load()
    } catch (e: any) { setErr(e.message) }
  }

  return (
    <div className="page-grid">
      <Card title="发起付款（财务选合法资金承接；份额须一次锁齐，禁止跨用途/虚假拆单）">
        <div className="form-grid">
          <Field label="已批准支出">
            <select value={eid} onChange={(e) => setEid(e.target.value ? +e.target.value : '')}>
              <option value="">— 请选择 —</option>
              {payable.map((e) => <option key={e.id} value={e.id}>#{e.id} {PURPOSE_LABEL[e.purpose_code]} {e.reason}</option>)}
            </select>
          </Field>
          <Field label="模拟银行预置结果">
            <select value={outcome} onChange={(e) => setOutcome(e.target.value)}>
              <option value="unknown">暂未知（占用份额，等查询）</option>
              <option value="success">确认成功</option>
              <option value="failed">明确失败（释放份额）</option>
            </select>
          </Field>
        </div>
        {preview && (
          <div className="banner warn">
            {preview.reason}（待付 {yuan(preview.needed_cents)}，单基金可独立全额：
            {preview.single_fund_capable ? `是 #${preview.single_fund_fund_id}` : '否'}）
          </div>
        )}
        {preview && preview.candidates.filter((c) => c.eligible).length > 0 && (
          <div className="share-edit">
            <b>承接份额（元，可在合格基金间调整，合计须恰等于待付）：</b>
            {preview.candidates.filter((c) => c.eligible).map((c) => (
              <label key={c.fund_id}>
                基金 #{c.fund_id}（可用 {yuan(c.usable_cents)}）
                <input className="small-input" value={customShares[c.fund_id] ?? '0'}
                  onChange={(e) => setCustomShares({ ...customShares, [c.fund_id]: e.target.value })} />
              </label>
            ))}
          </div>
        )}
        <button className="btn primary" onClick={pay}>锁定份额并生成付款单</button>
        {msg && <div className="ok-line">{msg}</div>}
        <ErrorLine message={err} />
      </Card>

      <Card title="付款单：未知继续占原份额、凭原号查询；终态查询幂等（回执丢失可反复查）">
        <Table
          columns={[
            { key: 'payment_no', label: '付款号' },
            { key: 'expense_id', label: '支出#', render: (r) => r.kind === 'advance'
              ? <Badge tone="warn">合作预拨</Badge> : String(r.expense_id ?? '—') },
            { key: 'amount_cents', label: '金额', render: (r) => yuan(r.amount_cents) },
            { key: 'status', label: '状态', render: (r) => <Badge tone={r.status === 'success' ? 'ok' : r.status === 'failed' ? 'bad' : 'warn'}>{STATUS_LABEL[r.status] ?? r.status}</Badge> },
            { key: 'poll_count', label: '查询次数' },
            {
              key: 'op', label: '操作', render: (r) => (
                <div className="btn-row">
                  <button className="btn small" onClick={() => poll(r.payment_no)}>按银行登记查询</button>
                  {['processing', 'unknown'].includes(r.status) && (
                    <>
                      <button className="btn small ok" onClick={() => poll(r.payment_no, 'success')}>查得成功</button>
                      <button className="btn small danger" onClick={() => poll(r.payment_no, 'failed')}>查得失败</button>
                    </>
                  )}
                  <button className="btn small ghost" onClick={() => loadShares(r.id)}>看归属份额</button>
                </div>
              ),
            },
          ]}
          rows={payments}
        />
        {Object.entries(sharesByPay).map(([pid, rows]) => (
          <div key={pid} className="mt16">
            <h4>付款单 #{pid} 的承接份额（{rows.length} 条归属）</h4>
            <Table
              columns={[
                { key: 'fund_id', label: '基金#' },
                { key: 'amount_cents', label: '份额', render: (r) => yuan(r.amount_cents) },
                { key: 'refunded_cents', label: '已退回', render: (r) => yuan(r.refunded_cents) },
                { key: 'status', label: '状态', render: (r) => STATUS_LABEL[r.status] ?? r.status },
              ]}
              rows={rows}
            />
          </div>
        ))}
      </Card>
    </div>
  )
}

/* ----------------------------------------------------------- 真实退回 */
function RefundTab({ refresh }: { tick: number; refresh: () => void }) {
  const [payments, setPayments] = useState<Payment[]>([])
  const [refunds, setRefunds] = useState<any[]>([])
  const [form, setForm] = useState({ payment_no: '', amount_yuan: '', reason: '' })
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const load = () => {
    api.get<Payment[]>('/api/finance/payments').then(setPayments)
    api.get<any[]>('/api/finance/refunds').then(setRefunds)
  }
  useEffect(load, [])

  async function submit() {
    setErr(null); setMsg(null)
    try {
      await api.post('/api/finance/refunds', {
        payment_no: form.payment_no,
        amount_cents: Math.round(parseFloat(form.amount_yuan) * 100),
        reason: form.reason,
      })
      setMsg('退回已按原付款归属逐份还原；单份累计不超过原份额，不会计入其他基金')
      refresh(); load()
    } catch (e: any) { setErr(e.message) }
  }

  return (
    <div className="page-grid">
      <Card title="真实退回（按原付款归属申请恢复；退款 30 元不能随手加到另一基金）">
        <div className="form-grid">
          <Field label="原付款号">
            <select value={form.payment_no} onChange={(e) => setForm({ ...form, payment_no: e.target.value })}>
              <option value="">— 选择成功付款（预拨付款请走「合作预拨与退回」） —</option>
              {payments.filter((p) => p.status === 'success' && p.kind !== 'advance')
                .map((p) => <option key={p.id} value={p.payment_no}>{p.payment_no}（{yuan(p.amount_cents)}）</option>)}
            </select>
          </Field>
          <Field label="退回金额（元）"><input value={form.amount_yuan}
            onChange={(e) => setForm({ ...form, amount_yuan: e.target.value })} /></Field>
          <Field label="退回原因"><input value={form.reason}
            onChange={(e) => setForm({ ...form, reason: e.target.value })} /></Field>
        </div>
        <button className="btn primary" onClick={submit}>按归属办理退回</button>
        {msg && <div className="ok-line">{msg}</div>}
        <ErrorLine message={err} />
      </Card>
      <Card title="退回记录">
        <Table
          columns={[
            { key: 'id', label: '#' },
            { key: 'payment_id', label: '付款单#' },
            { key: 'expense_id', label: '支出#' },
            { key: 'amount_cents', label: '退回金额', render: (r) => yuan(r.amount_cents) },
            { key: 'reason', label: '原因' },
          ]}
          rows={refunds}
        />
      </Card>
    </div>
  )
}

/* ----------------------------------------------------------- 守恒与结项 */
function ConservationTab({ refresh }: { tick: number; refresh: () => void }) {
  const [report, setReport] = useState<ConservationReport | null>(null)
  const [projects, setProjects] = useState<{ id: number; name: string; status: string }[]>([])
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const load = () => {
    api.get<ConservationReport>('/api/finance/conservation').then(setReport)
    api.get<{ id: number; name: string; status: string }[]>('/api/projects').then(setProjects)
  }
  useEffect(load, [])

  async function terminate(id: number) {
    setErr(null); setMsg(null)
    try {
      const r = await api.post<{ status: string; finalized: boolean; blockers: string[] }>(
        `/api/finance/projects/${id}/terminate`)
      setMsg(r.finalized ? '项目已结项（全部核清）' : `进入结项待办，仍有 ${r.blockers.length} 项阻塞`)
      refresh(); load()
    } catch (e: any) { setErr(e.message) }
  }

  const t = report?.totals ?? {}
  return (
    <div className="page-grid">
      <Card title="资金守恒核对（可用 + 冻结 + 已占 + 已付 = 原始金额；已退为累计流量）">
        {report && (
          <>
            <div className="stat-row">
              <Stat label="原始合计" value={yuan(t.original_amount_cents)} />
              <Stat label="核可用" value={yuan(t.usable_cents)} tone="ok" />
              <Stat label="已占" value={yuan(t.reserved_cents)} tone="warn" />
              <Stat label="已付" value={yuan(t.paid_cents)} />
              <Stat label="冻结" value={yuan(t.frozen_cents)} />
              <Stat label="已退(累计)" value={yuan(t.refunded_cents)} />
            </div>
            <div className={`banner ${report.all_balanced ? 'ok' : 'bad'}`}>
              {report.all_balanced ? '全部基金守恒平衡 ✓' : '存在守恒不平衡，必须先核账 ✗'}
            </div>
            <Table
              columns={[
                { key: 'fund_id', label: '基金#' },
                { key: 'detail', label: '恒等明细' },
                { key: 'balanced', label: '平衡', render: (r) => r.balanced ? <Badge tone="ok">是</Badge> : <Badge tone="bad">否</Badge> },
              ]}
              rows={report.funds}
            />
            {report.blockers.length > 0 && (
              <div className="banner bad">
                <b>结项阻塞待办（资金未核清不得结项）：</b>
                <ul>{report.blockers.map((b, i) => <li key={i}>{b}</li>)}</ul>
              </div>
            )}
          </>
        )}
      </Card>
      <Card title="项目结项（有未知付款/未核实到账则保待办，不强制结清）">
        <Table
          columns={[
            { key: 'id', label: '项目#' },
            { key: 'name', label: '名称' },
            { key: 'status', label: '状态', render: (r) => <Badge tone={r.status === 'terminated' ? 'ok' : 'warn'}>{STATUS_LABEL[r.status] ?? r.status}</Badge> },
            { key: 'op', label: '操作', render: (r) => <button className="btn primary" onClick={() => terminate(r.id)}>申请结项检查</button> },
          ]}
          rows={projects}
        />
        {msg && <div className="ok-line">{msg}</div>}
        <ErrorLine message={err} />
      </Card>
    </div>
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

/* ----------------------------------------------------------- 合作预拨与退回 */
function PartnerAdvanceTab({ tick, refresh }: { tick: number; refresh: () => void }) {
  const [agreements, setAgreements] = useState<Agreement[]>([])
  const [selected, setSelected] = useState<number | null>(null)
  const [detail, setDetail] = useState<AgreementDetail | null>(null)
  const [advances, setAdvances] = useState<Advance[]>([])
  const [returns, setReturns] = useState<PartnerReturn[]>([])
  const [rec, setRec] = useState<Reconciliation | null>(null)
  const [outcome, setOutcome] = useState('unknown')
  const [amountYuan, setAmountYuan] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  useEffect(() => {
    api.get<Agreement[]>('/api/partner/agreements').then((rows) => {
      setAgreements(rows)
      if (rows.length && selected == null) setSelected(rows[0].id)
    }).catch((e) => setErr(e.message))
    api.get<PartnerReturn[]>('/api/partner/returns').then(setReturns).catch(() => undefined)
  }, [tick])

  useEffect(() => {
    if (selected == null) return
    api.get<AgreementDetail>(`/api/partner/agreements/${selected}`).then(setDetail).catch((e) => setErr(e.message))
    api.get<Advance[]>(`/api/partner/agreements/${selected}/advances`).then(setAdvances).catch(() => undefined)
    api.get<Reconciliation>(`/api/partner/agreements/${selected}/reconciliation`).then(setRec).catch(() => undefined)
  }, [selected, tick])

  async function disburse() {
    setErr(null); setMsg(null)
    try {
      const body: any = { sim_outcome: outcome }
      if (amountYuan) body.amount_cents = Math.round(parseFloat(amountYuan) * 100)
      const a = await api.post<Advance>(`/api/partner/agreements/${selected}/advances`, body)
      setMsg(`预拨指令 ${a.payment_no} 已发出（基金真实转出 ${yuan(a.amount_cents)}）；请在下方凭原付款号查询结果`)
      refresh()
    } catch (e: any) { setErr(e.message) }
  }

  async function poll(paymentNo: string, force?: string) {
    setErr(null); setMsg(null)
    try {
      const p = await api.post<Payment>('/api/finance/payments/poll',
        { payment_no: paymentNo, outcome: force ?? null })
      setMsg(`预拨 ${p.payment_no} 当前状态：${STATUS_LABEL[p.status] ?? p.status}`)
      refresh()
    } catch (e: any) { setErr(e.message) }
  }

  async function confirmReturn(id: number) {
    setErr(null); setMsg(null)
    try {
      await api.post(`/api/partner/returns/${id}/confirm`)
      setMsg('退款已确认：按原预拨资金来源逐份还原基金份额')
      refresh()
    } catch (e: any) { setErr(e.message) }
  }

  if (agreements.length === 0) return <Card title="合作预拨"><p className="empty">暂无预拨协议，待主管批准</p></Card>
  const p = detail?.position

  return (
    <div className="page-grid">
      <div className="tabs">
        {agreements.map((a) => (
          <button key={a.id} className={`tab ${selected === a.id ? 'active' : ''}`}
            onClick={() => setSelected(a.id)}>
            协议#{a.id} {PURPOSE_LABEL[a.purpose_code]}（{STATUS_LABEL[a.status] ?? a.status}）
          </button>
        ))}
      </div>
      {detail && p && (
        <Card title={`协议 #${detail.agreement.id} 头寸（定额补足法：核销后补到未核销上限 ${yuan(p.unverified_limit_cents)}，受剩余已批准 ${yuan(p.remaining_approved_cents)} 约束）`}>
          <div className="stat-row">
            <Stat label="已拨（真实转出）" value={yuan(p.advanced_cents)} />
            <Stat label="已实支" value={yuan(p.spent_cents)} />
            <Stat label="已核销" value={yuan(p.verified_cents)} tone="ok" />
            <Stat label="伙伴闲置" value={yuan(p.idle_cents)} tone="warn" />
            <Stat label="未核销敞口（非损失）" value={yuan(p.unverified_cents)} tone="warn" />
            <Stat label="建议拨付" value={yuan(p.quote_cents)} />
          </div>
          <div className="ledger">
            <span>已退回 {yuan(p.returned_cents)}</span>
            <span>在途指令 {yuan(p.inflight_cents)}</span>
            <span>实支待核 {yuan(p.pending_verify_cents)}</span>
            <span>被退回待结清 {yuan(p.returned_open_cents)}</span>
          </div>
        </Card>
      )}

      <Card title="拨付预拨金（基金真实转出；核销只解释用途，不会再扣一次基金）">
        <div className="form-grid">
          <Field label="拨付金额（元，留空=定额补足建议额）">
            <input value={amountYuan} placeholder={p ? String(p.quote_cents / 100) : ''}
              onChange={(e) => setAmountYuan(e.target.value)} />
          </Field>
          <Field label="模拟银行预置结果">
            <select value={outcome} onChange={(e) => setOutcome(e.target.value)}>
              <option value="unknown">暂未知（占用额度，等查询）</option>
              <option value="success">确认成功</option>
              <option value="failed">明确失败（释放额度）</option>
            </select>
          </Field>
        </div>
        {detail && (
          <div className="banner warn">
            合格基金承接预览：
            {detail.fund_preview.map((f) => (
              <span key={f.fund_id} style={{ marginRight: 12 }}>
                基金#{f.fund_id}（可用 {yuan(f.usable_cents)}）
                {f.eligible ? ' ✓合格' : ` ✗${f.ineligible_reason}`}
              </span>
            ))}
          </div>
        )}
        <button className="btn primary" disabled={!p || p.quote_cents <= 0 && !amountYuan}
          onClick={disburse}>锁齐份额并发出预拨指令</button>
        {msg && <div className="ok-line">{msg}</div>}
        <ErrorLine message={err} />
      </Card>

      <Card title="预拨指令（未知继续占额度、凭原号查询，不得当失败再拨）">
        <Table
          columns={[
            { key: 'payment_no', label: '付款号' },
            { key: 'amount_cents', label: '金额', render: (r) => yuan(r.amount_cents) },
            { key: 'payment_status', label: '状态', render: (r) => <Badge tone={r.payment_status === 'success' ? 'ok' : r.payment_status === 'failed' ? 'bad' : 'warn'}>{STATUS_LABEL[r.payment_status] ?? r.payment_status}</Badge> },
            { key: 'poll_count', label: '查询次数' },
            {
              key: 'op', label: '操作', render: (r) => (
                <div className="btn-row">
                  <button className="btn small" onClick={() => poll(r.payment_no)}>按银行登记查询</button>
                  {['processing', 'unknown'].includes(r.payment_status) && (
                    <>
                      <button className="btn small ok" onClick={() => poll(r.payment_no, 'success')}>查得成功</button>
                      <button className="btn small danger" onClick={() => poll(r.payment_no, 'failed')}>查得失败</button>
                    </>
                  )}
                </div>
              ),
            },
          ]}
          rows={advances}
        />
      </Card>

      <Card title="合作方退款确认（每笔须有真实到账，追原预拨资金来源还原）">
        <Table
          columns={[
            { key: 'id', label: '#' },
            { key: 'external_ref', label: '流水号' },
            { key: 'amount_cents', label: '金额', render: (r) => yuan(r.amount_cents) },
            { key: 'settles_expense_id', label: '结清费用#', render: (r) => r.settles_expense_id ?? '—' },
            { key: 'status', label: '状态', render: (r) => <Badge tone={r.status === 'confirmed' ? 'ok' : r.status === 'failed' ? 'bad' : 'warn'}>{STATUS_LABEL[r.status] ?? r.status}</Badge> },
            { key: 'fail_reason', label: '失败原因' },
            { key: 'op', label: '操作', render: (r) => r.status === 'declared'
              ? <button className="btn primary small" onClick={() => confirmReturn(r.id)}>凭到账确认</button>
              : <span className="muted-text">已处理</span> },
          ]}
          rows={returns.filter((r) => r.agreement_id === selected)}
        />
      </Card>

      {rec && (
        <Card title="逐层对账（基本基金账 ↔ 合作方资金去向）">
          <div className={`banner ${rec.all_balanced ? 'ok' : 'bad'}`}>
            {rec.all_balanced ? '四层全部对上 ✓' : '存在对不上的层级，必须核账 ✗'}
          </div>
          <Table
            columns={[
              { key: 'layer', label: '层级' },
              { key: 'detail', label: '明细' },
              { key: 'balanced', label: '平衡', render: (r) => r.balanced ? <Badge tone="ok">是</Badge> : <Badge tone="bad">否</Badge> },
            ]}
            rows={rec.layers}
          />
          <h4 className="mt16">基金已付净额（按基金）</h4>
          <Table
            columns={[
              { key: 'fund_id', label: '基金#' },
              { key: 'net_paid_cents', label: '已付净额（扣除退回）', render: (r) => yuan(r.net_paid_cents) },
            ]}
            rows={rec.fund_net_by_fund}
          />
        </Card>
      )}
    </div>
  )
}

/* ----------------------------------------------------------- 审计日志 */
function AuditTab({ tick }: { tick: number }) {
  const [rows, setRows] = useState<any[]>([])
  useEffect(() => { api.get<any[]>('/api/admin/audit').then(setRows).catch(() => undefined) }, [tick])
  return (
    <Card title="审计日志（全部关键操作留痕，历史不可删除）">
      <Table
        columns={[
          { key: 'id', label: '#' },
          { key: 'actor_id', label: '操作人#' },
          { key: 'action', label: '动作' },
          { key: 'detail', label: '明细', render: (r) => <code>{JSON.stringify(r.detail)}</code> },
          { key: 'created_at', label: '时间' },
        ]}
        rows={rows}
      />
    </Card>
  )
}
