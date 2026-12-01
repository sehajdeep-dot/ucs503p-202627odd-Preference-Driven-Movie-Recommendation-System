import { createContext, useCallback, useContext, useState } from 'react'

const AuthContext = createContext(null)
const AUTH_STORAGE_KEY = 'playnest.auth'

export function AuthProvider({ children }) {
  const [user, setUser] = useState(() => {
    try {
      const stored = window.localStorage.getItem(AUTH_STORAGE_KEY)
      if (stored) {
        const parsed = JSON.parse(stored)
        if (parsed?.username === 'admin') {
          return parsed
        }
      }
      return null
    } catch {
      return null
    }
  })

  const login = useCallback((username, password) => {
    const trimmedUser = (username || '').trim()
    const trimmedPass = (password || '').trim()

    if (!trimmedUser && !trimmedPass) {
      return { success: false, error: 'Please enter your username and password.' }
    }
    if (!trimmedUser) {
      return { success: false, error: 'Please enter your username.' }
    }
    if (!trimmedPass) {
      return { success: false, error: 'Please enter your password.' }
    }

    if (trimmedUser === 'admin' && trimmedPass === 'admin123') {
      const session = { username: 'admin', loggedInAt: Date.now() }
      try {
        window.localStorage.setItem(AUTH_STORAGE_KEY, JSON.stringify(session))
      } catch {}
      setUser(session)
      return { success: true }
    }

    return { success: false, error: 'Invalid username or password.' }
  }, [])

  const logout = useCallback(() => {
    try {
      window.localStorage.removeItem(AUTH_STORAGE_KEY)
    } catch {}
    setUser(null)
    // CRITICAL: Existing application data (history, mylist, preferences, ratings) is preserved untouched!
  }, [])

  const value = {
    user,
    isAuthenticated: Boolean(user),
    login,
    logout,
  }

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth() {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used within AuthProvider')
  return ctx
}
