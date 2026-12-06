import React from 'react'

export function Card({ title, extra, children }: {
  title?: React.ReactNode; extra?: React.ReactNode; children: React.ReactNode
}) {
  return (
    <section className="card">
      {(title || extra) && (
        <header className="card-head">
          <h3>{title}</h3>
          <div>{extra}</div>
        </header>
      )}
      {children}
    </section>
  )
}

export function Table({ columns, rows }: {
  columns: { key: string; label: string; render?: (row: any) => React.ReactNode }[]
  rows: any[]
}) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>{columns.map((c) => <th key={c.key}>{c.label}</th>)}</tr>
        </thead>
        <tbody>
          {rows.length === 0 && (
            <tr><td colSpan={columns.length} className="empty">暂无数据</td></tr>
          )}
          {rows.map((r, i) => (
            <tr key={r.id ?? r.fund_id ?? i}>
              {columns.map((c) => (
                <td key={c.key}>{c.render ? c.render(r) : String(r[c.key] ?? '—')}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function Badge({ tone, children }: { tone?: 'ok' | 'warn' | 'bad' | 'muted'; children: React.ReactNode }) {
  return <span className={`badge ${tone ?? 'muted'}`}>{children}</span>
}

export function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
    </label>
  )
}

export function ErrorLine({ message }: { message: string | null }) {
  if (!message) return null
  return <div className="error-line">⚠ {message}</div>
}
