import React from 'react'

export default function LoadingSpinner({ size = 24, text = 'Loading...' }) {
  return (
    <div
      role="status"
      aria-label={text || 'Loading'}
      className="flex flex-col items-center justify-center gap-3 p-5 text-muted"
    >
      <div style={{
        width: size,
        height: size,
        border: '2px solid var(--border)',
        borderTop: '2px solid var(--accent)',
        borderRadius: '50%',
        animation: 'spin 0.7s linear infinite',
      }} />
      {text && <span className="text-sm">{text}</span>}
    </div>
  )
}
