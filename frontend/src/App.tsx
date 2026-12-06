import React, { useEffect, useState } from 'react'
import { api, getUserId, setUserId, STATUS_LABEL, User } from './api'
import DonorPage from './pages/DonorPage'
import OwnerPage from './pages/OwnerPage'
import ReviewerPage from './pages/ReviewerPage'
import FinancePage from './pages/FinancePage'
import BankPage from './pages/BankPage'
import SupervisorPage from './pages/SupervisorPage'
import PartnerPage from './pages/PartnerPage'
import VerifierPage from './pages/VerifierPage'

const ROLE_HOME: Record<string, string> = {
  donor: '捐赠人端', project_owner: '项目方端', reviewer: '审核人端',
  finance: '财务端', bank_operator: '模拟银行端', admin: '管理端',
  supervisor: '主管端', partner: '合作机构端', verifier: '核销员端',
}

export default function App() {
  const [users, setUsers] = useState<User[]>([])
  const [me, setMe] = useState<User | null>(null)

  async function loadMe() {
    const uid = getUserId()
    if (!uid) { setMe(null); return }
    try { setMe(await api.get<User>(`/api/me`)) }
    catch { setUserId(null); setMe(null) }
  }

  useEffect(() => {
    api.get<User[]>('/api/users').then(setUsers).catch(() => undefined)
    loadMe()
  }, [])

  if (!me) {
    return (
      <div className="login-wrap">
        <div className="login-box card">
          <h1>公益资助使用平台</h1>
          <p className="sub">本地虚构演练 · 收付款均走虚构操作端 · 金额单位为整数分</p>
          <p className="sub">请选择一个演练身份登录（无需密码）：</p>
          <div className="role-grid">
            {users.map((u) => (
              <button key={u.id} className="role-btn"
                onClick={() => { setUserId(String(u.id)); loadMe() }}>
                <b>{u.display_name}</b>
                <span>{ROLE_HOME[u.role] ?? u.role} · {u.username}</span>
              </button>
            ))}
          </div>
        </div>
      </div>
    )
  }

  return (
    <div>
      <header className="topbar">
        <div>
          <b>公益资助使用平台（演练）</b>
          <span className="pill">{ROLE_HOME[me.role]}</span>
        </div>
        <div className="who">
          当前身份：{me.display_name}（{me.role}）
          <button className="btn ghost" onClick={() => { setUserId(null); setMe(null) }}>
            切换身份
          </button>
          {me.role === 'admin' && <AdminReset onReset={loadMe} />}
        </div>
      </header>
      <main className="container">
        {me.role === 'donor' && <DonorPage />}
        {me.role === 'project_owner' && <OwnerPage />}
        {me.role === 'reviewer' && <ReviewerPage />}
        {me.role === 'finance' && <FinancePage />}
        {me.role === 'bank_operator' && <BankPage />}
        {me.role === 'supervisor' && <SupervisorPage />}
        {me.role === 'partner' && <PartnerPage />}
        {me.role === 'verifier' && <VerifierPage />}
        {me.role === 'admin' && <FinancePage adminMode />}
        <footer className="foot">
          状态仅作演练：{Object.entries(STATUS_LABEL).slice(0, 4).map(([k, v]) =>
            `${k}=${v}`).join(' / ')} …… 全部募捐与银行款项均为本地虚构数据
        </footer>
      </main>
    </div>
  )
}

function AdminReset({ onReset }: { onReset: () => void }) {
  const [busy, setBusy] = useState(false)
  return (
    <button className="btn danger" disabled={busy} onClick={async () => {
      if (!window.confirm('确认重置全部演练数据回到种子基线？')) return
      setBusy(true)
      try { await api.post('/api/admin/reset'); onReset(); window.location.reload() }
      finally { setBusy(false) }
    }}>重置演练数据</button>
  )
}
