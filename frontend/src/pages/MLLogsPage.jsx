import React, { useState } from 'react'
import { Link } from 'react-router-dom'
import { Brain, Database, ChevronLeft, ChevronRight } from 'lucide-react'
import LoadingSpinner from '../components/ui/LoadingSpinner'
import EmptyState from '../components/ui/EmptyState'
import { useMLLogs, useAuditLogs } from '../api/mlLogs'

const MODEL_COLORS = {
  RISK_SCORER:   'var(--danger)',
  CLEARANCE_ETA: 'var(--accent)',
  HS_SUGGESTER:  'var(--info)',
}

export default function MLLogsPage() {
  const [tab, setTab] = useState('ml')
  const [modelFilter, setModelFilter] = useState('')
  const [mlPage, setMlPage] = useState(1)
  const [auditPage, setAuditPage] = useState(1)

  const mlLogs = useMLLogs({
    page: mlPage,
    model_name: modelFilter || undefined
  })

  // Only query audit logs when the Audit tab is active!
  const auditLogs = useAuditLogs({ page: auditPage }, tab === 'audit')

  const logs = Array.isArray(mlLogs.data) ? mlLogs.data : (mlLogs.data?.results || [])
  const audits = Array.isArray(auditLogs.data) ? auditLogs.data : (auditLogs.data?.results || [])

  const mlCount = typeof mlLogs.data?.count === 'number' ? mlLogs.data.count : logs.length
  const auditCount = typeof auditLogs.data?.count === 'number' ? auditLogs.data.count : audits.length

  const pageSize = 25
  const mlTotalPages = Math.max(1, Math.ceil(mlCount / pageSize))
  const auditTotalPages = Math.max(1, Math.ceil(auditCount / pageSize))

  return (
    <div className="flex flex-col gap-4">
      <div className="card-flat">
        {/* ── Tabs header ────────────────────────────────────────── */}
        <div className="flex items-center justify-between px-5 border-b flex-wrap gap-2">
          <div className="flex" role="tablist" aria-label="Logs sections">
            <button
              role="tab"
              aria-selected={tab === 'ml'}
              onClick={() => setTab('ml')}
              style={{
                padding: '0.75rem 1.1rem',
                border: 'none',
                cursor: 'pointer',
                fontSize: '0.85rem',
                fontWeight: 600,
                borderBottom: `2px solid ${tab === 'ml' ? 'var(--accent)' : 'transparent'}`,
                color: tab === 'ml' ? 'var(--accent)' : 'var(--text-muted)',
                background: 'transparent',
                display: 'flex',
                alignItems: 'center',
                gap: '6px',
                transition: 'all 0.15s ease'
              }}
            >
              <Brain size={14} aria-hidden="true" />
              <span>ML Predictions</span>
            </button>

            <button
              role="tab"
              aria-selected={tab === 'audit'}
              onClick={() => setTab('audit')}
              style={{
                padding: '0.75rem 1.1rem',
                border: 'none',
                cursor: 'pointer',
                fontSize: '0.85rem',
                fontWeight: 600,
                borderBottom: `2px solid ${tab === 'audit' ? 'var(--accent)' : 'transparent'}`,
                color: tab === 'audit' ? 'var(--accent)' : 'var(--text-muted)',
                background: 'transparent',
                display: 'flex',
                alignItems: 'center',
                gap: '6px',
                transition: 'all 0.15s ease'
              }}
            >
              <Database size={14} aria-hidden="true" />
              <span>Audit Log</span>
            </button>
          </div>

          {tab === 'ml' && (
            <div className="py-2">
              <select
                value={modelFilter}
                onChange={e => {
                  setModelFilter(e.target.value)
                  setMlPage(1)
                }}
                className="input"
                style={{ padding: '0.4rem 0.75rem', width: 'auto', fontSize: '0.8rem' }}
                aria-label="Filter by ML model"
              >
                <option value="">All Models</option>
                <option value="RISK_SCORER">Risk Scorer</option>
                <option value="CLEARANCE_ETA">Clearance ETA</option>
                <option value="HS_SUGGESTER">HS Suggester</option>
              </select>
            </div>
          )}
        </div>

        {/* ── ML Predictions Tab ────────────────────────────────── */}
        {tab === 'ml' && (
          <div>
            {mlLogs.isLoading ? (
              <LoadingSpinner text="Retrieving machine learning inference logs..." />
            ) : logs.length === 0 ? (
              <div className="p-5">
                <EmptyState
                  title="No ML prediction logs yet"
                  description="Inference logs are generated as shipments are filed and processed by the risk engine."
                />
              </div>
            ) : (
              <>
                <div className="table-container">
                  <table className="data-table">
                    <thead>
                      <tr>
                        {['Model Name', 'Shipment', 'Predicted Value', 'Version', 'Predicted At'].map(h => (
                          <th key={h}>{h}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {logs.map(log => (
                        <tr key={log.id}>
                          <td>
                            <span
                              style={{
                                fontSize: '0.72rem',
                                padding: '2px 8px',
                                borderRadius: '5px',
                                fontWeight: 700,
                                backgroundColor: `color-mix(in srgb, ${MODEL_COLORS[log.model_name] || 'var(--text-muted)'} 15%, transparent)`,
                                color: MODEL_COLORS[log.model_name] || 'var(--text-muted)',
                                letterSpacing: '0.02em'
                              }}
                            >
                              {log.model_name?.replace(/_/g, ' ')}
                            </span>
                          </td>
                          <td>
                            {log.shipment ? (
                              <Link
                                to={`/shipments/${log.shipment}`}
                                style={{ color: 'var(--accent)', fontWeight: 600, fontFamily: 'monospace', fontSize: '0.82rem' }}
                              >
                                #{log.shipment}
                              </Link>
                            ) : (
                              <span className="text-muted">—</span>
                            )}
                          </td>
                          <td style={{ maxWidth: '300px', fontFamily: 'monospace', fontSize: '0.76rem' }}>
                            {typeof log.predicted_value === 'object'
                              ? JSON.stringify(log.predicted_value).slice(0, 80) + '...'
                              : String(log.predicted_value)}
                          </td>
                          <td className="text-muted" style={{ fontSize: '0.78rem' }}>
                            {log.model_version || 'v1.0'}
                          </td>
                          <td className="text-muted" style={{ whiteSpace: 'nowrap' }}>
                            {new Date(log.predicted_at).toLocaleString('en-IN')}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {mlTotalPages > 1 && (
                  <div className="flex items-center justify-between px-5 py-3 border-t">
                    <div className="text-xs text-muted">
                      Showing {(mlPage - 1) * pageSize + 1}–{Math.min(mlPage * pageSize, mlCount)} of {mlCount}
                    </div>
                    <div className="flex items-center gap-2">
                      <button
                        onClick={() => setMlPage(p => Math.max(1, p - 1))}
                        disabled={mlPage <= 1}
                        className="btn btn-ghost text-xs"
                        style={{ padding: '4px 10px' }}
                      >
                        <ChevronLeft size={14} /> Previous
                      </button>
                      <span className="text-xs font-semibold text-secondary px-2">
                        Page {mlPage} of {mlTotalPages}
                      </span>
                      <button
                        onClick={() => setMlPage(p => Math.min(mlTotalPages, p + 1))}
                        disabled={mlPage >= mlTotalPages}
                        className="btn btn-ghost text-xs"
                        style={{ padding: '4px 10px' }}
                      >
                        Next <ChevronRight size={14} />
                      </button>
                    </div>
                  </div>
                )}
              </>
            )}
          </div>
        )}

        {/* ── Audit Log Tab ─────────────────────────────────────── */}
        {tab === 'audit' && (
          <div>
            {auditLogs.isLoading ? (
              <LoadingSpinner text="Retrieving database trigger audit trail..." />
            ) : audits.length === 0 ? (
              <div className="p-5">
                <EmptyState
                  title="Audit log empty"
                  description="PostgreSQL triggers write immutable records here on every insert, update, or state transition."
                />
              </div>
            ) : (
              <>
                <div className="table-container">
                  <table className="data-table">
                    <thead>
                      <tr>
                        {['Action', 'Table', 'Record ID', 'Changed By', 'Timestamp'].map(h => (
                          <th key={h}>{h}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {audits.map(log => (
                        <tr key={log.id}>
                          <td>
                            <span
                              style={{
                                fontSize: '0.72rem',
                                padding: '2px 7px',
                                borderRadius: '4px',
                                fontWeight: 700,
                                backgroundColor:
                                  log.action === 'INSERT'
                                    ? 'color-mix(in srgb, var(--success) 15%, transparent)'
                                    : log.action === 'UPDATE'
                                    ? 'color-mix(in srgb, var(--warning) 15%, transparent)'
                                    : 'color-mix(in srgb, var(--danger) 15%, transparent)',
                                color:
                                  log.action === 'INSERT'
                                    ? 'var(--success)'
                                    : log.action === 'UPDATE'
                                    ? 'var(--warning)'
                                    : 'var(--danger)'
                              }}
                            >
                              {log.action}
                            </span>
                          </td>
                          <td style={{ fontFamily: 'monospace', fontSize: '0.8rem' }}>
                            {log.table_name}
                          </td>
                          <td className="text-muted" style={{ fontFamily: 'monospace', fontSize: '0.8rem' }}>
                            {log.record_id}
                          </td>
                          <td>
                            {log.changed_by || 'system'}
                          </td>
                          <td className="text-muted" style={{ whiteSpace: 'nowrap' }}>
                            {new Date(log.changed_at).toLocaleString('en-IN')}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {auditTotalPages > 1 && (
                  <div className="flex items-center justify-between px-5 py-3 border-t">
                    <div className="text-xs text-muted">
                      Showing {(auditPage - 1) * pageSize + 1}–{Math.min(auditPage * pageSize, auditCount)} of {auditCount}
                    </div>
                    <div className="flex items-center gap-2">
                      <button
                        onClick={() => setAuditPage(p => Math.max(1, p - 1))}
                        disabled={auditPage <= 1}
                        className="btn btn-ghost text-xs"
                        style={{ padding: '4px 10px' }}
                      >
                        <ChevronLeft size={14} /> Previous
                      </button>
                      <span className="text-xs font-semibold text-secondary px-2">
                        Page {auditPage} of {auditTotalPages}
                      </span>
                      <button
                        onClick={() => setAuditPage(p => Math.min(auditTotalPages, p + 1))}
                        disabled={auditPage >= auditTotalPages}
                        className="btn btn-ghost text-xs"
                        style={{ padding: '4px 10px' }}
                      >
                        Next <ChevronRight size={14} />
                      </button>
                    </div>
                  </div>
                )}
              </>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
