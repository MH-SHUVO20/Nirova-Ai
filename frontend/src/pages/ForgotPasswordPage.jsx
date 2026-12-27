import { useState } from 'react'
import { Link } from 'react-router-dom'
import toast from 'react-hot-toast'
import { FiMail, FiArrowLeft, FiSend, FiLoader, FiCheckCircle } from 'react-icons/fi'
import { authAPI } from '../utils/api'

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState('')
  const [loading, setLoading] = useState(false)
  const [sent, setSent] = useState(false)
  const [showFallback, setShowFallback] = useState(false)
  const [message, setMessage] = useState('')
  const [previewLink, setPreviewLink] = useState('')

  const handleSubmit = async (e) => {
    e.preventDefault()
    setLoading(true)
    setMessage('')
    setPreviewLink('')

    try {
      const payload = { email }
      const res = await authAPI.forgotPassword(payload)
      const method = res.data?.verification_method || ''
      const apiMessage = res.data?.message || 'If an account exists for that email, we sent a password reset link.'

      if (res.data?.reset_link_preview) {
        setPreviewLink(res.data.reset_link_preview)
      }

      if (method === 'unavailable') {
        setShowFallback(true)
        setSent(false)
        setMessage('Email delivery is temporarily unavailable. Please try again later.')
        toast.error('Email delivery is temporarily unavailable')
      } else {
        setSent(true)
        setShowFallback(false)
        setMessage(apiMessage)
        toast.success('Reset link sent')
      }
    } catch (err) {
      toast.error(err.response?.data?.detail || 'Could not process reset request')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="min-h-screen bg-app flex items-center justify-center px-4 py-8">
      <div className="fixed inset-0 pointer-events-none">
        <div className="absolute top-1/4 left-1/4 w-96 h-96 bg-primary-600/8 rounded-full blur-3xl" />
      </div>

      <div className="w-full max-w-md relative z-10">
        <div className="text-center mb-8">
          <Link to="/" className="inline-flex items-center gap-2 mb-6">
            <div className="w-10 h-10 rounded-xl bg-primary-600 flex items-center justify-center">
              <span className="text-white font-display font-bold">N</span>
            </div>
            <span className="font-display font-bold text-white text-2xl">NirovaAI</span>
          </Link>
          <h2 className="font-display text-3xl font-bold text-theme">Forgot password?</h2>
          <p className="text-theme-muted mt-2">
            {sent
              ? 'Check your inbox for a link to reset your password.'
              : 'Enter your account email and we will send you a reset link.'}
          </p>
        </div>

        <div className="card space-y-5">
          {sent ? (
            <div className="space-y-4">
              <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 p-4 text-sm text-theme flex items-start gap-3">
                <FiCheckCircle className="text-emerald-500 shrink-0 mt-0.5" size={18} />
                <div>
                  <p className="font-medium text-theme">Reset link sent</p>
                  <p className="text-theme-muted mt-1">
                    If an account exists for <span className="font-medium text-theme">{email}</span>, a reset link will arrive shortly. The link expires in 20 minutes — check your Spam/Junk folder if you don&apos;t see it.
                  </p>
                </div>
              </div>

              {previewLink ? (
                <div className="rounded-xl border border-theme bg-theme-soft p-3 text-sm break-all">
                  <Link
                    to={new URL(previewLink).pathname + new URL(previewLink).search}
                    className="text-primary-400 hover:text-primary-300 underline"
                  >
                    Open reset page (local preview)
                  </Link>
                </div>
              ) : null}

              <button
                type="button"
                onClick={() => {
                  setSent(false)
                  setMessage('')
                }}
                className="btn-secondary w-full text-sm"
              >
                Use a different email
              </button>
            </div>
          ) : (
            <form onSubmit={handleSubmit} className="space-y-5">
              <div>
                <label className="block text-sm font-medium text-theme mb-2">Email address</label>
                <div className="relative">
                  <FiMail className="absolute left-4 top-1/2 -translate-y-1/2 text-theme-muted" size={16} />
                  <input
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="you@example.com"
                    className="input-field pl-11"
                    autoComplete="email"
                    required
                  />
                </div>
              </div>

              {showFallback ? (
                <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-theme-muted">
                  {message}
                </div>
              ) : null}

              <button
                type="submit"
                disabled={loading}
                className="btn-primary w-full flex items-center justify-center gap-2"
              >
                {loading ? (
                  <><FiLoader className="animate-spin" size={16} /> Sending...</>
                ) : (
                  <>Send reset link <FiSend size={16} /></>
                )}
              </button>
            </form>
          )}

          <p className="text-center text-theme-muted text-sm">
            <Link to="/login" className="inline-flex items-center gap-2 text-primary-400 hover:text-primary-300 font-medium">
              <FiArrowLeft size={14} /> Back to sign in
            </Link>
          </p>
        </div>
      </div>
    </div>
  )
}
