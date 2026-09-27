import React, { useState } from 'react'
import { X, ChevronRight, ChevronLeft, Sparkles, Check, Package } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import api from '../../api/client'
import { useCreateShipment } from '../../api/shipments'
import { useCreateDeclaration, useSuggestHSCode } from '../../api/declarations'

const COMMON_HS_CODES = [
  { code: '85171200', desc: 'Smartphones / mobile telephones' },
  { code: '84713010', desc: 'Personal computers / laptops' },
  { code: '61091000', desc: 'T-shirts, singlets, cotton knitted' },
  { code: '30049099', desc: 'Medicaments / pharmaceuticals' },
  { code: '85287200', desc: 'Colour TV monitors / displays' },
  { code: '87032291', desc: 'Motor cars, petrol 1000-1500cc' },
  { code: '40111000', desc: 'New pneumatic rubber tyres' },
  { code: '90183900', desc: 'Medical instruments / diagnostic' },
  { code: '10063000', desc: 'Semi-milled or wholly milled rice' },
  { code: '01012100', desc: 'Live horses / breeding stock' },
  { code: '72104900', desc: 'Flat-rolled zinc plated iron/steel' },
  { code: '39201090', desc: 'Plates/sheets polymer of ethylene' },
  { code: '94036000', desc: 'Wooden furniture' },
  { code: '17019900', desc: 'Refined sugar' },
  { code: '02071200', desc: 'Frozen chicken' },
]

const PORTS = [
  'JNPT Nhava Sheva',
  'ICD Tughlakabad',
  'Chennai Sea Port',
  'Kolkata Sea Port',
  'Mundra Port',
  'Cochin Sea Port',
  'ICD Patparganj'
]
const STEPS = ['Shipment', 'Commodity', 'Review']

const inputStyle = {
  width: '100%',
  padding: '0.55rem 0.75rem',
  backgroundColor: 'var(--bg-primary)',
  border: '1px solid var(--border)',
  borderRadius: '8px',
  color: 'var(--text-primary)',
  fontSize: '0.85rem',
  outline: 'none',
  boxSizing: 'border-box'
}

const Field = ({ label, children, required }) => (
  <div style={{ marginBottom: '0.85rem' }}>
    <label style={{
      display: 'block',
      fontSize: '0.73rem',
      fontWeight: 600,
      color: 'var(--text-secondary)',
      marginBottom: '0.35rem',
      textTransform: 'uppercase',
      letterSpacing: '0.04em'
    }}>
      {label}{required && <span style={{ color: 'var(--danger)', marginLeft: '3px' }}>*</span>}
    </label>
    {children}
  </div>
)

