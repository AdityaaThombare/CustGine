import React, { useState } from 'react'
import { useLocation } from 'react-router-dom'
import { Sun, Moon, LogOut, PanelLeftClose, PanelLeft, Anchor } from 'lucide-react'
import { useAuth } from '../../contexts/AuthContext'
import { useTheme } from '../../contexts/ThemeContext'
import ProfileModal from '../profile/ProfileModal'

const PAGE_TITLES = {
  '/dashboard': 'Dashboard',
  '/shipments': 'Shipments',
  '/ml-logs':   'ML Prediction Logs',
  '/analytics': 'Analytics',
}

export default function Topbar({ sidebarOpen, onToggleSidebar }) {
  const location = useLocation()
  const { user, logout } = useAuth()
  const { theme, toggle } = useTheme()
  const [profileOpen, setProfileOpen] = useState(false)

  const currentTitle = PAGE_TITLES[location.pathname] ||
    (location.pathname.startsWith('/shipments/') ? 'Shipment Detail' : 'Overview')

  return (
    <>
      <header
        role="banner"
        className="flex items-center justify-between px-5"
        style={{
          height: '60px',
          backgroundColor: 'var(--bg-surface)',
          borderBottom: '1px solid var(--border)',
          flexShrink: 0,
          zIndex: 10,
        }}
      >
        {/* ── Left: toggle + brand + breadcrumb ─────────────── */}
        <div className="flex items-center gap-4">
          <button
            onClick={onToggleSidebar}
            className="icon-btn"
            aria-label={sidebarOpen ? 'Collapse sidebar' : 'Expand sidebar'}
            title={sidebarOpen ? 'Collapse sidebar' : 'Expand sidebar'}
          >
            {sidebarOpen ? <PanelLeftClose size={18} /> : <PanelLeft size={18} />}
          </button>

          {/* Persistent project title */}
          <div className="flex items-center gap-2">
            <div style={{
              width: 28, height: 28,
              borderRadius: '7px',
              backgroundColor: 'var(--accent)',
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              color: '#fff', flexShrink: 0,
              boxShadow: '0 2px 4px rgba(0,0,0,0.12)',
            }}>
              <Anchor size={16} aria-hidden="true" />
            </div>
            <span style={{
              fontFamily: "'Space Grotesk', sans-serif",
              fontSize: '1.18rem',
              fontWeight: 700,
              letterSpacing: '-0.02em',
              color: 'var(--text-primary)',
              whiteSpace: 'nowrap',
            }}>
              Customs Clearance Engine
            </span>
          </div>

          {/* Breadcrumb separator + page name */}
          <span className="text-muted" style={{ fontSize: '1.1rem', fontWeight: 300 }}>/</span>
          <span className="text-sm font-semibold text-secondary whitespace-nowrap">
            {currentTitle}
          </span>
        </div>

        {/* ── Right: theme toggle + user pill ───────────────── */}
        <div className="flex items-center gap-2">
          <button
            onClick={toggle}
            className="icon-btn"
            aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} mode`}
            title={`Switch to ${theme === 'dark' ? 'light' : 'dark'} mode`}
          >
            {theme === 'dark' ? <Sun size={16} /> : <Moon size={16} />}
          </button>

          {/* User pill — Clickable to view & edit profile */}
          <div
            className="flex items-center gap-2"
            style={{
              backgroundColor: 'var(--bg-elevated)',
              border: '1px solid var(--border)',
              borderRadius: '8px',
              padding: '4px 10px',
              transition: 'background-color 0.15s ease, border-color 0.15s ease',
            }}
          >
            <button
              onClick={() => setProfileOpen(true)}
              style={{
                background: 'none',
                border: 'none',
                padding: 0,
                display: 'flex',
                alignItems: 'center',
                gap: '0.55rem',
                cursor: 'pointer',
                fontFamily: 'inherit'
              }}
              title="Click to view and edit profile"
              aria-label="Open profile settings"
            >
              <div style={{
                width: 26, height: 26,
                borderRadius: '50%',
                backgroundColor: 'var(--accent)',
                color: '#fff',
                display: 'flex', alignItems: 'center', justifyContent: 'center',
                fontSize: '0.78rem', fontWeight: 700,
                boxShadow: '0 2px 6px rgba(0,0,0,0.15)'
              }}>
                {user?.username?.[0]?.toUpperCase() || 'A'}
              </div>
              <span className="text-sm font-semibold text-primary" style={{ maxWidth: '120px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {user?.username || 'Admin'}
              </span>
            </button>

            <span style={{ color: 'var(--border)', margin: '0 2px' }}>|</span>

            <button
              onClick={logout}
              className="icon-btn"
              aria-label="Log out"
              title="Log out"
              style={{ border: 'none', background: 'none', padding: '2px' }}
            >
              <LogOut size={15} />
            </button>
          </div>
        </div>
      </header>

      {/* ── Profile Viewer & Editor Modal ─────────────────── */}
      <ProfileModal
        open={profileOpen}
        onClose={() => setProfileOpen(false)}
      />
    </>
  )
}
