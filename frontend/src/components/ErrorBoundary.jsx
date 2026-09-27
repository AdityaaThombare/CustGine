import React from 'react'

/**
 * Global error boundary. Catches unhandled render errors anywhere in the
 * component tree and shows a readable fallback instead of a blank screen.
 */
export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props)
    this.state = { hasError: false, error: null }
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, error }
  }

  componentDidCatch(error, info) {
    console.error('[ErrorBoundary]', error, info)
  }

  handleReset = () => {
    this.setState({ hasError: false, error: null })
    window.location.href = '/'
  }

  render() {
    if (!this.state.hasError) return this.props.children

    return (
      <div style={{
        minHeight: '100vh',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        gap: '1rem',
        backgroundColor: 'var(--bg-primary)',
        color: 'var(--text-primary)',
        padding: '2rem',
        textAlign: 'center',
      }}>
        <div style={{ fontSize: '2.5rem' }}>⚠️</div>
        <h2 style={{ fontFamily: "'Space Grotesk', sans-serif", fontWeight: 700, fontSize: '1.4rem', margin: 0 }}>
          Something went wrong
        </h2>
        <p style={{ color: 'var(--text-muted)', fontSize: '0.9rem', maxWidth: 480, margin: 0 }}>
          An unexpected error occurred in the application. The details have been logged.
        </p>
        {this.state.error && (
          <code style={{
            display: 'block',
            padding: '0.75rem 1rem',
            backgroundColor: 'var(--bg-surface)',
            border: '1px solid var(--danger)',
            borderRadius: '8px',
            fontSize: '0.78rem',
            color: 'var(--danger)',
            maxWidth: 560,
            wordBreak: 'break-word',
          }}>
            {this.state.error.message}
          </code>
        )}
        <button
          onClick={this.handleReset}
          style={{
            marginTop: '0.5rem',
            padding: '0.6rem 1.4rem',
            backgroundColor: 'var(--accent)',
            color: '#fff',
            border: 'none',
            borderRadius: '8px',
            fontWeight: 600,
            fontSize: '0.9rem',
            cursor: 'pointer',
          }}
        >
          Reload Application
        </button>
      </div>
    )
  }
}
