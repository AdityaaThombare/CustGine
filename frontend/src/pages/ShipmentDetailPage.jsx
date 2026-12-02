import { RISK_HIGH_THRESHOLD, RISK_MEDIUM_THRESHOLD } from '../lib/chartConfig'
import React, { useState } from 'react'
import { useParams, Link } from 'react-router-dom'
import { ArrowLeft, CreditCard, ShieldAlert, CheckCircle2, RotateCw } from 'lucide-react'
import StatusBadge from '../components/ui/StatusBadge'
import LoadingSpinner from '../components/ui/LoadingSpinner'
import EmptyState from '../components/ui/EmptyState'
import Section from '../components/ui/Section'
import Field from '../components/ui/Field'
import { useShipment } from '../api/shipments'
import { useProfile } from '../api/profile'
import api from '../api/client'
import { useQueryClient } from '@tanstack/react-query'
import { useToast } from '../contexts/ToastContext'

export default function ShipmentDetailPage() {
  const { id } = useParams()
  const qc = useQueryClient()
  const toast = useToast()
  const { data: profile } = useProfile()
  const { data: ship, isLoading, isError } = useShipment(id)
  const [payingId, setPayingId] = useState(null)
  const [rescoring, setRescoring] = useState(false)

  const canPay = Boolean(
    profile && (
      profile.role === 'CUSTOMS_OFFICER' ||
      profile.role === 'ADMIN' ||
      profile.is_superuser ||
      (profile.role === 'IMPORTER_EXPORTER' && (
        profile.id === ship?.importer_exporter ||
        profile.username === ship?.importer_exporter_username
      ))
    )
  )

  const handleRescore = async () => {
    setRescoring(true)
    try {
      await api.post(`/api/shipments/${id}/rescore/`)
      toast.success('ML Risk Engine execution initiated.')
      qc.invalidateQueries({ queryKey: ['shipment', id] })
      qc.invalidateQueries({ queryKey: ['shipments'] })
    } catch (e) {
      toast.error('Rescore failed: ' + (e.response?.data?.detail || e.message))
    } finally {
      setRescoring(false)
    }
  }

  if (isLoading) return <LoadingSpinner text="Loading consignment and declaration details..." />

  if (isError || !ship) {
    return (
      <div className="card p-5 text-center flex flex-col items-center gap-3">
        <EmptyState
          title="Shipment Not Found"
          description="The requested consignment could not be located or may have been deleted."
        />
        <Link to="/shipments" className="btn btn-ghost text-sm mt-2">
          <ArrowLeft size={14} /> Back to Shipments
        </Link>
      </div>
    )
  }

  const handlePay = async (paymentId) => {
    setPayingId(paymentId)
    try {
      await api.post(`/api/payments/${paymentId}/mark_completed/`, {
        gateway_reference: `ICEGATE-${Date.now()}`
      })
      toast.success('Duty payment confirmed via ICEGATE gateway callback.')
      qc.invalidateQueries({ queryKey: ['shipment', id] })
      qc.invalidateQueries({ queryKey: ['shipments'] })
    } catch (e) {
      toast.error('Payment execution failed: ' + (e.response?.data?.detail || e.message))
    } finally {
      setPayingId(null)
    }
  }

  return (
    <div className="flex flex-col gap-4" style={{ maxWidth: '1080px' }}>
      {/* ── Header Breadcrumb & Status Bar ─────────────────────── */}
      <div className="flex items-center gap-3 flex-wrap">
        <Link
          to="/shipments"
          className="flex items-center gap-1 text-muted text-sm"
          style={{ textDecoration: 'none' }}
        >
          <ArrowLeft size={14} /> Back to Shipments
        </Link>
        <span className="text-muted">/</span>
        <span style={{ fontFamily: 'monospace', fontWeight: 700, color: 'var(--text-primary)', fontSize: '1.05rem' }}>
          {ship.shipment_ref}
        </span>
        {ship.is_demo && <span className="demo-record-badge">DEMO DATA</span>}
        <StatusBadge status={ship.status} />

        {ship.fraud_flag && (
          <span
            style={{
              fontSize: '0.74rem',
              backgroundColor: 'color-mix(in srgb, var(--danger) 15%, transparent)',
              color: 'var(--danger)',
              borderRadius: '6px',
              padding: '2px 8px',
              fontWeight: 700,
              display: 'flex',
              alignItems: 'center',
              gap: '4px'
            }}
          >
            <ShieldAlert size={13} /> RMS Fraud Risk Alert
          </span>
        )}

        <button
          onClick={handleRescore}
          disabled={rescoring || !ship.declarations?.length}
          className="btn btn-ghost"
          style={{
            marginLeft: 'auto',
            display: 'flex',
            alignItems: 'center',
            gap: '6px',
            fontSize: '0.78rem',
            padding: '4px 12px',
            border: '1px solid var(--border)',
            borderRadius: '6px',
            cursor: 'pointer',
            backgroundColor: 'var(--bg-elevated)',
            color: 'var(--text-primary)'
          }}
          title="Manually re-run ML Risk Model and Clearance ETA"
        >
          <RotateCw size={13} style={{ animation: rescoring ? 'spin 1s linear infinite' : 'none' }} />
          {rescoring ? 'Scoring...' : 'Re-run ML Engine'}
        </button>
      </div>

      {/* ── Top Grid: Consignment Routing + Risk Analytics ──────── */}
      <div className="grid-2">
        <Section title="Consignment Routing & Logistics">
          <div className="flex flex-col gap-3">
            <Field label="Reference ID">
              <span style={{ fontFamily: 'monospace', fontWeight: 600, color: 'var(--accent)' }}>
                {ship.shipment_ref}
              </span>
            </Field>
            <Field label="Trade Direction">
              <span
                style={{
                  fontSize: '0.74rem',
                  padding: '2px 7px',
                  borderRadius: '4px',
                  fontWeight: 600,
                  backgroundColor:
                    ship.direction === 'IMPORT'
                      ? 'color-mix(in srgb, var(--ctp-blue) 15%, transparent)'
                      : 'color-mix(in srgb, var(--success) 15%, transparent)',
                  color: ship.direction === 'IMPORT' ? 'var(--ctp-blue)' : 'var(--success)'
                }}
              >
                {ship.direction}
              </span>
            </Field>
            <Field label="Carrier Name">{ship.carrier_name}</Field>
            <Field label="Customs Port of Entry">{ship.port_of_entry}</Field>
            <Field label="Origin / Destination Country">{ship.origin_country}</Field>
            <Field label="Filing Timestamp">
              {ship.created_at ? new Date(ship.created_at).toLocaleString('en-IN') : '—'}
            </Field>
            {ship.cleared_at && (
              <Field label="Customs Clearance Timestamp">
                <span className="text-success font-semibold">
                  {new Date(ship.cleared_at).toLocaleString('en-IN')}
                </span>
              </Field>
            )}
          </div>
        </Section>

        <Section title="Risk Assessment & ML Inference">
          <div className="flex flex-col gap-3">
            <Field label="Calculated Risk Score">
              <span
                style={{
                  fontWeight: 700,
                  color:
                    ship.risk_score > RISK_HIGH_THRESHOLD
                      ? 'var(--danger)'
                      : ship.risk_score > RISK_MEDIUM_THRESHOLD
                      ? 'var(--warning)'
                      : 'var(--success)'
                }}
              >
                {ship.risk_score != null ? `${(ship.risk_score * 100).toFixed(1)}%` : 'Awaiting computation'}
              </span>
            </Field>
            <Field label="RMS Anomaly Indicator">
              {ship.fraud_flag ? (
                <span className="text-danger font-semibold">⚠ Flagged for targeted scrutiny</span>
              ) : (
                <span className="text-success font-semibold flex items-center gap-1">
                  <CheckCircle2 size={14} /> Normal (Green Channel)
                </span>
              )}
            </Field>
            <Field label="Predicted Clearance Duration">
              {ship.predicted_clearance_days
                ? `${ship.predicted_clearance_days.toFixed(1)} business days`
                : 'Evaluating workflow...'}
            </Field>
            <Field label="Authorized Filer">
              {ship.importer_exporter_username || 'Authorized Customs Broker'}
            </Field>
            <Field label="Record Last Synchronized">
              {ship.updated_at ? new Date(ship.updated_at).toLocaleString('en-IN') : '—'}
            </Field>
          </div>
        </Section>
      </div>

      {/* ── Itemized Declarations ───────────────────────────────── */}
      <Section title={`Itemized Cargo Declarations (${ship.declarations?.length || 0})`}>
        {(!ship.declarations || ship.declarations.length === 0) ? (
          <EmptyState
            title="No declarations filed"
            description="Commodity items and HS codes have not been declared for this consignment yet."
          />
        ) : (
          <div className="table-container">
            <table className="data-table">
              <thead>
                <tr>
                  {['HS Code', 'Goods Description', 'Declared Value (INR)', 'Assessed Duty', 'Quantity', 'Unit'].map(h => (
                    <th key={h}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {ship.declarations.map(d => (
                  <tr key={d.id}>
                    <td>
                      <span style={{ fontFamily: 'monospace', color: 'var(--accent)', fontWeight: 600 }}>
                        {d.hs_code}
                      </span>
                    </td>
                    <td>{d.product_description}</td>
                    <td className="font-semibold">
                      ₹{Number(d.declared_value_inr).toLocaleString('en-IN')}
                    </td>
                    <td>
                      {d.duty_assessment ? (
                        <div style={{ fontSize: '0.76rem', lineHeight: 1.3 }}>
                          <span className="font-semibold text-primary">₹{Number(d.duty_assessment.total_payable_inr).toLocaleString('en-IN')}</span>
                          <div className="text-muted" style={{ fontSize: '0.7rem' }}>
                            Duty: ₹{Number(d.duty_assessment.duty_amount_inr).toLocaleString('en-IN')} | IGST: ₹{Number(d.duty_assessment.igst_amount_inr).toLocaleString('en-IN')}
                          </div>
                        </div>
                      ) : (
                        <span className="text-muted text-xs italic">Awaiting assessment</span>
                      )}
                    </td>
                    <td>{d.quantity}</td>
                    <td className="text-muted">{d.unit}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      {/* ── Physical Inspections & Examination ──────────────────── */}
      <Section title={`Customs Examinations & Inspections (${ship.inspections?.length || 0})`}>
        {(!ship.inspections || ship.inspections.length === 0) ? (
          <EmptyState
            title="No examinations scheduled"
            description="RMS risk scoring has cleared this consignment without mandatory physical inspection."
          />
        ) : (
          <div className="table-container">
            <table className="data-table">
              <thead>
                <tr>
                  {['Examination Type', 'Inspector', 'Outcome', 'Inspector Notes', 'Examined At'].map(h => (
                    <th key={h}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {ship.inspections.map(i => (
                  <tr key={i.id}>
                    <td>{i.inspection_type}</td>
                    <td className="font-medium text-primary">
                      {i.inspector_username || 'Customs Inspector'}
                    </td>
                    <td>
                      <StatusBadge status={i.result} />
                    </td>
                    <td style={{ maxWidth: '280px' }} className="text-muted">
                      {i.notes || '—'}
                    </td>
                    <td className="text-muted" style={{ whiteSpace: 'nowrap' }}>
                      {i.inspected_at ? new Date(i.inspected_at).toLocaleString('en-IN') : 'Pending Schedule'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      {/* ── Customs Duty Payments ───────────────────────────────── */}
      <Section title={`Customs Duty Assessments & Payments (${ship.payments?.length || 0})`}>
        {(!ship.payments || ship.payments.length === 0) ? (
          <EmptyState
            title="No duty assessments filed"
            description="Formal duty assessment has not been triggered or this consignment is duty-exempt."
          />
        ) : (
          <div className="table-container">
            <table className="data-table">
              <thead>
                <tr>
                  {['Amount (INR)', 'Payment Status', 'Gateway Reference', 'Payment Date', 'Action'].map(h => (
                    <th key={h}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {ship.payments.map(p => (
                  <tr key={p.id}>
                    <td className="font-semibold text-primary">
                      ₹{Number(p.amount_inr).toLocaleString('en-IN')}
                    </td>
                    <td>
                      <StatusBadge status={p.status} />
                    </td>
                    <td style={{ fontFamily: 'monospace', fontSize: '0.78rem' }} className="text-muted">
                      {p.gateway_reference || '—'}
                    </td>
                    <td className="text-muted" style={{ whiteSpace: 'nowrap' }}>
                      {p.paid_at ? new Date(p.paid_at).toLocaleString('en-IN') : 'Pending Payment'}
                    </td>
                    <td>
                      {p.status === 'PENDING' ? (
                        canPay ? (
                          <button
                            onClick={() => handlePay(p.id)}
                            disabled={payingId === p.id}
                            className="btn btn-primary"
                            style={{
                              padding: '3px 10px',
                              fontSize: '0.75rem',
                              backgroundColor: 'var(--success)'
                            }}
                          >
                            <CreditCard size={12} />
                            {payingId === p.id ? 'Processing...' : 'Pay Duty'}
                          </button>
                        ) : (
                          <span className="text-xs text-muted">Awaiting Importer Payment</span>
                        )
                      ) : (
                        <span className="text-xs text-success font-semibold flex items-center gap-1">
                          <CheckCircle2 size={13} /> Paid
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>
    </div>
  )
}

