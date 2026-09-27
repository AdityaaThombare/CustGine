import React, { useState, useEffect } from 'react'
import {
  X, User, Mail, Phone, Building2, ShieldCheck, ShieldAlert,
  Calendar, Edit3, Save, CheckCircle2, Lock
} from 'lucide-react'
import { useProfile, useUpdateProfile } from '../../api/profile'
import { useToast } from '../../contexts/ToastContext'
import LoadingSpinner from '../ui/LoadingSpinner'

export default function ProfileModal({ open, onClose }) {
  const { data: profile, isLoading, isError, refetch } = useProfile()
  const updateProfile = useUpdateProfile()
  const toast = useToast()

  const [isEditing, setIsEditing] = useState(false)
  const [formData, setFormData] = useState({
    first_name: '',
    last_name: '',
    email: '',
    phone_number: '',
    organization_name: '',
    iec_code: ''
  })

  // Sync form data whenever profile loads or changes
  useEffect(() => {
    if (profile) {
      setFormData({
        first_name: profile.first_name || '',
        last_name: profile.last_name || '',
        email: profile.email || '',
        phone_number: profile.phone_number || '',
        organization_name: profile.organization_name || '',
        iec_code: profile.iec_code || ''
      })
    }
  }, [profile])

  // Escape key closes modal
  useEffect(() => {
    if (!open) return
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') {
        setIsEditing(false)
        onClose()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [open, onClose])

  if (!open) return null

  const handleSave = async (e) => {
    e.preventDefault()
    try {
      await updateProfile.mutateAsync(formData)
      toast.success('Profile details updated successfully!')
      setIsEditing(false)
    } catch (err) {
      const errData = err.response?.data
      let msg = 'Failed to update profile. Please verify your details.'
      if (typeof errData === 'string') msg = errData
      else if (errData && typeof errData === 'object') {
        const first = Object.values(errData)[0]
        msg = Array.isArray(first) ? first[0] : String(first)
      }
      toast.error(msg)
    }
  }

  const fullName = [profile?.first_name, profile?.last_name].filter(Boolean).join(' ') || profile?.username || 'User'
  const initials = (profile?.first_name?.[0] || profile?.username?.[0] || 'U').toUpperCase()

  return (
    <>
      {/* ── Overlay ─────────────────────────────────────────── */}
      <div
        className="backdrop"
        onClick={() => {
          setIsEditing(false)
          onClose()
        }}
        aria-hidden="true"
      />

      {/* ── Modal Dialog ────────────────────────────────────── */}
      <div
        role="dialog"
        aria-modal="true"
        aria-label="User Profile"
        style={{
          position: 'fixed',
          top: '50%',
          left: '50%',
          transform: 'translate(-50%, -50%)',
          width: '100%',
          maxWidth: '560px',
          maxHeight: '90vh',
          backgroundColor: 'var(--bg-surface)',
          border: '1px solid var(--border)',
          borderRadius: '16px',
          boxShadow: '0 16px 36px rgba(0, 0, 0, 0.28)',
          zIndex: 100,
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
          animation: 'fadeIn 0.2s ease-out'
        }}
      >
        {/* ── Modal Header ──────────────────────────────────── */}
        <div className="flex items-center justify-between px-5 py-4 border-b">
          <div className="flex items-center gap-2 font-bold text-base text-primary">
            <User size={18} style={{ color: 'var(--accent)' }} />
            {isEditing ? 'Update Customs Profile' : 'Customs Profile & Credentials'}
          </div>
          <button
            onClick={() => {
              setIsEditing(false)
              onClose()
            }}
            className="icon-btn"
            aria-label="Close profile"
            style={{ border: 'none', background: 'transparent' }}
          >
            <X size={18} />
          </button>
        </div>

        {/* ── Modal Body ────────────────────────────────────── */}
        <div style={{ flex: 1, overflowY: 'auto', padding: '1.5rem' }}>
          {isLoading ? (
            <LoadingSpinner text="Fetching profile details..." />
          ) : isError ? (
            <div className="text-center p-4">
              <p className="text-danger text-sm mb-3">Unable to retrieve profile details.</p>
              <button onClick={() => refetch()} className="btn btn-ghost text-xs">
                Retry
              </button>
            </div>
          ) : (
            <div className="flex flex-col gap-4">
              {/* ── Profile Summary Card ────────────────────── */}
              <div
                className="flex items-center gap-4 p-4 rounded-lg"
                style={{
                  backgroundColor: 'var(--bg-secondary)',
                  border: '1px solid var(--border)'
                }}
              >
                <div
                  style={{
                    width: '60px',
                    height: '60px',
                    borderRadius: '50%',
                    backgroundColor: 'var(--accent)',
                    color: '#fff',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    fontSize: '1.4rem',
                    fontWeight: 700,
                    flexShrink: 0,
                    boxShadow: '0 4px 12px rgba(0,0,0,0.15)'
                  }}
                >
                  {initials}
                </div>
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <h2 className="text-base font-bold text-primary m-0" style={{ lineHeight: 1.2 }}>
                      {fullName}
                    </h2>
                    <span
                      style={{
                        fontSize: '0.7rem',
                        padding: '2px 8px',
                        borderRadius: '4px',
                        fontWeight: 700,
                        backgroundColor: 'color-mix(in srgb, var(--accent) 15%, transparent)',
                        color: 'var(--accent)',
                        letterSpacing: '0.04em'
                      }}
                    >
                      {profile?.role_display || profile?.role || 'User'}
                    </span>
                  </div>
                  <div className="text-xs text-muted mt-1 font-mono">
                    @{profile?.username}
                  </div>
                  <div className="flex items-center gap-3 mt-2 text-xs text-secondary flex-wrap">
                    {profile?.identity_verified ? (
                      <span className="text-success font-semibold flex items-center gap-1">
                        <ShieldCheck size={14} /> Verified Identity
                      </span>
                    ) : (
                      <span className="text-muted flex items-center gap-1">
                        <ShieldAlert size={14} /> Unverified
                      </span>
                    )}
                    {profile?.is_superuser && (
                      <span className="text-accent font-semibold flex items-center gap-1">
                        <CheckCircle2 size={13} /> Superuser Admin
                      </span>
                    )}
                  </div>
                </div>
              </div>

              {/* ── View / Edit Toggle Bar ──────────────────── */}
              <div className="flex justify-between items-center">
                <span className="text-xs font-bold text-muted uppercase tracking-wide">
                  {isEditing ? 'Edit Information' : 'Account Overview'}
                </span>
                {!isEditing && (
                  <button
                    type="button"
                    onClick={() => setIsEditing(true)}
                    className="btn btn-ghost text-xs"
                    style={{ padding: '4px 10px', gap: '5px' }}
                  >
                    <Edit3 size={13} /> Edit Profile
                  </button>
                )}
              </div>

              {/* ── Mode 1: View Profile ────────────────────── */}
              {!isEditing && (
                <div className="flex flex-col gap-2">
                  <div
                    className="grid-2"
                    style={{
                      backgroundColor: 'var(--bg-surface)',
                      border: '1px solid var(--border)',
                      borderRadius: '10px',
                      padding: '1rem',
                      gap: '0.85rem'
                    }}
                  >
                    <div className="flex flex-col gap-1">
                      <span className="text-xs text-muted font-semibold uppercase">Username</span>
                      <span className="text-sm font-mono text-primary">{profile?.username}</span>
                    </div>

                    <div className="flex flex-col gap-1">
                      <span className="text-xs text-muted font-semibold uppercase">Email Address</span>
                      <span className="text-sm text-primary flex items-center gap-1">
                        <Mail size={13} className="text-muted" />
                        {profile?.email || <span className="text-muted">Not provided</span>}
                      </span>
                    </div>

                    <div className="flex flex-col gap-1">
                      <span className="text-xs text-muted font-semibold uppercase">Phone Number</span>
                      <span className="text-sm text-primary flex items-center gap-1">
                        <Phone size={13} className="text-muted" />
                        {profile?.phone_number || <span className="text-muted">Not provided</span>}
                      </span>
                    </div>

                    <div className="flex flex-col gap-1">
                      <span className="text-xs text-muted font-semibold uppercase">Organization / Broker</span>
                      <span className="text-sm text-primary flex items-center gap-1">
                        <Building2 size={13} className="text-muted" />
                        {profile?.organization_name || <span className="text-muted">Independent</span>}
                      </span>
                    </div>

                    <div className="flex flex-col gap-1">
                      <span className="text-xs text-muted font-semibold uppercase">IEC Code (DGFT)</span>
                      <span className="text-sm font-mono text-accent">
                        {profile?.iec_code || <span className="text-muted">—</span>}
                      </span>
                    </div>

                    <div className="flex flex-col gap-1">
                      <span className="text-xs text-muted font-semibold uppercase">Registration Date</span>
                      <span className="text-sm text-secondary flex items-center gap-1">
                        <Calendar size={13} className="text-muted" />
                        {profile?.date_joined
                          ? new Date(profile.date_joined).toLocaleDateString('en-IN')
                          : '—'}
                      </span>
                    </div>
                  </div>
                </div>
              )}

              {/* ── Mode 2: Edit Profile Form ───────────────── */}
              {isEditing && (
                <form onSubmit={handleSave} className="flex flex-col gap-3">
                  <div className="grid-2">
                    <div>
                      <label className="text-xs font-semibold text-secondary uppercase mb-1" style={{ display: 'block' }}>
                        First Name
                      </label>
                      <input
                        type="text"
                        value={formData.first_name}
                        onChange={e => setFormData(p => ({ ...p, first_name: e.target.value }))}
                        placeholder="First name"
                        className="input"
                      />
                    </div>

                    <div>
                      <label className="text-xs font-semibold text-secondary uppercase mb-1" style={{ display: 'block' }}>
                        Last Name
                      </label>
                      <input
                        type="text"
                        value={formData.last_name}
                        onChange={e => setFormData(p => ({ ...p, last_name: e.target.value }))}
                        placeholder="Last name"
                        className="input"
                      />
                    </div>
                  </div>

                  <div>
                    <label className="text-xs font-semibold text-secondary uppercase mb-1" style={{ display: 'block' }}>
                      Email Address
                    </label>
                    <input
                      type="email"
                      value={formData.email}
                      onChange={e => setFormData(p => ({ ...p, email: e.target.value }))}
                      placeholder="customs.officer@cbic.gov.in"
                      className="input"
                    />
                  </div>

                  <div className="grid-2">
                    <div>
                      <label className="text-xs font-semibold text-secondary uppercase mb-1" style={{ display: 'block' }}>
                        Phone Number
                      </label>
                      <input
                        type="tel"
                        value={formData.phone_number}
                        onChange={e => setFormData(p => ({ ...p, phone_number: e.target.value }))}
                        placeholder="+91 98765 43210"
                        className="input"
                      />
                    </div>

                    <div>
                      <label className="text-xs font-semibold text-secondary uppercase mb-1" style={{ display: 'block' }}>
                        IEC Code (DGFT)
                      </label>
                      <input
                        type="text"
                        maxLength={10}
                        value={formData.iec_code}
                        onChange={e => setFormData(p => ({ ...p, iec_code: e.target.value.toUpperCase() }))}
                        placeholder="10-digit IEC"
                        className="input"
                        style={{ fontFamily: 'monospace' }}
                      />
                    </div>
                  </div>

                  <div>
                    <label className="text-xs font-semibold text-secondary uppercase mb-1" style={{ display: 'block' }}>
                      Organization / Agency
                    </label>
                    <input
                      type="text"
                      value={formData.organization_name}
                      onChange={e => setFormData(p => ({ ...p, organization_name: e.target.value }))}
                      placeholder="e.g. Central Board of Indirect Taxes and Customs"
                      className="input"
                    />
                  </div>

                  <div className="flex items-center gap-1 text-xs text-muted mt-1">
                    <Lock size={12} />
                    <span>Username (@{profile?.username}) and role are protected administrative identifiers.</span>
                  </div>

                  {/* Action buttons */}
                  <div className="flex justify-end gap-2 mt-3 pt-3 border-t">
                    <button
                      type="button"
                      onClick={() => setIsEditing(false)}
                      className="btn btn-ghost text-xs"
                      disabled={updateProfile.isPending}
                    >
                      Cancel
                    </button>
                    <button
                      type="submit"
                      disabled={updateProfile.isPending}
                      className="btn btn-primary text-xs"
                      style={{ gap: '5px' }}
                    >
                      <Save size={13} />
                      {updateProfile.isPending ? 'Saving...' : 'Save Changes'}
                    </button>
                  </div>
                </form>
              )}
            </div>
          )}
        </div>
      </div>
    </>
  )
}
