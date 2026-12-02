import React from 'react'
import { 
  BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, 
  AreaChart, Area, CartesianGrid, PieChart, Pie, Cell, Legend 
} from 'recharts'
import LoadingSpinner from '../components/ui/LoadingSpinner'
import EmptyState from '../components/ui/EmptyState'
import { useClearanceByPort, useDutyRevenue, useFlaggedShipments } from '../api/analytics'
import { useShipmentStats, useRiskStats } from '../api/statistics'
import { tooltipStyle, STATUS_COLORS, RISK_COLORS, CHART_COLORS } from '../lib/chartConfig'

const ChartCard = ({ title, children, extra }) => (
  <div className="card chart-card flex flex-col">
    <div className="flex justify-between items-center mb-3">
      <div className="font-semibold text-sm text-primary">
        {title}
      </div>
      {extra && <div className="text-xs text-muted font-medium">{extra}</div>}
    </div>
    <div style={{ flex: 1, display: 'flex', flexDirection: 'column', position: 'relative' }}>
      {children}
    </div>
  </div>
)

export default function AnalyticsPage() {
  const portData = useClearanceByPort()
  const revenueData = useDutyRevenue()
  const flaggedData = useFlaggedShipments()
  const shipmentStats = useShipmentStats()
  const riskStats = useRiskStats()

  const ports = (portData.data || []).map(d => ({
    name: d.port_of_entry?.slice(0, 16) || d.port_of_entry,
    days: parseFloat(d.avg_days || d.avg_clearance_days || 0).toFixed(1)
  }))

  const revenue = (revenueData.data || []).map(d => ({
    month: d.month || d.year_month || d.period,
    revenue: parseFloat(d.total_duty || d.revenue || 0) / 1e5
  }))

  const statusBreakdown = (shipmentStats.data?.status_breakdown || []).map(d => ({
    name: d.status,
    value: d.count
  }))

  const riskDistribution = (riskStats.data?.risk_distribution || []).map(d => ({
    name: d.risk_category,
    value: d.count
  }))

  const flagged = Array.isArray(flaggedData.data) ? flaggedData.data : []
  const headers = flagged.length > 0 && flagged[0] ? Object.keys(flagged[0]) : []

  return (
    <div className="flex flex-col gap-4">
      {/* ── Banner Info Card ───────────────────────────────────── */}
      <div className="card-flat p-4">
        <div className="text-sm text-secondary" style={{ lineHeight: 1.6 }}>
          <strong className="text-primary">Analytics &amp; Insights</strong> — 
          Comprehensive metrics powered by PostgreSQL aggregation and AI risk models. 
          Monitor clearance efficiency, revenue flow, and pipeline anomalies in real-time.
        </div>
      </div>

      {/* ── 2x2 Charts Grid ────────────────────────────────────── */}
      <div className="grid-2">
        {/* Row 1, Card 1: Line/Area (Duty Revenue) */}
        <ChartCard title="Monthly Customs Duty Collection" extra="(₹ in Lakhs)">
          {revenueData.isLoading ? (
            <LoadingSpinner text="" />
          ) : revenue.length === 0 ? (
            <EmptyState title="No duty collections" description="Appears after payments clear" />
          ) : (
            <ResponsiveContainer width="100%" height={270}>
              <AreaChart data={revenue} style={{ fontSize: '11px' }} margin={{ top: 10, right: 10, left: -20, bottom: 0 }}>
                <defs>
                  <linearGradient id="colorRevenue" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="var(--chart-6)" stopOpacity={0.45}/>
                    <stop offset="95%" stopColor="var(--chart-6)" stopOpacity={0}/>
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                <XAxis dataKey="month" tick={{ fill: 'var(--text-muted)' }} tickLine={false} axisLine={false} />
                <YAxis tick={{ fill: 'var(--text-muted)' }} tickLine={false} axisLine={false} />
                <Tooltip contentStyle={tooltipStyle} formatter={(v) => [`₹${Number(v).toFixed(2)}L`, 'Duty']} />
                <Area type="monotone" dataKey="revenue" stroke="var(--chart-6)" strokeWidth={3} fillOpacity={1} fill="url(#colorRevenue)" activeDot={{ r: 5, fill: 'var(--chart-4)', stroke: 'var(--bg-surface)', strokeWidth: 2 }} />
              </AreaChart>
            </ResponsiveContainer>
          )}
        </ChartCard>

        {/* Row 1, Card 2: Donut (Shipment Pipeline Status) */}
        <ChartCard title="Shipment Pipeline Status">
          {shipmentStats.isLoading ? (
            <LoadingSpinner text="" />
          ) : statusBreakdown.length === 0 ? (
            <EmptyState title="No shipments" description="Pipeline is empty" />
          ) : (
            <ResponsiveContainer width="100%" height={270}>
              <PieChart style={{ fontSize: '11px' }}>
                <Pie
                  data={statusBreakdown}
                  cx="50%"
                  cy="45%"
                  innerRadius={65}
                  outerRadius={90}
                  paddingAngle={3}
                  dataKey="value"
                  stroke="none"
                >
                  {statusBreakdown.map((entry, index) => (
                    <Cell
                      key={`cell-status-${index}`}
                      fill={STATUS_COLORS[entry.name] || CHART_COLORS[index % CHART_COLORS.length]}
                    />
                  ))}
                </Pie>
                <Tooltip 
                  contentStyle={tooltipStyle} 
                  itemStyle={{ color: 'var(--text-primary)' }}
                  formatter={(v, name) => [v, name]}
                />
                <Legend verticalAlign="bottom" height={36} iconType="circle" wrapperStyle={{ fontSize: '11px', color: 'var(--text-secondary)' }} />
              </PieChart>
            </ResponsiveContainer>
          )}
        </ChartCard>

        {/* Row 2, Card 1: Donut (Risk Distribution) */}
        <ChartCard title="AI Risk Assessment Distribution">
          {riskStats.isLoading ? (
            <LoadingSpinner text="" />
          ) : riskDistribution.length === 0 ? (
            <EmptyState title="No risk data" description="Awaiting ML assessments" />
          ) : (
            <ResponsiveContainer width="100%" height={270}>
              <PieChart style={{ fontSize: '11px' }}>
                <Pie
                  data={riskDistribution}
                  cx="50%"
                  cy="45%"
                  innerRadius={65}
                  outerRadius={90}
                  paddingAngle={3}
                  dataKey="value"
                  stroke="none"
                >
                  {riskDistribution.map((entry, index) => (
                    <Cell
                      key={`cell-risk-${index}`}
                      fill={RISK_COLORS[entry.name] || CHART_COLORS[index % CHART_COLORS.length]}
                    />
                  ))}
                </Pie>
                <Tooltip 
                  contentStyle={tooltipStyle} 
                  itemStyle={{ color: 'var(--text-primary)' }}
                  formatter={(v, name) => [v, name]}
                />
                <Legend verticalAlign="bottom" height={36} iconType="circle" wrapperStyle={{ fontSize: '11px', color: 'var(--text-secondary)' }} />
              </PieChart>
            </ResponsiveContainer>
          )}
        </ChartCard>

        {/* Row 2, Card 2: Bar (Clearance Time by Port) */}
        <ChartCard title="Average Clearance Time by Port" extra="(Days)">
          {portData.isLoading ? (
            <LoadingSpinner text="" />
          ) : ports.length === 0 ? (
            <EmptyState title="No port metrics" description="Populates as shipments clear" />
          ) : (
            <ResponsiveContainer width="100%" height={270}>
              <BarChart data={ports} layout="vertical" style={{ fontSize: '11px' }} margin={{ top: 0, right: 15, left: 0, bottom: 0 }}>
                <XAxis type="number" tick={{ fill: 'var(--text-muted)' }} tickLine={false} axisLine={false} />
                <YAxis type="category" dataKey="name" tick={{ fill: 'var(--text-muted)' }} tickLine={false} axisLine={false} width={110} />
                <Tooltip contentStyle={tooltipStyle} formatter={(v) => [`${v} days`, 'Avg Time']} cursor={{ fill: 'var(--bg-elevated)' }} />
                <Bar dataKey="days" fill="var(--accent)" radius={[0, 4, 4, 0]} barSize={24} />
              </BarChart>
            </ResponsiveContainer>
          )}
        </ChartCard>
      </div>

      {/* ── RMS Anomaly Summary Table ───────────────────────────── */}
      {flagged.length > 0 && headers.length > 0 && (
        <div className="card-flat">
          <div className="flex items-center gap-2 px-5 py-3 border-b font-semibold text-sm text-primary">
            <span style={{ width: '8px', height: '8px', borderRadius: '50%', backgroundColor: 'var(--danger)', display: 'inline-block' }}></span>
            Risk Management System (RMS) Anomaly Summary
          </div>
          <div className="table-container">
            <table className="data-table">
              <thead>
                <tr>
                  {headers.map(k => (
                    <th key={k}>
                      {k.replace(/_/g, ' ')}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {flagged.map((row, idx) => (
                  <tr key={idx}>
                    {Object.values(row).map((val, cIdx) => (
                      <td key={cIdx} style={{ whiteSpace: 'nowrap' }}>
                        {String(val)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
