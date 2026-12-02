/**
 * src/lib/chartConfig.js
 *
 * Single source of truth for all shared chart constants.
 * Uses CSS variable references so colours automatically adapt
 * to the active Catppuccin light/dark theme.
 */

// â”€â”€ Recharts colour palette (maps to --chart-1..8 CSS vars) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
export const CHART_COLORS = [
  'var(--chart-1)',
  'var(--chart-2)',
  'var(--chart-3)',
  'var(--chart-4)',
  'var(--chart-5)',
  'var(--chart-6)',
  'var(--chart-7)',
  'var(--chart-8)',
]

// â”€â”€ Shared Recharts tooltip style â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
export const tooltipStyle = {
  backgroundColor: 'var(--tooltip-bg)',
  border: '1px solid var(--tooltip-border)',
  borderRadius: '8px',
  fontSize: '12px',
  color: 'var(--text-primary)',
  boxShadow: 'var(--card-shadow)',
}

// â”€â”€ Shipment status colours (keyed by backend status string) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
export const STATUS_COLORS = {
  FILED:           'var(--chart-1)',
  UNDER_ASSESSMENT:'var(--chart-3)',
  DUTY_PENDING:    'var(--chart-4)',
  CLEARED:         'var(--chart-7)',
  REJECTED:        'var(--chart-2)',
  ON_HOLD:         'var(--chart-6)',
}

// â”€â”€ Risk level colours â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
export const RISK_COLORS = {
  Low:    'var(--chart-4)',
  Medium: 'var(--chart-5)',
  High:   'var(--chart-2)',
}

// â”€â”€ Status filter options (used by ShipmentsPage filter select) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
export const STATUSES = [
  { value: '',               label: 'All Statuses' },
  { value: 'FILED',         label: 'Filed' },
  { value: 'UNDER_ASSESSMENT', label: 'Under Assessment' },
  { value: 'DUTY_PENDING',  label: 'Duty Pending' },
  { value: 'CLEARED',       label: 'Cleared' },
  { value: 'REJECTED',      label: 'Rejected' },
  { value: 'ON_HOLD',       label: 'On Hold' },
]
export const RISK_HIGH_THRESHOLD = 0.65;
export const RISK_MEDIUM_THRESHOLD = 0.35;