export default function NewShipmentPanel({ open, onClose }) {
  const [step, setStep] = useState(0)
  const [shipData, setShipData] = useState({
    direction: 'IMPORT',
    carrier_name: '',
    port_of_entry: '',
    origin_country: ''
  })
  const [declData, setDeclData] = useState({
    product_description: '',
    hs_code: '',
    declared_value_inr: '',
    quantity: '',
    unit: 'units'
  })
  const [aiSuggestions, setAiSuggestions] = useState([])
  const [createdShipment, setCreatedShipment] = useState(null)
  const [done, setDone] = useState(false)
  const [error, setError] = useState('')

  const queryClient = useQueryClient()
  const createShipment = useCreateShipment()
  const createDeclaration = useCreateDeclaration()
  const suggestHS = useSuggestHSCode()

  const reset = React.useCallback(() => {
    setStep(0)
    setShipData({ direction: 'IMPORT', carrier_name: '', port_of_entry: '', origin_country: '' })
    setDeclData({ product_description: '', hs_code: '', declared_value_inr: '', quantity: '', unit: 'units' })
    setAiSuggestions([])
    setCreatedShipment(null)
    setDone(false)
    setError('')
  }, [])

  const handleClose = React.useCallback(() => {
    reset()
    onClose()
  }, [onClose, reset])

  React.useEffect(() => {
    if (!open) return
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') {
        handleClose()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [open, handleClose])

  const nextStep = async () => {
    setError('')
    if (step === 0) {
      if (!shipData.carrier_name || !shipData.port_of_entry || !shipData.origin_country) {
        setError('Please fill in all required shipment fields.')
        return
      }
      setStep(1)
    } else if (step === 1) {
      if (!declData.product_description || !declData.hs_code || !declData.declared_value_inr || !declData.quantity) {
        setError('Please fill in all required declaration fields.')
        return
      }
      setStep(2)
    } else if (step === 2) {
      let createdShip = null
      try {
        const ship = await createShipment.mutateAsync(shipData)
        createdShip = ship
        setCreatedShipment(ship)
        await createDeclaration.mutateAsync({
          ...declData,
          shipment: ship.id,
          declared_value_inr: parseFloat(declData.declared_value_inr),
          quantity: parseFloat(declData.quantity)
        })
        queryClient.invalidateQueries({ queryKey: ['shipments'] })
        queryClient.invalidateQueries({ queryKey: ['stats'] })
        setDone(true)
      } catch (e) {
        if (createdShip?.id) {
          try {
            await api.delete(`/api/shipments/${createdShip.id}/`)
            setCreatedShipment(null)
          } catch {
            // ignore cleanup failure
          }
        }
        const errData = e?.response?.data
        let msg = 'Submission failed. Please check field values.'
        if (typeof errData === 'string') {
          msg = errData
        } else if (errData && typeof errData === 'object') {
          const entries = Object.entries(errData)
          if (entries.length > 0) {
            const [field, errors] = entries[0]
            const errStr = Array.isArray(errors) ? errors[0] : String(errors)
            msg = `${field.replace(/_/g, ' ')}: ${errStr}`
          }
        }
        setError(msg)
      }
    }
  }

  const handleSuggest = async () => {
    if (!declData.product_description.trim()) return
    try {
      const results = await suggestHS.mutateAsync(declData.product_description)
      setAiSuggestions(results.slice(0, 3))
    } catch {
      setError('AI suggestion service currently unreachable.')
    }
  }

  if (!open) return null

  return (
    <>
      <div
        onClick={handleClose}
        style={{
          position: 'fixed',
          inset: 0,
          backgroundColor: 'rgba(0, 0, 0, 0.45)',
          zIndex: 99,
          backdropFilter: 'blur(3px)'
        }}
      />

      <div
        className="slide-in-left"
        style={{
          position: 'fixed',
          left: 'var(--sidebar-width, 0px)',
          top: 0,
          bottom: 0,
          width: '420px',
          zIndex: 100,
          backgroundColor: 'var(--bg-surface)',
          borderRight: '1px solid var(--border)',
          display: 'flex',
          flexDirection: 'column',
          boxShadow: '8px 0 28px rgba(0,0,0,0.18)',
        }}
        role="dialog"
        aria-modal="true"
        aria-label="Manual Shipment Adder"
      >

        <div style={{
          padding: '1.25rem 1.25rem 1rem',
          borderBottom: '1px solid var(--border)',
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexShrink: 0
        }}>
          <div>
            <div style={{ fontWeight: 700, fontSize: '0.98rem', color: 'var(--text-primary)', display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
              <Package size={18} style={{ color: 'var(--accent)' }} />
              Manual Shipment Adder
            </div>
            <div style={{ fontSize: '0.74rem', color: 'var(--text-muted)', marginTop: '2px' }}>
              Left pane filing wizard &amp; auto-declaration
            </div>
          </div>
          <button
            onClick={handleClose}
            style={{
              background: 'var(--bg-elevated)',
              border: '1px solid var(--border)',
              borderRadius: '6px',
              padding: '4px',
              color: 'var(--text-muted)',
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center'
            }}
          >
            <X size={16} />
          </button>
        </div>

        <div style={{
          padding: '0.75rem 1.25rem',
          borderBottom: '1px solid var(--border)',
          display: 'flex',
          gap: '0.5rem',
          backgroundColor: 'var(--bg-secondary)',
          flexShrink: 0
        }}>
          {STEPS.map((s, i) => (
            <div key={s} style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', flex: 1 }}>
              <div style={{
                width: '22px',
                height: '22px',
                borderRadius: '50%',
                flexShrink: 0,
                backgroundColor: i <= step ? 'var(--accent)' : 'var(--bg-elevated)',
                color: i <= step ? '#ffffff' : 'var(--text-muted)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                fontSize: '0.7rem',
                fontWeight: 700
              }}>
                {i + 1}
              </div>
              <span style={{
                fontSize: '0.72rem',
                color: i === step ? 'var(--text-primary)' : 'var(--text-muted)',
                fontWeight: i === step ? 600 : 400
              }}>
                {s}
              </span>
            </div>
          ))}
        </div>

        <div style={{ flex: 1, overflowY: 'auto', padding: '1.25rem' }}>
          {done ? (
            <div style={{ textAlign: 'center', padding: '2.5rem 1rem' }}>
              <div style={{
                width: '56px',
                height: '56px',
                backgroundColor: 'color-mix(in srgb, var(--success) 15%, transparent)',
                borderRadius: '50%',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                margin: '0 auto 1.25rem',
                color: 'var(--success)'
              }}>
                <Check size={28} />
              </div>
              <div style={{ fontWeight: 700, fontSize: '1.05rem', color: 'var(--text-primary)', marginBottom: '0.4rem' }}>
                Shipment Successfully Filed!
              </div>
              <div style={{ fontSize: '0.85rem', color: 'var(--text-secondary)', marginBottom: '0.4rem' }}>
                Reference ID: <strong style={{ color: 'var(--accent)', fontFamily: 'monospace' }}>{createdShipment?.shipment_ref}</strong>
              </div>
              <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)', marginBottom: '1.75rem', lineHeight: 1.5 }}>
                ML risk assessment &amp; trigger constraints scheduled automatically. Initial status: <strong style={{ color: 'var(--ctp-blue)' }}>FILED</strong>
              </div>
              <button
                onClick={handleClose}
                style={{
                  backgroundColor: 'var(--accent)',
                  color: '#fff',
                  border: 'none',
                  borderRadius: '8px',
                  padding: '0.65rem 1.75rem',
                  fontWeight: 600,
                  fontSize: '0.85rem',
                  cursor: 'pointer'
                }}
              >
                Done
              </button>
            </div>
          ) : (
            <>
              {error && (
                <div style={{
                  backgroundColor: 'color-mix(in srgb, var(--danger) 12%, transparent)',
                  color: 'var(--danger)',
                  borderRadius: '8px',
                  padding: '0.65rem 0.85rem',
                  fontSize: '0.8rem',
                  marginBottom: '1rem',
                  border: '1px solid color-mix(in srgb, var(--danger) 25%, transparent)'
                }}>
                  {error}
                </div>
              )}

              {step === 0 && (
                <div>
                  <Field label="Shipment Direction" required>
                    <select
                      style={inputStyle}
                      value={shipData.direction}
                      onChange={e => setShipData(p => ({ ...p, direction: e.target.value }))}
                    >
                      <option value="IMPORT">Import</option>
                      <option value="EXPORT">Export</option>
                    </select>
                  </Field>

                  <Field label="Carrier Name" required>
                    <input
                      style={inputStyle}
                      placeholder="e.g. Maersk Line, Hapag-Lloyd"
                      value={shipData.carrier_name}
                      onChange={e => setShipData(p => ({ ...p, carrier_name: e.target.value }))}
                    />
                  </Field>

                  <Field label="Port of Entry / Exit" required>
                    <select
                      style={inputStyle}
                      value={shipData.port_of_entry}
                      onChange={e => setShipData(p => ({ ...p, port_of_entry: e.target.value }))}
                    >
                      <option value="">Select customs port...</option>
                      {PORTS.map(p => <option key={p} value={p}>{p}</option>)}
                    </select>
                  </Field>

                  <Field label="Origin / Destination Country" required>
                    <input
                      style={inputStyle}
                      placeholder="e.g. Germany, China, USA"
                      value={shipData.origin_country}
                      onChange={e => setShipData(p => ({ ...p, origin_country: e.target.value }))}
                    />
                  </Field>
                </div>
              )}

              {step === 1 && (
                <div>
                  <Field label="Goods Description" required>
                    <textarea
                      style={{ ...inputStyle, minHeight: '75px', resize: 'vertical' }}
                      placeholder="Describe goods accurately for customs evaluation..."
                      value={declData.product_description}
                      onChange={e => setDeclData(p => ({ ...p, product_description: e.target.value }))}
                    />
                  </Field>

                  <Field label="HS Tariff Code" required>
                    <div style={{ display: 'flex', gap: '0.5rem' }}>
                      <input
                        style={{ ...inputStyle, flex: 1 }}
                        placeholder="e.g. 85171200 or select below"
                        list="common-hs-codes"
                        value={declData.hs_code}
                        onChange={e => setDeclData(p => ({ ...p, hs_code: e.target.value }))}
                      />
                      <datalist id="common-hs-codes">
                        {COMMON_HS_CODES.map(item => (
                          <option key={item.code} value={item.code}>
                            {item.code} — {item.desc}
                          </option>
                        ))}
                      </datalist>
                      <button
                        type="button"
                        onClick={handleSuggest}
                        disabled={suggestHS.isPending || !declData.product_description}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          gap: '5px',
                          padding: '0 0.85rem',
                          backgroundColor: 'color-mix(in srgb, var(--ctp-lavender) 15%, transparent)',
                          color: 'var(--ctp-lavender)',
                          border: '1px solid color-mix(in srgb, var(--ctp-lavender) 30%, transparent)',
                          borderRadius: '8px',
                          fontSize: '0.78rem',
                          fontWeight: 600,
                          cursor: 'pointer',
                          whiteSpace: 'nowrap'
                        }}
                      >
                        <Sparkles size={13} />
                        {suggestHS.isPending ? 'Predicting...' : 'AI Suggest'}
                      </button>
                    </div>

                    {aiSuggestions.length > 0 && (
                      <div style={{
                        marginTop: '0.6rem',
                        border: '1px solid var(--border)',
                        borderRadius: '8px',
                        overflow: 'hidden',
                        backgroundColor: 'var(--bg-primary)'
                      }}>
                        <div style={{ padding: '4px 8px', fontSize: '0.7rem', color: 'var(--text-muted)', borderBottom: '1px solid var(--border)', fontWeight: 600 }}>
                          AI Recommended Matches
                        </div>
                        {aiSuggestions.map(s => (
                          <button
                            key={s.hs_code}
                            type="button"
                            onClick={() => {
                              setDeclData(p => ({ ...p, hs_code: s.hs_code }))
                              setAiSuggestions([])
                            }}
                            style={{
                              width: '100%',
                              textAlign: 'left',
                              padding: '0.55rem 0.8rem',
                              background: 'none',
                              border: 'none',
                              borderBottom: '1px solid var(--border)',
                              cursor: 'pointer',
                              display: 'flex',
                              justifyContent: 'space-between',
                              alignItems: 'center'
                            }}
                          >
                            <span style={{ fontSize: '0.8rem', color: 'var(--text-primary)' }}>
                              <strong style={{ color: 'var(--accent)' }}>{s.hs_code}</strong> — {s.description && s.description.length > 40 ? s.description.slice(0, 40) + '...' : (s.description || '')}
                            </span>
                            <span style={{ fontSize: '0.72rem', color: 'var(--text-muted)', fontWeight: 600 }}>
                              {(s.confidence * 100).toFixed(0)}%
                            </span>
                          </button>
                        ))}
                      </div>
                    )}
                  </Field>

                  <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.75rem' }}>
                    <Field label="Declared Value (INR)" required>
                      <input
                        style={inputStyle}
                        type="number"
                        min="0"
                        step="0.01"
                        placeholder="0.00"
                        value={declData.declared_value_inr}
                        onChange={e => setDeclData(p => ({ ...p, declared_value_inr: e.target.value }))}
                      />
                    </Field>
                    <Field label="Quantity" required>
                      <input
                        style={inputStyle}
                        type="number"
                        min="0"
                        step="0.001"
                        placeholder="0"
                        value={declData.quantity}
                        onChange={e => setDeclData(p => ({ ...p, quantity: e.target.value }))}
                      />
                    </Field>
                  </div>

                  <Field label="Measurement Unit">
                    <input
                      style={inputStyle}
                      placeholder="units, kg, metric tons, pieces"
                      value={declData.unit}
                      onChange={e => setDeclData(p => ({ ...p, unit: e.target.value }))}
                    />
                  </Field>
                </div>
              )}

              {step === 2 && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '0.9rem' }}>
                  <div style={{
                    backgroundColor: 'var(--bg-elevated)',
                    borderRadius: '10px',
                    padding: '1rem',
                    border: '1px solid var(--border)'
                  }}>
                    <div style={{ fontSize: '0.72rem', fontWeight: 700, color: 'var(--text-muted)', textTransform: 'uppercase', marginBottom: '0.6rem' }}>
                      Shipment Details
                    </div>
                    {[
                      ['Direction', shipData.direction],
                      ['Carrier', shipData.carrier_name],
                      ['Customs Port', shipData.port_of_entry],
                      ['Origin / Destination', shipData.origin_country]
                    ].map(([k, v]) => (
                      <div key={k} style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '0.35rem', fontSize: '0.82rem' }}>
                        <span style={{ color: 'var(--text-muted)' }}>{k}</span>
                        <span style={{ color: 'var(--text-primary)', fontWeight: 500 }}>{v}</span>
                      </div>
                    ))}
                  </div>

                  <div style={{
                    backgroundColor: 'var(--bg-elevated)',
                    borderRadius: '10px',
                    padding: '1rem',
                    border: '1px solid var(--border)'
                  }}>
                    <div style={{ fontSize: '0.72rem', fontWeight: 700, color: 'var(--text-muted)', textTransform: 'uppercase', marginBottom: '0.6rem' }}>
                      Commodity Declaration
                    </div>
                    {[
                      ['HS Code', declData.hs_code],
                      ['Product Description', declData.product_description.slice(0, 48) + '...'],
                      ['Declared Value', `₹${Number(declData.declared_value_inr).toLocaleString('en-IN')}`],
                      ['Quantity', `${declData.quantity} ${declData.unit}`]
                    ].map(([k, v]) => (
                      <div key={k} style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '0.35rem', fontSize: '0.82rem' }}>
                        <span style={{ color: 'var(--text-muted)' }}>{k}</span>
                        <span style={{ color: 'var(--text-primary)', fontWeight: 500 }}>{v}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          )}
        </div>

        {!done && (
          <div style={{
            padding: '1rem 1.25rem',
            borderTop: '1px solid var(--border)',
            display: 'flex',
            justifyContent: 'space-between',
            backgroundColor: 'var(--bg-secondary)',
            flexShrink: 0
          }}>
            <button
              onClick={() => step > 0 ? setStep(s => s - 1) : handleClose()}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: '4px',
                padding: '0.55rem 1rem',
                background: 'var(--bg-surface)',
                border: '1px solid var(--border)',
                borderRadius: '8px',
                fontSize: '0.82rem',
                color: 'var(--text-secondary)',
                cursor: 'pointer'
              }}
            >
              <ChevronLeft size={14} />
              {step === 0 ? 'Cancel' : 'Back'}
            </button>
            <button
              onClick={nextStep}
              disabled={createShipment.isPending || createDeclaration.isPending}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: '4px',
                padding: '0.55rem 1.35rem',
                backgroundColor: 'var(--accent)',
                border: 'none',
                borderRadius: '8px',
                fontSize: '0.82rem',
                fontWeight: 600,
                color: '#ffffff',
                cursor: 'pointer',
                opacity: (createShipment.isPending || createDeclaration.isPending) ? 0.7 : 1
              }}
            >
              {step === 2 ? (
                (createShipment.isPending || createDeclaration.isPending) ? 'Submitting...' : 'Confirm & File'
              ) : 'Continue'}
              {step < 2 && <ChevronRight size={14} />}
            </button>
          </div>
        )}
      </div>
    </>
  )
}
