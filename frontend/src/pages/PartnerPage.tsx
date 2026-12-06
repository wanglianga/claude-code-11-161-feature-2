import React, { useEffect, useState } from 'react'
import {
  Agreement, AgreementDetail, api, PartnerExpense, PartnerReturn, Plan,
  PURPOSE_LABEL, STATUS_LABEL, Voucher, yuan, useRefresh,
} from '../api'
import { Badge, Card, ErrorLine, Field, Table } from '../components/ui'

/** 合作机构端：登记真实支出与凭证、补证、换合格支出、声明退款 */
export default function PartnerPage() {
  const { tick, refresh } = useRefresh()
  const [agreements, setAgreements] = useState<Agreement[]>([])
  const [selected, setSelected] = useState<number | null>(null)
  const [detail, setDetail] = useState<AgreementDetail | null>(null)
  const [plans, setPlans] = useState<Plan[]>([])
  const [expenses, setExpenses] = useState<PartnerExpense[]>([])
  const [vouchers, setVouchers] = useState<Voucher[]>([])
  const [returns, setReturns] = useState<PartnerReturn[]>([])
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    api.get<Agreement[]>('/api/partner/agreements').then((rows) => {
      setAgreements(rows)
      if (rows.length && selected == null) setSelected(rows[0].id)
    }).catch((e) => setErr(e.message))
    api.get<Voucher[]>('/api/partner/vouchers').then(setVouchers).catch(() => undefined)
    api.get<PartnerReturn[]>('/api/partner/returns/mine').then(setReturns).catch(() => undefined)
  }, [tick])

  useEffect(() => {
    if (selected == null) return
    api.get<AgreementDetail>(`/api/partner/agreements/${selected}`).then(setDetail).catch((e) => setErr(e.message))
    api.get<Plan[]>(`/api/partner/agreements/${selected}/plans`).then(setPlans).catch(() => undefined)
    api.get<PartnerExpense[]>(`/api/partner/expenses?agreement_id=${selected}`).then(setExpenses).catch(() => undefined)
  }, [selected, tick])

  if (agreements.length === 0) {
    return <Card title="合作机构端"><p className="empty">暂无本机构的预拨协议，请等待主管批准</p></Card>
  }
  const activePlans = plans.filter((p) => p.status === 'approved')
  const returnedExpenses = expenses.filter((e) => e.status === 'returned')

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
      {detail && <PositionBanner detail={detail} />}
      <ErrorLine message={err} />
      {detail && (
        <div className="page-grid">
          <VoucherCard vouchers={vouchers} onDone={refresh} />
          <ExpenseFormCard agreementId={detail.agreement.id}
            purpose={detail.agreement.purpose_code}
            status={detail.agreement.status}
            plans={activePlans} vouchers={vouchers}
            returnedExpenses={returnedExpenses} onDone={refresh} />
          <ExpenseListCard expenses={expenses} vouchers={vouchers} onDone={refresh} />
          <ReturnCard agreementId={detail.agreement.id} returns={returns}
            returnedExpenses={returnedExpenses} onDone={refresh} />
        </div>
      )}
    </div>
  )
}

function PositionBanner({ detail }: { detail: AgreementDetail }) {
  const p = detail.position
  return (
    <Card title={`资金头寸 · 已拨 ${yuan(p.advanced_cents)}（未核销 ${yuan(p.unverified_cents)} / 上限 ${yuan(p.unverified_limit_cents)}，是敞口不是损失）`}>
      <div className="stat-row">
        <Box label="已拨到手" value={yuan(p.advanced_cents)} />
        <Box label="已实支（付给供应商）" value={yuan(p.spent_cents)} />
        <Box label="已核销" value={yuan(p.verified_cents)} tone="ok" />
        <Box label="在手闲置" value={yuan(p.idle_cents)} tone="warn" />
        <Box label="实支待核" value={yuan(p.pending_verify_cents)} tone="warn" />
        <Box label="被退回待结清" value={yuan(p.returned_open_cents)} tone="warn" />
        <Box label="已退回我方" value={yuan(p.returned_cents)} />
      </div>
    </Card>
  )
}

function Box({ label, value, tone }: { label: string; value: string; tone?: 'ok' | 'warn' }) {
  return (
    <div className="stat-box">
      <div className="stat-title">{label}</div>
      <div className={`stat-num ${tone === 'ok' ? 'ok-text' : tone === 'warn' ? 'warn-text' : ''}`}>{value}</div>
    </div>
  )
}

