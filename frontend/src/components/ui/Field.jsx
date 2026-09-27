import React from 'react'

/**
 * Shared label + value field layout used in detail views and wizards.
 * Replaces the duplicated inline Field component in NewShipmentPanel
 * and ShipmentDetailPage.
 */
export default function Field({ label, children }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '0.2rem' }}>
      <span style={{
        fontSize: '0.7rem',
        fontWeight: 600,
        textTransform: 'uppercase',
        letterSpacing: '0.04em',
        color: 'var(--text-muted)',
      }}>
        {label}
      </span>
      <span style={{ fontSize: '0.88rem', color: 'var(--text-primary)' }}>
        {children ?? <span style={{ color: 'var(--text-muted)' }}>—</span>}
      </span>
    </div>
  )
}
