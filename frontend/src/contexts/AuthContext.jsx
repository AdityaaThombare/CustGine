import React, { createContext, useContext, useState, useCallback } from 'react'
import api from '../api/client'

const AuthContext = createContext()
export const useAuth = () => useContext(AuthContext)

export function AuthProvider({ children }) {
  const [token, setToken] = useState(() => localStorage.getItem('access_token'))
  const [user, setUser] = useState(() => {
    const u = localStorage.getItem('user')
    return u ? JSON.parse(u) : null
  })
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const login = useCallback(async (username, password) => {
    setLoading(true)
    setError('')
    try {
      const { data } = await api.post('/api/token/', { username, password })
      localStorage.setItem('access_token', data.access)
      localStorage.setItem('refresh_token', data.refresh)
      setToken(data.access)
      // Decode JWT payload safely (handles base64url characters and utf8)
      let userInfo = { username }
      try {
        const base64Url = data.access.split('.')[1]
        const base64 = base64Url.replace(/-/g, '+').replace(/_/g, '/')
        const payload = JSON.parse(atob(base64))
        userInfo = { username: payload.username || username, user_id: payload.user_id }
      } catch {
        // Fallback gracefully to the entered username
        userInfo = { username }
      }

      setUser(userInfo)
      localStorage.setItem('user', JSON.stringify(userInfo))
      return true
    } catch (e) {
      if (!e.response) {
        setError('Cannot reach customs authentication service. Check server connection.')
      } else if (e.response.status === 401) {
        setError('Invalid username or password.')
      } else {
        setError(e.response.data?.detail || 'Authentication failed. Please try again.')
      }
      return false
    } finally {
      setLoading(false)
    }

  }, [])

  const logout = useCallback(() => {
    localStorage.removeItem('access_token')
    localStorage.removeItem('refresh_token')
    localStorage.removeItem('user')
    setToken(null)
    setUser(null)
  }, [])

  return (
    <AuthContext.Provider value={{ token, user, login, logout, error, loading }}>
      {children}
    </AuthContext.Provider>
  )
}