/* ----------------------------------------------------------- 凭证登记 */
function VoucherCard({ vouchers, onDone }: { vouchers: Voucher[]; onDone: () => void }) {
  const [form, setForm] = useState({ voucher_no: '', issuer: '', amount_yuan: '60', issued_date: '2026-03-01', note: '' })
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  async function submit() {
    setErr(null); setMsg(null)
    if (!form.voucher_no || !form.issuer) { setErr('请填写凭证号与开票方'); return }
    try {
      await api.post('/api/partner/vouchers', {
        voucher_no: form.voucher_no, issuer: form.issuer,
        total_amount_cents: Math.round(parseFloat(form.amount_yuan) * 100),
        issued_date: form.issued_date, note: form.note,
      })
      setMsg(`凭证 ${form.voucher_no} 已登记（凭证号唯一，是核销员核对的原凭证身份）`)
      setForm({ ...form, voucher_no: '' })
      onDone()
    } catch (e: any) { setErr(e.message) }
  }

  return (
    <Card title="原始凭证（一张凭证可拆用到多笔费用；已核销部分任何活动都不得重用）">
      <div className="form-grid">
        <Field label="凭证号（唯一身份）"><input value={form.voucher_no}
          onChange={(e) => setForm({ ...form, voucher_no: e.target.value })} /></Field>
        <Field label="开票方/供应商"><input value={form.issuer}
          onChange={(e) => setForm({ ...form, issuer: e.target.value })} /></Field>
        <Field label="票面金额（元）"><input value={form.amount_yuan}
          onChange={(e) => setForm({ ...form, amount_yuan: e.target.value })} /></Field>
        <Field label="开票日期"><input type="date" value={form.issued_date}
          onChange={(e) => setForm({ ...form, issued_date: e.target.value })} /></Field>
      </div>
      <button className="btn primary" onClick={submit}>登记凭证</button>
      {msg && <div className="ok-line">{msg}</div>}
      <ErrorLine message={err} />
      <Table
        columns={[
          { key: 'voucher_no', label: '凭证号' },
          { key: 'issuer', label: '开票方' },
          { key: 'total_amount_cents', label: '票面', render: (r) => yuan(r.total_amount_cents) },
          { key: 'used_cents', label: '已占用/消耗', render: (r) => yuan(r.used_cents) },
          { key: 'available_cents', label: '可用余额', render: (r) => <b className="ok-text">{yuan(r.available_cents)}</b> },
          { key: 'issued_date', label: '开票日' },
        ]}
        rows={vouchers}
      />
    </Card>
  )
}

