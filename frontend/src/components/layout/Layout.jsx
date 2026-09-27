import React, { useState } from 'react'
import { Outlet } from 'react-router-dom'
import Sidebar from './Sidebar'
import Topbar from './Topbar'
import NewShipmentPanel from './NewShipmentPanel'

export default function Layout() {
  const [panelOpen, setPanelOpen] = useState(false)
  const [sidebarOpen, setSidebarOpen] = useState(() => {
    const saved = localStorage.getItem('sidebar_open')
    return saved !== null ? saved === 'true' : true
  })

  const toggleSidebar = () => {
    setSidebarOpen(prev => {
      const next = !prev
      localStorage.setItem('sidebar_open', String(next))
      return next
    })
  }

  return (
    // Expose sidebar width as a CSS variable so panels can position relative to it
    <div
      style={{
        display: 'flex',
        height: '100vh',
        overflow: 'hidden',
        backgroundColor: 'var(--bg-primary)',
        '--sidebar-width': sidebarOpen ? '250px' : '0px',
      }}
    >
      <Sidebar
        isOpen={sidebarOpen}
        onToggle={toggleSidebar}
        onNewShipment={() => setPanelOpen(true)}
        panelOpen={panelOpen}
      />

      <div className="flex flex-col flex-1 overflow-hidden min-w-0">
        <Topbar sidebarOpen={sidebarOpen} onToggleSidebar={toggleSidebar} />
        <main
          role="main"
          className="page-enter"
          style={{ flex: 1, overflow: 'auto', padding: '1.5rem' }}
        >
          <Outlet />
        </main>
      </div>

      <NewShipmentPanel open={panelOpen} onClose={() => setPanelOpen(false)} />
    </div>
  )
}
