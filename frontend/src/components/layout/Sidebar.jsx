import React from 'react'
import { NavLink } from 'react-router-dom'
import { LayoutDashboard, Ship, BrainCircuit, BarChart3, Plus, Anchor, ChevronLeft, ChevronRight } from 'lucide-react'

const navItems = [
  { to: '/dashboard', icon: LayoutDashboard, label: 'Dashboard' },
  { to: '/shipments', icon: Ship,            label: 'Shipments' },
  { to: '/ml-logs',   icon: BrainCircuit,    label: 'ML Logs'   },
  { to: '/analytics', icon: BarChart3,        label: 'Analytics' },
]

export default function Sidebar({ isOpen = true, onToggle, onNewShipment }) {
  return (
    <aside
      aria-label="Main navigation"
      className={`app-sidebar ${isOpen ? 'is-expanded' : 'is-collapsed'}`}
      style={{
        width:      isOpen ? '250px' : '72px',
        minWidth:   isOpen ? '250px' : '72px',
        opacity:    1,
        visibility: 'visible',
        transition: 'width 0.22s cubic-bezier(0.4,0,0.2,1), opacity 0.18s ease, min-width 0.22s cubic-bezier(0.4,0,0.2,1)',
        backgroundColor: 'var(--sidebar-bg)',
        borderRight: '1px solid var(--border)',
        display: 'flex',
        flexDirection: 'column',
        overflow: 'hidden',
        whiteSpace: 'nowrap',
        flexShrink: 0,
        zIndex: 9,
      }}
    >
      {/* ── Header ───────────────────────────────────────────── */}
      <div className={`app-sidebar-header flex items-center justify-between px-5 py-3 border-b ${isOpen ? '' : 'is-collapsed'}`}>
        <div className="flex items-center gap-3 sidebar-brand">
          <div style={{
            width: 34, height: 34,
            backgroundColor: 'var(--accent)',
            borderRadius: '9px',
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            color: '#fff', flexShrink: 0,
          }}>
            <Anchor size={18} aria-hidden="true" />
          </div>
          <div className="sidebar-brand-copy">
            <div className="text-base font-bold text-primary" style={{ lineHeight: 1.2 }}>
              CBIC Portal
            </div>
            <div className="text-xs text-muted" style={{ lineHeight: 1.2 }}>
              SWIFT / RMS Unified
            </div>
          </div>
        </div>

        <button
          onClick={onToggle}
          className="icon-btn app-sidebar-toggle"
          aria-expanded={isOpen}
          title={isOpen ? 'Collapse navigation' : 'Expand navigation'}
          aria-label={isOpen ? 'Collapse navigation' : 'Expand navigation'}
          style={{ border: 'none', background: 'transparent' }}
        >
          {isOpen ? <ChevronLeft size={18} /> : <ChevronRight size={18} />}
        </button>
      </div>

      {/* ── New Shipment CTA ─────────────────────────────────── */}
      <div className="sidebar-cta-wrap p-4">
        <button
          onClick={onNewShipment}
          className="btn btn-primary w-full sidebar-new-shipment"
          aria-label="File a new shipment"
          title="File a new shipment"
          style={{ justifyContent: 'center', fontSize: '0.96rem', borderRadius: '10px', padding: '0.7rem 1rem' }}
        >
          <Plus size={18} aria-hidden="true" />
          {isOpen && <span>File New Shipment</span>}
        </button>
      </div>

      {/* ── Nav links ────────────────────────────────────────── */}
      <nav role="navigation" aria-label="Application" style={{ flex: 1, padding: '0.25rem 0.75rem' }}>
        {isOpen && <div
          className="sidebar-section-label"
          style={{ padding: '0.5rem 0.65rem 0.45rem' }}
        >
          Navigation
        </div>}

        {navItems.map(({ to, icon: Icon, label }) => (
          <NavLink
            key={to}
            to={to}
            aria-label={label}
            title={label}
            aria-current={({ isActive }) => isActive ? 'page' : undefined}
            style={({ isActive }) => ({
              display: 'flex',
              alignItems: 'center',
              justifyContent: isOpen ? 'flex-start' : 'center',
              gap: isOpen ? '0.8rem' : 0,
              padding: isOpen ? '0.75rem 0.9rem' : '0.72rem 0.4rem',
              borderRadius: '9px',
              marginBottom: '4px',
              fontSize: '1.02rem',
              fontWeight: isActive ? 600 : 500,
              color: isActive ? 'var(--accent)' : 'var(--text-secondary)',
              backgroundColor: isActive ? 'var(--sidebar-active)' : 'transparent',
              textDecoration: 'none',
              transition: 'background 0.12s, color 0.12s',
            })}
          >
            <Icon size={21} aria-hidden="true" />
            {isOpen && <span className="sidebar-link-label">{label}</span>}
          </NavLink>
        ))}
      </nav>

      {/* ── Footer ───────────────────────────────────────────── */}
      <div className="app-sidebar-footer border-t p-3 text-center text-xs text-muted">
        Customs Engine v1.0
      </div>
    </aside>
  )
}
