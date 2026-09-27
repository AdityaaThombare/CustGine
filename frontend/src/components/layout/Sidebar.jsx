import React from 'react'
import { NavLink } from 'react-router-dom'
import { LayoutDashboard, Ship, BrainCircuit, BarChart3, Plus, Anchor, ChevronLeft } from 'lucide-react'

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
      style={{
        width:      isOpen ? '250px' : '0px',
        minWidth:   isOpen ? '250px' : '0px',
        opacity:    isOpen ? 1 : 0,
        visibility: isOpen ? 'visible' : 'hidden',
        transition: 'width 0.22s cubic-bezier(0.4,0,0.2,1), opacity 0.18s ease, min-width 0.22s cubic-bezier(0.4,0,0.2,1)',
        backgroundColor: 'var(--sidebar-bg)',
        borderRight: isOpen ? '1px solid var(--border)' : 'none',
        display: 'flex',
        flexDirection: 'column',
        overflow: 'hidden',
        whiteSpace: 'nowrap',
        flexShrink: 0,
        zIndex: 9,
      }}
    >
      {/* ── Header ───────────────────────────────────────────── */}
      <div className="flex items-center justify-between px-5 py-3 border-b">
        <div className="flex items-center gap-3">
          <div style={{
            width: 34, height: 34,
            backgroundColor: 'var(--accent)',
            borderRadius: '9px',
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            color: '#fff', flexShrink: 0,
          }}>
            <Anchor size={18} aria-hidden="true" />
          </div>
          <div>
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
          className="icon-btn"
          aria-label="Collapse navigation"
          aria-expanded={isOpen}
          title="Collapse navigation"
          style={{ border: 'none', background: 'transparent' }}
        >
          <ChevronLeft size={18} />
        </button>
      </div>

      {/* ── New Shipment CTA ─────────────────────────────────── */}
      <div className="p-4">
        <button
          onClick={onNewShipment}
          className="btn btn-primary w-full"
          style={{ justifyContent: 'center', fontSize: '0.96rem', borderRadius: '10px', padding: '0.7rem 1rem' }}
        >
          <Plus size={18} aria-hidden="true" />
          File New Shipment
        </button>
      </div>

      {/* ── Nav links ────────────────────────────────────────── */}
      <nav role="navigation" style={{ flex: 1, padding: '0.25rem 0.75rem' }}>
        <div
          className="text-xs font-bold text-muted uppercase tracking-wide"
          style={{ padding: '0.5rem 0.65rem 0.45rem' }}
        >
          Navigation
        </div>

        {navItems.map(({ to, icon: Icon, label }) => (
          <NavLink
            key={to}
            to={to}
            aria-current={({ isActive }) => isActive ? 'page' : undefined}
            style={({ isActive }) => ({
              display: 'flex',
              alignItems: 'center',
              gap: '0.8rem',
              padding: '0.75rem 0.9rem',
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
            <span>{label}</span>
          </NavLink>
        ))}
      </nav>

      {/* ── Footer ───────────────────────────────────────────── */}
      <div className="border-t p-3 text-center text-xs text-muted">
        Customs Engine v1.0
      </div>
    </aside>
  )
}
