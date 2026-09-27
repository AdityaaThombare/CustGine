import React from 'react'

const STATUS_CONFIG = {
  FILED:              { label: 'Filed',              color: 'var(--ctp-blue)',    bg: 'color-mix(in srgb, var(--ctp-blue) 15%, transparent)' },
  UNDER_ASSESSMENT:   { label: 'Under Assessment',   color: 'var(--ctp-yellow)',  bg: 'color-mix(in srgb, var(--ctp-yellow) 15%, transparent)' },
  INSPECTION_PENDING: { label: 'Inspection Pending', color: 'var(--ctp-peach)',   bg: 'color-mix(in srgb, var(--ctp-peach) 15%, transparent)' },
  DUTY_PENDING:       { label: 'Duty Pending',       color: 'var(--ctp-mauve)',   bg: 'color-mix(in srgb, var(--ctp-mauve) 15%, transparent)' },
  DUTY_PAID:          { label: 'Duty Paid',          color: 'var(--ctp-sapphire)',bg: 'color-mix(in srgb, var(--ctp-sapphire) 15%, transparent)' },
  CLEARED:            { label: 'Cleared',            color: 'var(--ctp-green)',   bg: 'color-mix(in srgb, var(--ctp-green) 15%, transparent)' },
  REJECTED:           { label: 'Rejected',           color: 'var(--ctp-red)',     bg: 'color-mix(in srgb, var(--ctp-red) 15%, transparent)' },
  PASS:               { label: 'Pass',               color: 'var(--ctp-green)',   bg: 'color-mix(in srgb, var(--ctp-green) 15%, transparent)' },
  FAIL:               { label: 'Fail',               color: 'var(--ctp-red)',     bg: 'color-mix(in srgb, var(--ctp-red) 15%, transparent)' },
  PENDING:            { label: 'Pending',            color: 'var(--ctp-yellow)',  bg: 'color-mix(in srgb, var(--ctp-yellow) 15%, transparent)' },
  COMPLETED:          { label: 'Completed',          color: 'var(--ctp-green)',   bg: 'color-mix(in srgb, var(--ctp-green) 15%, transparent)' },
  FAILED:             { label: 'Failed',             color: 'var(--ctp-red)',     bg: 'color-mix(in srgb, var(--ctp-red) 15%, transparent)' },
}

export default function StatusBadge({ status }) {
  const cfg = STATUS_CONFIG[status] || { label: status, color: 'var(--text-muted)', bg: 'var(--bg-elevated)' }
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', padding: '2px 9px', borderRadius: '999px', fontSize: '0.73rem', fontWeight: 600, color: cfg.color, backgroundColor: cfg.bg, whiteSpace: 'nowrap' }}>
      {cfg.label}
    </span>
  )
}