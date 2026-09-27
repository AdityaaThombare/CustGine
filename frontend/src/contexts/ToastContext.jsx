import React, { createContext, useContext, useState, useCallback, useRef } from 'react'

const ToastContext = createContext()

export const useToast = () => useContext(ToastContext)

let _idCounter = 0

export function ToastProvider({ children }) {
  const [toasts, setToasts] = useState([])
  const timers = useRef({})

  const dismiss = useCallback((id) => {
    clearTimeout(timers.current[id])
    delete timers.current[id]
    setToasts(prev => prev.filter(t => t.id !== id))
  }, [])

  const toast = useCallback(({ message, type = 'info', duration = 4000 }) => {
    const id = ++_idCounter
    setToasts(prev => [...prev, { id, message, type }])
    timers.current[id] = setTimeout(() => dismiss(id), duration)
    return id
  }, [dismiss])

  const success = useCallback((msg, opts) => toast({ message: msg, type: 'success', ...opts }), [toast])
  const error   = useCallback((msg, opts) => toast({ message: msg, type: 'error',   ...opts }), [toast])
  const info    = useCallback((msg, opts) => toast({ message: msg, type: 'info',    ...opts }), [toast])

  return (
    <ToastContext.Provider value={{ toast, success, error, info, dismiss }}>
      {children}
      <ToastContainer toasts={toasts} onDismiss={dismiss} />
    </ToastContext.Provider>
  )
}

/* ── Inline container & toast UI ──────────────────────────────────────── */

const TYPE_STYLES = {
  success: { borderColor: 'var(--success)',  iconColor: 'var(--success)',  icon: '✓' },
  error:   { borderColor: 'var(--danger)',   iconColor: 'var(--danger)',   icon: '✕' },
  info:    { borderColor: 'var(--accent)',   iconColor: 'var(--accent)',   icon: 'ℹ' },
}

function ToastContainer({ toasts, onDismiss }) {
  if (toasts.length === 0) return null

  return (
    <div
      aria-live="polite"
      aria-atomic="false"
      style={{
        position: 'fixed',
        bottom: '1.5rem',
        right: '1.5rem',
        zIndex: 9999,
        display: 'flex',
        flexDirection: 'column',
        gap: '0.6rem',
        maxWidth: '360px',
        width: '100%',
      }}
    >
      {toasts.map(t => {
        const ts = TYPE_STYLES[t.type] || TYPE_STYLES.info
        return (
          <div
            key={t.id}
            role="alert"
            style={{
              display: 'flex',
              alignItems: 'flex-start',
              gap: '0.75rem',
              padding: '0.85rem 1rem',
              backgroundColor: 'var(--bg-surface)',
              border: `1px solid ${ts.borderColor}`,
              borderLeft: `4px solid ${ts.borderColor}`,
              borderRadius: '10px',
              boxShadow: 'var(--card-shadow)',
              animation: 'fadeIn 0.2s ease',
            }}
          >
            <span style={{ color: ts.iconColor, fontWeight: 700, fontSize: '1rem', lineHeight: 1.4 }}>
              {ts.icon}
            </span>
            <span style={{ flex: 1, fontSize: '0.85rem', color: 'var(--text-primary)', lineHeight: 1.5 }}>
              {t.message}
            </span>
            <button
              onClick={() => onDismiss(t.id)}
              aria-label="Dismiss notification"
              style={{
                background: 'none',
                border: 'none',
                cursor: 'pointer',
                color: 'var(--text-muted)',
                fontSize: '1rem',
                lineHeight: 1,
                padding: 0,
              }}
            >
              ×
            </button>
          </div>
        )
      })}
    </div>
  )
}
