import { RISK_HIGH_THRESHOLD, RISK_MEDIUM_THRESHOLD } from '../lib/chartConfig'
import React, { useState, useEffect } from 'react'
import { Link } from 'react-router-dom'
import { Search, ChevronLeft, ChevronRight } from 'lucide-react'
import StatusBadge from '../components/ui/StatusBadge'
import LoadingSpinner from '../components/ui/LoadingSpinner'
import EmptyState from '../components/ui/EmptyState'
import { useShipments } from '../api/shipments'
import { useDebounce } from '../hooks/useDebounce'
import { STATUSES } from '../lib/chartConfig'

export default function ShipmentsPage() {
  const [searchInput, setSearchInput] = useState('')
  const debouncedSearch = useDebounce(searchInput, 300)
  const [status, setStatus] = useState('')
  const [direction, setDirection] = useState('')
  const [page, setPage] = useState(1)

  // Reset page to 1 whenever search or filter changes
  useEffect(() => {
    setPage(1)
  }, [debouncedSearch, status, direction])

  const { data, isLoading, isError, refetch } = useShipments({
    page,
    search: debouncedSearch || undefined,
    status: status || undefined,
    direction: direction || undefined
  })

  const shipments = Array.isArray(data) ? data : (data?.results || [])
  const totalCount = typeof data?.count === 'number' ? data.count : shipments.length
  const pageSize = 25
  const totalPages = Math.max(1, Math.ceil(totalCount / pageSize))

  return (
    <div className="flex flex-col gap-4">
      {/* ── Filters bar ────────────────────────────────────────── */}
      <div className="card-flat p-4 flex items-center gap-3 flex-wrap">
        <div style={{ position: 'relative', flex: 1, minWidth: '220px' }}>
          <Search
            size={15}
            aria-hidden="true"
            style={{
              position: 'absolute',
              left: '12px',
              top: '50%',
              transform: 'translateY(-50%)',
              color: 'var(--text-muted)',
              pointerEvents: 'none'
            }}
          />
          <input
            type="search"
            value={searchInput}
            onChange={e => setSearchInput(e.target.value)}
            placeholder="Search by ref, carrier, port, country..."
            className="input"
            style={{ paddingLeft: '2.3rem' }}
            aria-label="Search shipments"
          />
        </div>

        <select
          value={status}
          onChange={e => setStatus(e.target.value)}
          className="input"
          style={{ width: 'auto', minWidth: '150px' }}
          aria-label="Filter by shipment status"
        >
          {STATUSES.map(s => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </select>

        <select
          value={direction}
          onChange={e => setDirection(e.target.value)}
          className="input"
          style={{ width: 'auto', minWidth: '130px' }}
          aria-label="Filter by trade direction"
        >
          <option value="">All Directions</option>
          <option value="IMPORT">Import</option>
          <option value="EXPORT">Export</option>
        </select>

        <div className="text-xs text-muted" style={{ marginLeft: 'auto', whiteSpace: 'nowrap' }}>
          {totalCount} total {totalCount === 1 ? 'shipment' : 'shipments'}
        </div>
      </div>

      {/* ── Table & State Handling ─────────────────────────────── */}
      <div className="card-flat">
        {isLoading ? (
          <LoadingSpinner text="Fetching shipments list..." />
        ) : isError ? (
          <div className="p-5 text-center flex flex-col items-center gap-3">
            <EmptyState
              title="Unable to load shipments"
              description="An error occurred while communicating with the clearance server."
            />
            <button onClick={() => refetch()} className="btn btn-ghost text-sm">
              Retry Query
            </button>
          </div>
        ) : shipments.length === 0 ? (
          <div className="p-5">
            <EmptyState
              title="No shipments found"
              description="No consignment records match your active search or filter criteria."
            />
          </div>
        ) : (
          <div className="table-container">
            <table className="data-table">
              <thead>
                <tr>
                  {['Reference', 'Status', 'Direction', 'Carrier', 'Port of Entry', 'Origin / Dest.', 'Risk Score', 'Filed On'].map(h => (
                    <th key={h}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {shipments.map((ship) => (
                  <tr key={ship.id}>
                    <td>
                      <Link
                        to={`/shipments/${ship.id}`}
                        style={{
                          color: 'var(--accent)',
                          fontWeight: 600,
                          fontFamily: 'monospace',
                          fontSize: '0.84rem'
                        }}
                      >
                        {ship.shipment_ref}
                      </Link>
                      {ship.is_demo && <span className="demo-record-badge">DEMO</span>}
                    </td>
                    <td>
                      <StatusBadge status={ship.status} />
                    </td>
                    <td>
                      <span
                        style={{
                          fontSize: '0.72rem',
                          padding: '2px 8px',
                          borderRadius: '4px',
                          backgroundColor:
                            ship.direction === 'IMPORT'
                              ? 'color-mix(in srgb, var(--ctp-blue) 15%, transparent)'
                              : 'color-mix(in srgb, var(--success) 15%, transparent)',
                          color: ship.direction === 'IMPORT' ? 'var(--ctp-blue)' : 'var(--success)',
                          fontWeight: 600,
                          letterSpacing: '0.03em'
                        }}
                      >
                        {ship.direction}
                      </span>
                    </td>
                    <td style={{ maxWidth: '140px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {ship.carrier_name || '—'}
                    </td>
                    <td style={{ maxWidth: '160px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {ship.port_of_entry || '—'}
                    </td>
                    <td>
                      {ship.origin_country || '—'}
                    </td>
                    <td>
                      <span
                        style={{
                          color:
                            ship.risk_score > RISK_HIGH_THRESHOLD
                              ? 'var(--danger)'
                              : ship.risk_score > RISK_MEDIUM_THRESHOLD
                              ? 'var(--warning)'
                              : 'var(--success)',
                          fontWeight: 600
                        }}
                      >
                        {ship.risk_score != null ? `${(ship.risk_score * 100).toFixed(0)}%` : '—'}
                      </span>
                      {ship.fraud_flag && (
                        <span
                          style={{
                            marginLeft: '6px',
                            fontSize: '0.65rem',
                            background: 'color-mix(in srgb, var(--danger) 15%, transparent)',
                            color: 'var(--danger)',
                            borderRadius: '4px',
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
        )}

        {/* ── Pagination Footer ─────────────────────────────────── */}
        {!isLoading && !isError && totalCount > 0 && (
          <div
            className="flex items-center justify-between px-5 py-3 border-t"
            style={{ backgroundColor: 'var(--bg-surface)' }}
          >
            <div className="text-xs text-muted">
              Showing {(page - 1) * pageSize + 1}–{Math.min(page * pageSize, totalCount)} of {totalCount}
            </div>

            <div className="flex items-center gap-2">
              <button
                onClick={() => setPage(p => Math.max(1, p - 1))}
                disabled={page <= 1}
                className="btn btn-ghost text-xs"
                style={{ padding: '4px 10px' }}
                aria-label="Previous page"
              >
                <ChevronLeft size={14} /> Previous
              </button>

              <span className="text-xs font-semibold text-secondary px-2">
                Page {page} of {totalPages}
              </span>

              <button
                onClick={() => setPage(p => Math.min(totalPages, p + 1))}
                disabled={page >= totalPages}
                className="btn btn-ghost text-xs"
                style={{ padding: '4px 10px' }}
                aria-label="Next page"
              >
                Next <ChevronRight size={14} />
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

