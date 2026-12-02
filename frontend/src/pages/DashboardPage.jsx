import { RISK_HIGH_THRESHOLD, RISK_MEDIUM_THRESHOLD } from '../lib/chartConfig'
import React from 'react'
import { Ship, CheckCircle, Clock, AlertTriangle, TrendingUp, Package, ExternalLink, Play, Pause, Square, Activity } from 'lucide-react'
import { AreaChart, Area, PieChart, Pie, Cell, XAxis, YAxis, Tooltip, ResponsiveContainer } from 'recharts'
import KPICard from '../components/ui/KPICard'
import StatusBadge from '../components/ui/StatusBadge'
import LoadingSpinner from '../components/ui/LoadingSpinner'
import EmptyState from '../components/ui/EmptyState'
import { useShipmentStats, useRiskStats, usePaymentStats, usePerformanceMetrics } from '../api/statistics'
import { useShipments } from '../api/shipments'
import { Link } from 'react-router-dom'
import { CHART_COLORS, tooltipStyle, RISK_COLORS } from '../lib/chartConfig'
import { useProfile } from '../api/profile'
import { useControlUsageDemo, useStartUsageDemo, useUsageDemo } from '../api/usageDemo'

function UsageDemoPanel() {
  const profile = useProfile()
  const query = useUsageDemo()
  const start = useStartUsageDemo()
  const control = useControlUsageDemo()
  const session = query.data?.session
  const active = session?.status === 'RUNNING' || session?.status === 'PAUSED'
  const percent = Math.min(100, ((session?.elapsed_seconds || 0) / 50) * 100)
  const error = start.error?.response?.data?.detail || control.error?.response?.data?.detail
  const tabLinks = { Shipments: '/shipments' }
  if (['CUSTOMS_OFFICER', 'DRI_ANALYST', 'ADMIN'].includes(profile.data?.role) || profile.data?.is_superuser) {
    tabLinks['ML Logs'] = '/ml-logs'
    tabLinks.Analytics = '/analytics'
  }

  return (
    <section className="card usage-demo-panel" aria-labelledby="usage-demo-title">
      <div className="usage-demo-heading">
        <div className="usage-demo-mark"><Activity size={19} aria-hidden="true" /></div>
        <div className="usage-demo-title-wrap">
          <h2 id="usage-demo-title">50-second live usage demo</h2>
          <p>Watch five non-admin roles add, edit and remove demo data, then complete real shipment, review, inspection and payment workflows.</p>
        </div>
        <span className={`usage-demo-status status-${(session?.status || 'READY').toLowerCase()}`}>
          {session?.status || 'READY'}
        </span>
      </div>

      <div className="usage-demo-start-row">
        <button className="btn btn-primary" type="button" aria-label="Start analysis" onClick={() => start.mutate()} disabled={start.isPending || active}>
          <Play size={16} aria-hidden="true" /> Start analysis
        </button>
        <span className="text-sm text-muted">
          {active ? 'A live analysis is already running.' : 'Saves role-based demo changes in the database. Payments are sandbox only.'}
        </span>
      </div>

      {session && (
        <>
          <div className="usage-demo-progress-row">
            <div className="usage-demo-progress" role="progressbar" aria-label="Demo progress" aria-valuemin={0} aria-valuemax={50} aria-valuenow={Math.floor(session.elapsed_seconds || 0)}>
              <span style={{ width: `${percent}%` }} />
            </div>
            <span className="usage-demo-time">{Math.floor(session.elapsed_seconds || 0)}s / 50s</span>
          </div>
          <div className="usage-demo-actors" aria-label="Simulated user roles">
            {Object.entries(session.actors || {}).map(([role, name]) => <span key={role}>{name}</span>)}
          </div>
          {active && <p className="usage-demo-next">{session.status === 'PAUSED' ? 'Paused. Resume to continue.' : `Next: ${session.next_task || 'Updating the workflow…'}`}</p>}
          {session.is_owner && active && (
            <div className="usage-demo-controls">
              {session.status === 'PAUSED' ? (
                <button className="btn btn-secondary" type="button" onClick={() => control.mutate('resume')} disabled={control.isPending}><Play size={15} /> Resume</button>
              ) : (
                <button className="btn btn-secondary" type="button" onClick={() => control.mutate('pause')} disabled={control.isPending}><Pause size={15} /> Pause</button>
              )}
              <button className="btn btn-ghost" type="button" onClick={() => control.mutate('stop')} disabled={control.isPending}><Square size={14} /> Stop</button>
            </div>
          )}
          {!session.is_owner && active && <p className="text-xs text-muted">Another signed-in user started this run. You can watch its live progress.</p>}

          {error && <p className="usage-demo-error" role="alert">{error}</p>}
          {session.error && <p className="usage-demo-error" role="alert">Demo stopped: {session.error}</p>}
          <div className="usage-demo-feed" aria-live="polite" aria-relevant="additions text" aria-label="Live demo activity">
            {session.events?.length ? [...session.events].reverse().map((event) => (
              <div className="usage-demo-event" key={event.id}>
                <span className="usage-demo-event-dot" aria-hidden="true" />
                <div className="usage-demo-event-copy">
                  <strong>{event.actor_name}</strong><span className="usage-demo-role">{event.role}</span>
                  <p>{event.action}{event.shipment_ref ? ` · ${event.shipment_ref}` : ''}</p>
                  {event.detail && <small>{event.detail}</small>}
                </div>
                {tabLinks[event.tab] && <Link className="usage-demo-tab-link" to={tabLinks[event.tab]}>{event.tab}<ExternalLink size={12} /></Link>}
              </div>
            )) : <p className="text-sm text-muted">Preparing role accounts and demo shipments…</p>}
          </div>
        </>
      )}
      {(start.error || control.error || query.isError) && !error && <p className="usage-demo-error" role="alert">Could not reach the live demo service. Check Redis and the Celery worker.</p>}
    </section>
  )
}

