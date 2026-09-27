import React from 'react'

/**
 * Shared card section wrapper used in ShipmentDetailPage.
 * Replaces the duplicated inline Section component.
 */
export default function Section({ title, children, action }) {
  return (
    <div style={{
      backgroundColor: 'var(--bg-surface)',
      border: '1px solid var(--border)',
      borderRadius: '12px',
      overflow: 'hidden',
      boxShadow: 'var(--card-shadow)',
    }}>
      <div style={{
        padding: '0.75rem 1.25rem',
        borderBottom: '1px solid var(--border)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
      }}>
        <span style={{
          fontWeight: 600,
          fontSize: '0.85rem',
          color: 'var(--text-primary)',
        }}>
          {title}
        </span>
        {action && <div>{action}</div>}
      </div>
      <div style={{ padding: '1.25rem' }}>
        {children}
      </div>
    </div>
  )
}
