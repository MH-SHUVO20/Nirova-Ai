import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import toast from 'react-hot-toast'
import { FiShield, FiMail, FiLock, FiEye, FiEyeOff, FiLoader, FiArrowLeft } from 'react-icons/fi'
import { adminAPI, extractErrorMessage } from '../utils/api'

export default function AdminLoginPage() {
  const navigate = useNavigate()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [loading, setLoading] = useState(false)
  const [checking, setChecking] = useState(true)
  const [errorBanner, setErrorBanner] = useState('')

  useEffect(() => {
    adminAPI
      .me()
      .then(() => navigate('/admin', { replace: true }))
      .catch(() => {})
      .finally(() => setChecking(false))
  }, [navigate])

  const handleSubmit = async (e) => {
    e.preventDefault()
    setErrorBanner('')
    setLoading(true)
    try {
      await adminAPI.login({ email: email.trim(), password })
      toast.success('Signed in to Admin Console')
      navigate('/admin', { replace: true })
    } catch (err) {
      const msg = extractErrorMessage(err) || 'Invalid admin credentials.'
      setErrorBanner(msg)
      toast.error(msg)
    } finally {
      setLoading(false)
    }
  }

  if (checking) {
    return (
      <div className="min-h-screen bg-app flex items-center justify-center">
        <FiLoader className="animate-spin text-primary-500" size={24} />
      </div>
    )
  }

  return (
    <div className="min-h-screen bg-app flex items-center justify-center px-4 py-8">
      <div className="fixed inset-0 pointer-events-none">
        <div className="absolute top-1/4 right-1/4 w-96 h-96 bg-primary-600/8 rounded-full blur-3xl" />
      </div>

      <div className="w-full max-w-md relative z-10">
        <div className="text-center mb-8">
          <div className="inline-flex items-center justify-center w-12 h-12 rounded-2xl bg-primary-600/15 border border-primary-500/30 mb-4">
            <FiShield className="text-primary-500" size={22} />
          </div>
          <h1 className="font-display text-3xl font-bold text-theme">NirovaAI Admin</h1>
          <p className="text-theme-muted text-sm mt-2">
            Restricted console for LLM diagnostics, error monitoring, and chat logs.
          </p>
        </div>

        <div className="card space-y-5">
          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label className="block text-sm font-medium text-theme mb-2">Admin email</label>
              <div className="relative">
                <FiMail className="absolute left-4 top-1/2 -translate-y-1/2 text-theme-muted" size={16} />
                <input
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="admin@nirovaai.app"
                  className="input-field pl-11"
                  autoComplete="username"
                  required
                />
              </div>
            </div>

            <div>
              <label className="block text-sm font-medium text-theme mb-2">Admin password</label>
              <div className="relative">
                <FiLock className="absolute left-4 top-1/2 -translate-y-1/2 text-theme-muted" size={16} />
                <input
                  type={showPassword ? 'text' : 'password'}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter admin password"
                  className="input-field pl-11 pr-11"
                  autoComplete="current-password"
                  required
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((prev) => !prev)}
                  className="absolute right-3 top-1/2 -translate-y-1/2 text-theme-muted hover:text-theme"
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                >
                  {showPassword ? <FiEyeOff size={16} /> : <FiEye size={16} />}
                </button>
              </div>
            </div>

            {errorBanner ? (
              <div className="rounded-xl border border-red-500/40 bg-red-500/10 p-3 text-xs text-red-500">
                {errorBanner}
              </div>
            ) : null}

            <button
              type="submit"
              disabled={loading}
              className="btn-primary w-full flex items-center justify-center gap-2"
            >
              {loading ? (
                <><FiLoader className="animate-spin" size={16} /> Signing in...</>
              ) : (
                <>Sign in to Admin Console</>
              )}
            </button>
          </form>

          <p className="text-center text-theme-muted text-sm">
            <Link to="/" className="inline-flex items-center gap-2 text-primary-400 hover:text-primary-300 font-medium">
              <FiArrowLeft size={14} /> Back to NirovaAI
            </Link>
          </p>
        </div>
      </div>
    </div>
  )
}
