import { RISK_HIGH_THRESHOLD, RISK_MEDIUM_THRESHOLD } from '../lib/chartConfig'
import React from 'react'
import { Ship, CheckCircle, Clock, AlertTriangle, TrendingUp, Package, ExternalLink } from 'lucide-react'
import { AreaChart, Area, PieChart, Pie, Cell, XAxis, YAxis, Tooltip, ResponsiveContainer } from 'recharts'
import KPICard from '../components/ui/KPICard'
import StatusBadge from '../components/ui/StatusBadge'
import LoadingSpinner from '../components/ui/LoadingSpinner'
import EmptyState from '../components/ui/EmptyState'
import { useShipmentStats, useRiskStats, usePaymentStats, usePerformanceMetrics } from '../api/statistics'
import { useShipments } from '../api/shipments'
import { Link } from 'react-router-dom'
import { CHART_COLORS, tooltipStyle, RISK_COLORS } from '../lib/chartConfig'

export default function DashboardPage() {
  const shipStats = useShipmentStats()
  const riskStats = useRiskStats()
  const payStats = usePaymentStats()
  const perfStats = usePerformanceMetrics()
  const recent = useShipments({ page_size: 6 })

  if (shipStats.isLoading) return <LoadingSpinner text="Loading real-time customs dashboard..." />

  if (shipStats.isError) {
    return (
      <div className="card p-5 text-center flex flex-col items-center gap-3">
        <EmptyState
          title="Customs Dashboard Unavailable"
          description="Failed to retrieve analytics metrics from the engine service."
        />
        <button onClick={() => shipStats.refetch()} className="btn btn-ghost text-sm">
          Retry Loading
        </button>
      </div>
    )
  }

  const s = shipStats.data || {}
  const r = riskStats.data || {}
  const p = payStats.data || {}
  const perf = perfStats.data || {}

  const statusData = (s.by_status || []).map(d => ({
    name: d.status?.replace(/_/g, ' ') || d.status,
    value: d.count
  }))

  const timelineData = (s.daily || []).map(d => ({
    date: d.date?.slice(5) || d.date,
    shipments: d.count || 0
  }))

  const riskData = [
    { name: 'Low Risk', value: r.low || 0, color: RISK_COLORS.Low },
    { name: 'Medium Risk', value: r.medium || 0, color: RISK_COLORS.Medium },
    { name: 'High Risk', value: r.high || 0, color: RISK_COLORS.High }
  ]

  const ships = Array.isArray(recent.data) ? recent.data : (recent.data?.results || [])

  return (
    <div className="flex flex-col gap-4">
      {/* ── KPI Summary Cards ──────────────────────────────────── */}
      <div className="grid-auto">
        <KPICard title="Total Shipments" value={s.total} icon={Ship} color="var(--accent)" subtitle={`${s.today || 0} today`} />
        <KPICard title="Cleared" value={s.cleared} icon={CheckCircle} color="var(--success)" subtitle={s.clearance_rate != null ? `${s.clearance_rate}% rate` : '—'} />
        <KPICard title="Pending" value={s.pending} icon={Clock} color="var(--warning)" subtitle="Under review/duty" />
        <KPICard title="Fraud Flagged" value={r.flagged} icon={AlertTriangle} color="var(--danger)" subtitle="RMS Alert" />
        <KPICard title="Avg. Clearance" value={perf.avg_days ? `${perf.avg_days}d` : '—'} icon={TrendingUp} color="var(--info)" subtitle="Turnaround" />
        <KPICard title="Duty Collected" value={p.total_collected ? `₹${(Number(p.total_collected)/1e5).toFixed(1)}L` : '—'} icon={Package} color="var(--accent)" subtitle="Gross INR" />
      </div>

      {/* ── Trend & Distribution Charts ────────────────────────── */}
      <div className="dashboard-charts-grid">
        <div className="card">
          <div className="font-semibold text-sm text-primary mb-3">
            Shipment Inflow Trend (Last 30 Days)
          </div>
          <ResponsiveContainer width="100%" height={175}>
            <AreaChart data={timelineData} style={{ fontSize: '11px' }}>
              <XAxis dataKey="date" tick={{ fill: 'var(--text-muted)' }} tickLine={false} axisLine={false} />
              <YAxis tick={{ fill: 'var(--text-muted)' }} tickLine={false} axisLine={false} width={25} />
              <Tooltip contentStyle={tooltipStyle} />
              <defs>
                <linearGradient id="dashboardAreaGrad" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="var(--accent)" stopOpacity={0.35} />
                  <stop offset="95%" stopColor="var(--accent)" stopOpacity={0} />
                </linearGradient>
              </defs>
              <Area type="monotone" dataKey="shipments" stroke="var(--accent)" fill="url(#dashboardAreaGrad)" strokeWidth={2} dot={false} />
            </AreaChart>
          </ResponsiveContainer>
        </div>

        <div className="card">
          <div className="font-semibold text-sm text-primary mb-3">
            Status Distribution
          </div>
          <ResponsiveContainer width="100%" height={175}>
            <PieChart>
              <Pie data={statusData} cx="50%" cy="50%" innerRadius={42} outerRadius={66} paddingAngle={3} dataKey="value">
                {statusData.map((_, i) => (
                  <Cell key={`status-cell-${i}`} fill={CHART_COLORS[i % CHART_COLORS.length]} />
                ))}
              </Pie>
              <Tooltip contentStyle={tooltipStyle} />
            </PieChart>
          </ResponsiveContainer>
        </div>

        <div className="card">
          <div className="font-semibold text-sm text-primary mb-3">
            Risk Profiles
          </div>
          <ResponsiveContainer width="100%" height={175}>
            <PieChart>
              <Pie data={riskData} cx="50%" cy="50%" innerRadius={42} outerRadius={66} paddingAngle={3} dataKey="value">
                {riskData.map((d, i) => (
                  <Cell key={`risk-cell-${i}`} fill={d.color || CHART_COLORS[i % CHART_COLORS.length]} />
                ))}
              </Pie>
              <Tooltip contentStyle={tooltipStyle} />
            </PieChart>
          </ResponsiveContainer>
        </div>
      </div>

      {/* ── Recent Shipments Table ─────────────────────────────── */}
      <div className="card-flat">
        <div className="flex items-center justify-between px-5 py-3 border-b">
          <div className="font-semibold text-sm text-primary">
            Recent Operational Shipments
          </div>
          <Link to="/shipments" className="text-xs text-accent font-medium flex items-center gap-1">
            View all shipments <ExternalLink size={12} />
          </Link>
        </div>

        <div className="table-container">
          <table className="data-table">
            <thead>
              <tr>
                {['Reference', 'Status', 'Port of Entry', 'Origin Country', 'Risk Score', 'Filed On'].map(h => (
                  <th key={h}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {ships.slice(0, 6).map(ship => (
                <tr key={ship.id}>
                  <td>
                    <Link
                      to={`/shipments/${ship.id}`}
                      style={{ color: 'var(--accent)', fontWeight: 600, fontFamily: 'monospace', fontSize: '0.82rem' }}
                    >
                      {ship.shipment_ref}
                    </Link>
                  </td>
                  <td>
                    <StatusBadge status={ship.status} />
                  </td>
                  <td className="text-secondary">
                    {ship.port_of_entry || '—'}
                  </td>
                  <td className="text-secondary">
                    {ship.origin_country || '—'}
                  </td>
                  <td>
                    <span
                      style={{
                        color: ship.risk_score > RISK_HIGH_THRESHOLD ? 'var(--danger)' : ship.risk_score > RISK_MEDIUM_THRESHOLD ? 'var(--warning)' : 'var(--success)',
                        fontWeight: 600
                      }}
                    >
                      {ship.risk_score != null ? `${(ship.risk_score * 100).toFixed(0)}%` : '—'}
                    </span>
                    {ship.fraud_flag && (
                      <span
                        style={{
                          marginLeft: 6,
                          fontSize: '0.65rem',
                          background: 'color-mix(in srgb, var(--danger) 15%, transparent)',
                          color: 'var(--danger)',
                          borderRadius: 4,
                          padding: '1px 5px',
                          fontWeight: 700
                        }}
                      >
                        FLAG
                      </span>
                    )}
                  </td>
                  <td style={{ whiteSpace: 'nowrap', color: 'var(--text-muted)' }}>
                    {ship.created_at ? new Date(ship.created_at).toLocaleDateString('en-IN') : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}

