import { useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useAuth } from '../context/AuthContext.jsx'

export default function LoginPage() {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const { login, isAuthenticated } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()

  const destination = location.state?.from
    ? `${location.state.from.pathname || '/'}${location.state.from.search || ''}`
    : '/'

  // If already logged in, redirect immediately
  if (isAuthenticated) {
    navigate(destination, { replace: true })
    return null
  }

  const handleSubmit = (e) => {
    e.preventDefault()
    setError('')
    setLoading(true)

    // Brief realistic delay for polish
    setTimeout(() => {
      const res = login(username, password)
      setLoading(false)
      if (res.success) {
        navigate(destination, { replace: true })
      } else {
        setError(res.error)
      }
    }, 250)
  }

  return (
    <div className="relative flex min-h-screen flex-col items-center justify-center bg-ink px-4 py-12">
      {/* Background radial glow */}
      <div className="pointer-events-none absolute inset-0 overflow-hidden">
        <div className="absolute -top-40 left-1/2 h-[500px] w-[600px] -translate-x-1/2 rounded-full bg-brand/10 blur-[120px]" />
      </div>

      <div className="relative w-full max-w-md">
        {/* Brand Header */}
        <div className="mb-8 flex flex-col items-center text-center">
          <div className="flex items-center gap-2.5 text-brand select-none">
            <svg viewBox="0 0 40 40" className="h-10 w-10" aria-hidden="true">
              <g fill="currentColor">
                <rect x="6" y="10" width="6" height="20" rx="1.5" />
                <rect x="15" y="16" width="6" height="14" rx="1.5" />
                <rect x="24" y="6" width="6" height="28" rx="1.5" />
              </g>
            </svg>
            <span className="text-3xl font-black tracking-tight">PlayNest</span>
          </div>
          <h1 className="mt-5 text-2xl font-black text-white sm:text-3xl">Admin Sign In</h1>
          <p className="mt-2 text-sm text-mist">
            Enter your administrator credentials to access PlayNest.
          </p>
        </div>

        {/* Card */}
        <div className="rounded-2xl border border-white/10 bg-surface/90 p-6 shadow-2xl shadow-black/80 backdrop-blur sm:p-8">
          {error && (
            <div
              className="mb-6 flex items-start gap-3 rounded-xl border border-red-500/30 bg-red-500/10 p-3.5 text-xs font-semibold text-red-300"
              role="alert"
            >
              <svg
                className="mt-0.5 h-4 w-4 shrink-0 text-red-400"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
              >
                <circle cx="12" cy="12" r="10" />
                <line x1="12" y1="8" x2="12" y2="12" />
                <line x1="12" y1="16" x2="12.01" y2="16" />
              </svg>
              <div className="flex-1 leading-relaxed">{error}</div>
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label
                htmlFor="username"
                className="mb-1.5 block text-xs font-bold uppercase tracking-wider text-mist"
              >
                Username
              </label>
              <input
                id="username"
                type="text"
                autoComplete="username"
                value={username}
                onChange={(e) => {
                  setUsername(e.target.value)
                  if (error) setError('')
                }}
                placeholder="Enter username"
                className="w-full rounded-xl border border-white/15 bg-ink px-4 py-3 text-sm font-semibold text-white outline-none transition placeholder:text-mist/40 focus:border-brand focus:ring-1 focus:ring-brand"
              />
            </div>

            <div>
              <label
                htmlFor="password"
                className="mb-1.5 block text-xs font-bold uppercase tracking-wider text-mist"
              >
                Password
              </label>
              <div className="relative">
                <input
                  id="password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => {
                    setPassword(e.target.value)
                    if (error) setError('')
                  }}
                  placeholder="Enter password"
                  className="w-full rounded-xl border border-white/15 bg-ink px-4 py-3 pr-11 text-sm font-semibold text-white outline-none transition placeholder:text-mist/40 focus:border-brand focus:ring-1 focus:ring-brand"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((prev) => !prev)}
                  className="absolute right-3 top-1/2 -translate-y-1/2 rounded-lg p-1.5 text-mist transition hover:text-white"
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                >
                  {showPassword ? (
                    <svg className="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                      <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24" strokeLinecap="round" strokeLinejoin="round" />
                      <line x1="1" y1="1" x2="23" y2="23" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  ) : (
                    <svg className="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                      <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" strokeLinecap="round" strokeLinejoin="round" />
                      <circle cx="12" cy="12" r="3" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  )}
                </button>
              </div>
            </div>

            <button
              type="submit"
              disabled={loading}
              className="mt-6 flex w-full items-center justify-center gap-2 rounded-xl bg-brand py-3.5 text-sm font-black text-white shadow-lg shadow-brand/20 transition-all hover:bg-brand-hover hover:shadow-brand/30 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {loading ? (
                <>
                  <div className="h-4 w-4 animate-spin rounded-full border-2 border-white/20 border-t-white" />
                  <span>Signing In...</span>
                </>
              ) : (
                'Sign In'
              )}
            </button>
          </form>

          {/* Credentials hint for easy verification */}
          <div className="mt-6 rounded-xl border border-white/8 bg-white/3 p-3 text-center">
            <p className="text-[11px] font-medium text-mist">
              Demo Credentials: <span className="font-bold text-cream">admin</span> / <span className="font-bold text-cream">admin123</span>
            </p>
          </div>
        </div>

        {/* Footer info */}
        <p className="mt-8 text-center text-xs text-mist/60">
          PlayNest Movie Discovery & Watch Party Platform
        </p>
      </div>
    </div>
  )
}