/* ----------------------------------------------------------- 登记真实支出 */
function ExpenseFormCard({ agreementId, purpose, status, plans, vouchers, returnedExpenses, onDone }: {
  agreementId: number; purpose: string; status: string; plans: Plan[]
  vouchers: Voucher[]; returnedExpenses: PartnerExpense[]; onDone: () => void
}) {
  const [form, setForm] = useState({
    amount_yuan: '60', spent_date: '2026-03-02', payee: '', note: '',
    plan_id: 0, replaces_id: 0,
  })
  const [apps, setApps] = useState<{ voucher_no: string; amount_yuan: string }[]>([])
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  async function submit() {
    setErr(null); setMsg(null)
    if (!form.payee) { setErr('请填写实际收款供应商'); return }
    try {
      await api.post('/api/partner/expenses', {
        agreement_id: agreementId, purpose_code: purpose,
        amount_cents: Math.round(parseFloat(form.amount_yuan) * 100),
        spent_date: form.spent_date, payee: form.payee, note: form.note,
        plan_id: form.plan_id || null,
        replaces_id: form.replaces_id || null,
        voucher_apps: apps.filter((a) => a.voucher_no && a.amount_yuan)
          .map((a) => ({ voucher_no: a.voucher_no, amount_cents: Math.round(parseFloat(a.amount_yuan) * 100) })),
      })
      setMsg('支出已登记为实支待核；凭证未齐不会自动合规，待核销员逐项审查')
      setApps([])
      onDone()
    } catch (e: any) { setErr(e.message) }
  }

  return (
    <Card title={`登记真实支出（预拨金支付，不垫资；用途固定 ${PURPOSE_LABEL[purpose]}；可由多张凭证支持）`}>
      {status !== 'active' && <div className="banner warn">协议已停止新预拨，仅可登记支出与补证以核清余额。</div>}
      <div className="form-grid">
        <Field label="金额（元）"><input value={form.amount_yuan}
          onChange={(e) => setForm({ ...form, amount_yuan: e.target.value })} /></Field>
        <Field label="实际支出日期"><input type="date" value={form.spent_date}
          onChange={(e) => setForm({ ...form, spent_date: e.target.value })} /></Field>
        <Field label="收款供应商"><input value={form.payee}
          onChange={(e) => setForm({ ...form, payee: e.target.value })} /></Field>
        <Field label="对应支付计划（可选）">
          <select value={form.plan_id} onChange={(e) => setForm({ ...form, plan_id: +e.target.value })}>
            <option value={0}>— 不关联 —</option>
            {plans.map((p) => <option key={p.id} value={p.id}>计划#{p.id} {p.planned_date} {yuan(p.amount_cents)}</option>)}
          </select>
        </Field>
        <Field label="替代被退回费用（换合格支出，可选）">
          <select value={form.replaces_id} onChange={(e) => setForm({ ...form, replaces_id: +e.target.value })}>
            <option value={0}>— 不替代 —</option>
            {returnedExpenses.map((x) => <option key={x.id} value={x.id}>费用#{x.id} {yuan(x.amount_cents)}</option>)}
          </select>
        </Field>
        <Field label="备注"><input value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} /></Field>
      </div>
      <h4>贴凭证（可多张；合计不足额则保实支待核）</h4>
      {apps.map((a, i) => (
        <div className="share-edit" key={i}>
          <select value={a.voucher_no} onChange={(e) => setApps(apps.map((x, j) => j === i ? { ...x, voucher_no: e.target.value } : x))}>
            <option value="">— 选择凭证 —</option>
            {vouchers.map((v) => (
              <option key={v.id} value={v.voucher_no}>
                {v.voucher_no}（{v.issuer}，可用 {yuan(v.available_cents)}）
              </option>
            ))}
          </select>
          <input className="small-input" placeholder="金额（元）" value={a.amount_yuan}
            onChange={(e) => setApps(apps.map((x, j) => j === i ? { ...x, amount_yuan: e.target.value } : x))} />
          <button className="btn small danger" onClick={() => setApps(apps.filter((_, j) => j !== i))}>移除</button>
        </div>
      ))}
      <div className="btn-row">
        <button className="btn small" onClick={() => setApps([...apps, { voucher_no: '', amount_yuan: '' }])}>+ 加一张凭证</button>
        <button className="btn primary" onClick={submit}>登记支出（实支待核）</button>
      </div>
      {msg && <div className="ok-line">{msg}</div>}
      <ErrorLine message={err} />
    </Card>
  )
}

/* ----------------------------------------------------------- 支出清单与补证 */
function ExpenseListCard({ expenses, vouchers, onDone }: {
  expenses: PartnerExpense[]; vouchers: Voucher[]; onDone: () => void
}) {
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [suppFor, setSuppFor] = useState<number | null>(null)
  const [supp, setSupp] = useState({ voucher_no: '', amount_yuan: '' })

  async function resubmit(id: number) {
    setErr(null); setMsg(null)
    try { await api.post(`/api/partner/expenses/${id}/resubmit`); setMsg('已重新送核'); onDone() }
    catch (e: any) { setErr(e.message) }
  }
  async function supplement(id: number) {
    setErr(null); setMsg(null)
    try {
      await api.post(`/api/partner/expenses/${id}/supplement`, {
        voucher_apps: [{ voucher_no: supp.voucher_no, amount_cents: Math.round(parseFloat(supp.amount_yuan) * 100) }],
      })
      setMsg('补证成功（凭证占用已更新）'); setSuppFor(null); onDone()
    } catch (e: any) { setErr(e.message) }
  }

  return (
    <Card title="我的支出（付款给供应商但凭证待补的，保实支待核，不自动当合规或零）">
      <Table
        columns={[
          { key: 'id', label: '#' },
          { key: 'spent_date', label: '支出日' },
          { key: 'payee', label: '收款供应商' },
          { key: 'amount_cents', label: '金额', render: (r) => yuan(r.amount_cents) },
          { key: 'covered_cents', label: '凭证覆盖', render: (r) => `${yuan(r.covered_cents)}${r.covered_cents < r.amount_cents ? '（未齐）' : ''}` },
          { key: 'status', label: '状态', render: (r) => <Badge tone={r.status === 'verified' ? 'ok' : r.status === 'returned' ? 'bad' : r.status === 'reported' ? 'warn' : 'muted'}>{STATUS_LABEL[r.status] ?? r.status}</Badge> },
          { key: 'review_note', label: '核销意见' },
          {
            key: 'op', label: '操作', render: (r) => (
              <div className="btn-row">
                {(r.status === 'reported' || r.status === 'returned') && (
                  <button className="btn small" onClick={() => { setSuppFor(r.id); setSupp({ voucher_no: '', amount_yuan: '' }) }}>补证</button>
                )}
                {r.status === 'returned' && (
                  <button className="btn small ok" onClick={() => resubmit(r.id)}>补证后重新送核</button>
                )}
              </div>
            ),
          },
        ]}
        rows={expenses}
      />
      {suppFor != null && (
        <div className="action-box">
          <select value={supp.voucher_no} onChange={(e) => setSupp({ ...supp, voucher_no: e.target.value })}>
            <option value="">— 选择凭证 —</option>
            {vouchers.map((v) => (
              <option key={v.id} value={v.voucher_no}>{v.voucher_no}（可用 {yuan(v.available_cents)}）</option>
            ))}
          </select>
          <input className="small-input" placeholder="金额（元）" value={supp.amount_yuan}
            onChange={(e) => setSupp({ ...supp, amount_yuan: e.target.value })} />
          <button className="btn primary small" onClick={() => supplement(suppFor)}>确认补证</button>
          <button className="btn small ghost" style={{ color: 'inherit' }} onClick={() => setSuppFor(null)}>取消</button>
        </div>
      )}
      {msg && <div className="ok-line">{msg}</div>}
      <ErrorLine message={err} />
    </Card>
  )
}

/* ----------------------------------------------------------- 声明退款 */
function ReturnCard({ agreementId, returns, returnedExpenses, onDone }: {
  agreementId: number; returns: PartnerReturn[]
  returnedExpenses: PartnerExpense[]; onDone: () => void
}) {
  const [form, setForm] = useState({ amount_yuan: '', external_ref: '', settles_expense_id: 0 })
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  async function submit() {
    setErr(null); setMsg(null)
    if (!form.external_ref) { setErr('请填写银行到账流水号'); return }
    try {
      await api.post('/api/partner/returns', {
        agreement_id: agreementId,
        amount_cents: Math.round(parseFloat(form.amount_yuan) * 100),
        external_ref: form.external_ref,
        settles_expense_id: form.settles_expense_id || null,
      })
      setMsg('退款已声明：财务须凭真实银行到账确认，并追原预拨资金来源还原基金')
      onDone()
    } catch (e: any) { setErr(e.message) }
  }

  const mine = returns.filter((r) => r.agreement_id === agreementId)
  return (
    <Card title="退回款项（每笔须有真实到账；可指定结清某笔被退回费用）">
      <div className="form-grid">
        <Field label="退款金额（元）"><input value={form.amount_yuan}
          onChange={(e) => setForm({ ...form, amount_yuan: e.target.value })} /></Field>
        <Field label="银行到账流水号（唯一）"><input value={form.external_ref}
          onChange={(e) => setForm({ ...form, external_ref: e.target.value })} /></Field>
        <Field label="结清被退回费用（可选）">
          <select value={form.settles_expense_id}
            onChange={(e) => {
              const id = +e.target.value
              const target = returnedExpenses.find((x) => x.id === id)
              setForm({
                ...form, settles_expense_id: id,
                amount_yuan: target ? String(target.amount_cents / 100) : form.amount_yuan,
              })
            }}>
            <option value={0}>— 不指定 —</option>
            {returnedExpenses.map((x) => <option key={x.id} value={x.id}>费用#{x.id} {yuan(x.amount_cents)}</option>)}
          </select>
        </Field>
      </div>
      <button className="btn primary" onClick={submit}>声明退款</button>
      {msg && <div className="ok-line">{msg}</div>}
      <ErrorLine message={err} />
      <Table
        columns={[
          { key: 'id', label: '#' },
          { key: 'external_ref', label: '流水号' },
          { key: 'amount_cents', label: '金额', render: (r) => yuan(r.amount_cents) },
          { key: 'settles_expense_id', label: '结清费用#', render: (r) => r.settles_expense_id ?? '—' },
          { key: 'status', label: '状态', render: (r) => <Badge tone={r.status === 'confirmed' ? 'ok' : r.status === 'failed' ? 'bad' : 'warn'}>{STATUS_LABEL[r.status] ?? r.status}</Badge> },
          { key: 'fail_reason', label: '失败原因' },
        ]}
        rows={mine}
      />
    </Card>
  )
}
