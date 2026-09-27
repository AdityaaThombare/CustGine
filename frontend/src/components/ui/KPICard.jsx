import React from 'react'

export default function KPICard({ title, value, subtitle, icon: Icon, color = 'var(--accent)' }) {
  return (
    <div style={{
      backgroundColor: 'var(--bg-surface)',
      border: '1px solid var(--border)',
      borderRadius: '12px',
      padding: '1.25rem',
      boxShadow: 'var(--card-shadow)',
      display: 'flex', flexDirection: 'column', gap: '0.5rem',
    }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
        <div style={{ fontSize: '0.78rem', fontWeight: 600, color: 'var(--text-secondary)', textTransform: 'uppercase', letterSpacing: '0.04em' }}>{title}</div>
        {Icon && (
          <div style={{ width: '34px', height: '34px', borderRadius: '9px', backgroundColor: `color-mix(in srgb, ${color} 15%, transparent)`, display: 'flex', alignItems: 'center', justifyContent: 'center', color, flexShrink: 0 }}>
            <Icon size={17} />
          </div>
        )}
      </div>
      <div style={{ fontSize: '1.75rem', fontWeight: 700, color: 'var(--text-primary)', lineHeight: 1 }}>{value ?? '—'}</div>
      {subtitle && <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)' }}>{subtitle}</div>}
    </div>
  )
}