export default function DashboardPage() {
  const shipStats = useShipmentStats()
  const riskStats = useRiskStats()
  const payStats = usePaymentStats()
  const perfStats = usePerformanceMetrics()
  const recent = useShipments({ page_size: 6 })

  if (shipStats.isLoading) return <div className="flex flex-col gap-4"><UsageDemoPanel /><LoadingSpinner text="Loading real-time customs dashboard..." /></div>

  if (shipStats.isError) {
    return (
      <div className="flex flex-col gap-4">
        <UsageDemoPanel />
        <div className="card p-5 text-center flex flex-col items-center gap-3">
        <EmptyState
          title="Customs Dashboard Unavailable"
          description="Failed to retrieve analytics metrics from the engine service."
        />
        <button onClick={() => shipStats.refetch()} className="btn btn-ghost text-sm">
          Retry Loading
        </button>
        </div>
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
      <UsageDemoPanel />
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
        <div className="card chart-card">
          <div className="font-semibold text-sm text-primary mb-3">
            Shipment Inflow Trend (Last 30 Days)
          </div>
          <ResponsiveContainer width="100%" height={220}>
            <AreaChart data={timelineData} style={{ fontSize: '11px' }}>
              <XAxis dataKey="date" tick={{ fill: 'var(--text-muted)' }} tickLine={false} axisLine={false} />
              <YAxis tick={{ fill: 'var(--text-muted)' }} tickLine={false} axisLine={false} width={25} />
              <Tooltip contentStyle={tooltipStyle} />
              <defs>
                <linearGradient id="dashboardAreaGrad" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="var(--chart-1)" stopOpacity={0.42} />
                  <stop offset="95%" stopColor="var(--chart-1)" stopOpacity={0} />
                </linearGradient>
              </defs>
              <Area type="monotone" dataKey="shipments" stroke="var(--chart-1)" fill="url(#dashboardAreaGrad)" strokeWidth={3} dot={false} activeDot={{ r: 5, fill: 'var(--chart-4)', stroke: 'var(--bg-surface)', strokeWidth: 2 }} />
            </AreaChart>
          </ResponsiveContainer>
        </div>

        <div className="card chart-card">
          <div className="font-semibold text-sm text-primary mb-3">
            Status Distribution
          </div>
          <ResponsiveContainer width="100%" height={220}>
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

        <div className="card chart-card">
          <div className="font-semibold text-sm text-primary mb-3">
            Risk Profiles
          </div>
          <ResponsiveContainer width="100%" height={220}>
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

