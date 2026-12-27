import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import toast from 'react-hot-toast'
import {
  FiMail,
  FiLock,
  FiArrowLeft,
  FiSend,
  FiLoader,
  FiCheckCircle,
  FiEye,
  FiEyeOff,
  FiCheck,
} from 'react-icons/fi'
import { authAPI, extractErrorMessage } from '../utils/api'

const OTP_LENGTH = 6
const RESEND_COOLDOWN_SECONDS = 60
const STEPS = [
  { id: 'email', label: 'Email' },
  { id: 'otp', label: 'Verify' },
  { id: 'password', label: 'Password' },
]

export default function ForgotPasswordPage() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const prefilledEmail = (searchParams.get('email') || '').trim()

  const [step, setStep] = useState('email') // 'email' | 'otp' | 'password' | 'done'
  const [email, setEmail] = useState(prefilledEmail)
  const [digits, setDigits] = useState(Array(OTP_LENGTH).fill(''))
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [loading, setLoading] = useState(false)
  const [resending, setResending] = useState(false)
  const [cooldown, setCooldown] = useState(0)
  const [errorBanner, setErrorBanner] = useState('')
  const otpRefs = useRef([])
  const passwordRef = useRef(null)

  useEffect(() => {
    if (cooldown <= 0) return
    const timer = setTimeout(() => setCooldown((c) => c - 1), 1000)
    return () => clearTimeout(timer)
  }, [cooldown])

  useEffect(() => {
    if (step === 'otp') {
      otpRefs.current[0]?.focus()
    } else if (step === 'password') {
      passwordRef.current?.focus()
    }
  }, [step])

  const code = digits.join('')
  const currentStepIndex = step === 'done' ? 3 : STEPS.findIndex((s) => s.id === step)
  const passwordMismatch = useMemo(
    () => confirmPassword.length > 0 && newPassword !== confirmPassword,
    [newPassword, confirmPassword]
  )
  const passwordStrength = useMemo(() => {
    if (!newPassword) return { score: 0, label: '', color: '' }
    let score = 0
    if (newPassword.length >= 8) score++
    if (/[A-Z]/.test(newPassword) && /[a-z]/.test(newPassword)) score++
    if (/\d/.test(newPassword)) score++
    if (/[^A-Za-z0-9]/.test(newPassword)) score++
    if (score <= 1) return { score, label: 'Weak', color: 'bg-red-500' }
    if (score === 2) return { score, label: 'Fair', color: 'bg-amber-500' }
    if (score === 3) return { score, label: 'Good', color: 'bg-emerald-500' }
    return { score, label: 'Strong', color: 'bg-teal-500' }
  }, [newPassword])

  // Step 1: Send 6-digit OTP
  const handleSendCode = async (e) => {
    if (e) e.preventDefault()
    const cleanEmail = email.trim()
    if (!cleanEmail) return

    setErrorBanner('')
    if (step === 'otp') setResending(true)
    else setLoading(true)

    try {
      const res = await authAPI.forgotPassword({ email: cleanEmail })
      const method = res.data?.verification_method || ''
      if (method === 'unavailable') {
        setErrorBanner('Email delivery is temporarily unavailable. Please try again later.')
        toast.error('Email delivery is temporarily unavailable')
        return
      }
      setDigits(Array(OTP_LENGTH).fill(''))
      setStep('otp')
      setCooldown(RESEND_COOLDOWN_SECONDS)
      toast.success('6-digit verification code sent')
    } catch (err) {
      const msg = extractErrorMessage(err) || 'Could not send verification code. Please try again.'
      setErrorBanner(msg)
      toast.error(msg)
    } finally {
      setLoading(false)
      setResending(false)
    }
  }

  // Step 2: Verify 6-digit OTP before showing password step
  const handleVerifyCode = async (e) => {
    e.preventDefault()
    setErrorBanner('')

    if (code.length !== OTP_LENGTH) {
      toast.error('Please enter the 6-digit verification code')
      return
    }

    setLoading(true)
    try {
      await authAPI.verifyResetCode({
        email: email.trim(),
        code,
      })
      setStep('password')
      toast.success('Code verified')
    } catch (err) {
      const msg = extractErrorMessage(err)
      const displayMsg =
        msg ||
        (err.response?.status >= 500
          ? 'Server error while verifying code. Please try again.'
          : 'Invalid or expired code. Please try again.')
      setErrorBanner(displayMsg)
      toast.error(displayMsg)
    } finally {
      setLoading(false)
    }
  }

  // Step 3: Set new password
  const handleResetPassword = async (e) => {
    e.preventDefault()
    setErrorBanner('')

    if (newPassword.length < 8) {
      toast.error('New password must be at least 8 characters')
      return
    }
    if (newPassword !== confirmPassword) {
      toast.error('Passwords do not match')
      return
    }

    setLoading(true)
    try {
      await authAPI.resetPassword({
        email: email.trim(),
        code,
        new_password: newPassword,
      })
      setStep('done')
      toast.success('Password updated successfully')
      setTimeout(() => navigate('/login', { replace: true }), 1500)
    } catch (err) {
      const msg = extractErrorMessage(err)
      const displayMsg =
        msg ||
        (err.response?.status >= 500
          ? 'Server error while resetting password. Please try again.'
          : 'Could not update password. Please request a new code.')
      setErrorBanner(displayMsg)
      toast.error(displayMsg)
      if (err.response?.status === 400 || err.response?.status === 429) {
        setStep('otp')
        setDigits(Array(OTP_LENGTH).fill(''))
      }
    } finally {
      setLoading(false)
    }
  }

  const handleDigitChange = (idx, rawValue) => {
    const cleaned = rawValue.replace(/\D/g, '')
    if (!cleaned) {
      const next = [...digits]
      next[idx] = ''
      setDigits(next)
      return
    }
    const next = [...digits]
    if (cleaned.length === 1) {
      next[idx] = cleaned
      setDigits(next)
      if (idx < OTP_LENGTH - 1) otpRefs.current[idx + 1]?.focus()
      return
    }
    for (let i = 0; i < cleaned.length && idx + i < OTP_LENGTH; i++) {
      next[idx + i] = cleaned[i]
    }
    setDigits(next)
    otpRefs.current[Math.min(idx + cleaned.length, OTP_LENGTH - 1)]?.focus()
  }

  const handleDigitKeyDown = (idx, e) => {
    if (e.key === 'Backspace' && !digits[idx] && idx > 0) {
      otpRefs.current[idx - 1]?.focus()
    } else if (e.key === 'ArrowLeft' && idx > 0) {
      otpRefs.current[idx - 1]?.focus()
    } else if (e.key === 'ArrowRight' && idx < OTP_LENGTH - 1) {
      otpRefs.current[idx + 1]?.focus()
    }
  }

  const handleOtpPaste = (e) => {
    const pasted = (e.clipboardData.getData('text') || '').replace(/\D/g, '').slice(0, OTP_LENGTH)
    if (!pasted) return
    e.preventDefault()
    const next = Array(OTP_LENGTH).fill('')
    for (let i = 0; i < pasted.length; i++) next[i] = pasted[i]
    setDigits(next)
    otpRefs.current[Math.min(pasted.length, OTP_LENGTH - 1)]?.focus()
  }

  const heading =
    step === 'otp'
      ? 'Check your email'
      : step === 'password'
        ? 'Create new password'
        : step === 'done'
          ? 'Password updated'
          : 'Forgot password?'

  const subheading =
    step === 'otp'
      ? `Enter the 6-digit code sent to ${email.trim()}. Expires in 10 minutes.`
      : step === 'password'
        ? `Choose a strong password for ${email.trim()}.`
        : step === 'done'
          ? 'You can now sign in with your new password.'
          : 'Enter your email and we will send a 6-digit verification code.'

  return (
    <div className="min-h-screen bg-app flex items-center justify-center px-4 py-8">
      <div className="fixed inset-0 pointer-events-none">
        <div className="absolute top-1/4 left-1/4 w-96 h-96 bg-primary-600/8 rounded-full blur-3xl" />
      </div>

      <div className="w-full max-w-md relative z-10">
        <div className="text-center mb-6">
          <Link to="/" className="inline-flex items-center gap-2 mb-5">
            <div className="w-10 h-10 rounded-xl bg-primary-600 flex items-center justify-center">
              <span className="text-white font-display font-bold">N</span>
            </div>
            <span className="font-display font-bold text-white text-2xl">NirovaAI</span>
          </Link>
          <h2 className="font-display text-3xl font-bold text-theme">{heading}</h2>
          <p className="text-theme-muted mt-2 text-sm">{subheading}</p>
        </div>

        {/* 3-Step Progress Indicator */}
        {step !== 'done' ? (
          <div className="flex items-center justify-center gap-2 mb-6">
            {STEPS.map((s, idx) => {
              const completed = idx < currentStepIndex
              const active = idx === currentStepIndex
              return (
                <div key={s.id} className="flex items-center gap-2">
                  <div className="flex items-center gap-1.5">
                    <div
                      className={`w-6 h-6 rounded-full text-xs font-semibold flex items-center justify-center transition-colors ${
                        completed
                          ? 'bg-emerald-500 text-white'
                          : active
                            ? 'bg-primary-600 text-white'
                            : 'bg-theme-soft border border-theme text-theme-muted'
                      }`}
                    >
                      {completed ? <FiCheck size={12} /> : idx + 1}
                    </div>
                    <span
                      className={`text-xs font-medium ${
                        active ? 'text-theme' : 'text-theme-muted'
                      }`}
                    >
                      {s.label}
                    </span>
                  </div>
                  {idx < STEPS.length - 1 ? (
                    <div
                      className={`w-6 h-px ${
                        completed ? 'bg-emerald-500' : 'bg-theme-soft border-t border-theme'
                      }`}
                    />
                  ) : null}
                </div>
              )
            })}
          </div>
        ) : null}

        <div className="card space-y-5">
          {step === 'done' ? (
            <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 p-4 text-sm text-theme flex items-center gap-3">
              <FiCheckCircle className="text-emerald-500 shrink-0" size={20} />
              <span>Your password has been updated. Redirecting to sign in...</span>
            </div>
          ) : step === 'email' ? (
            <form onSubmit={handleSendCode} className="space-y-5">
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
                  <><FiLoader className="animate-spin" size={16} /> Sending code...</>
                ) : (
                  <>Send verification code <FiSend size={16} /></>
                )}
              </button>
            </form>
          ) : step === 'otp' ? (
            <form onSubmit={handleVerifyCode} className="space-y-5">
              <div>
                <label className="block text-sm font-medium text-theme mb-3 text-center">
                  Verification code
                </label>
                <div className="flex justify-center gap-2" onPaste={handleOtpPaste}>
                  {digits.map((digit, idx) => (
                    <input
                      key={idx}
                      ref={(el) => { otpRefs.current[idx] = el }}
                      type="text"
                      inputMode="numeric"
                      autoComplete={idx === 0 ? 'one-time-code' : 'off'}
                      maxLength={OTP_LENGTH}
                      value={digit}
                      onChange={(e) => handleDigitChange(idx, e.target.value)}
                      onKeyDown={(e) => handleDigitKeyDown(idx, e)}
                      aria-label={`Digit ${idx + 1}`}
                      className="input-field w-11 h-12 text-center text-lg font-mono font-semibold px-0"
                    />
                  ))}
                </div>
                <p className="text-xs text-theme-muted text-center mt-3">
                  Didn&apos;t receive it? Check Spam/Junk or{' '}
                  <button
                    type="button"
                    disabled={cooldown > 0 || resending}
                    onClick={() => handleSendCode()}
                    className="text-primary-400 hover:text-primary-300 font-medium disabled:opacity-50"
                  >
                    {resending
                      ? 'sending...'
                      : cooldown > 0
                        ? `resend in ${cooldown}s`
                        : 'resend code'}
                  </button>
                </p>
              </div>

              {errorBanner ? (
                <div className="rounded-xl border border-red-500/40 bg-red-500/10 p-3 text-xs text-red-500">
                  {errorBanner}
                </div>
              ) : null}

              <button
                type="submit"
                disabled={loading || code.length !== OTP_LENGTH}
                className="btn-primary w-full flex items-center justify-center gap-2"
              >
                {loading ? (
                  <><FiLoader className="animate-spin" size={16} /> Verifying...</>
                ) : (
                  <>Verify code</>
                )}
              </button>

              <button
                type="button"
                onClick={() => {
                  setStep('email')
                  setErrorBanner('')
                  setDigits(Array(OTP_LENGTH).fill(''))
                }}
                className="w-full text-center text-xs text-theme-muted hover:text-theme underline"
              >
                Use a different email
              </button>
            </form>
          ) : (
            <form onSubmit={handleResetPassword} className="space-y-4">
              <div>
                <label className="block text-sm font-medium text-theme mb-2">New password</label>
                <div className="relative">
                  <FiLock className="absolute left-4 top-1/2 -translate-y-1/2 text-theme-muted" size={16} />
                  <input
                    ref={passwordRef}
                    type={showPassword ? 'text' : 'password'}
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    placeholder="Minimum 8 characters"
                    className="input-field pl-11 pr-11"
                    autoComplete="new-password"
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
                {passwordStrength.score > 0 ? (
                  <div className="mt-2 space-y-1">
                    <div className="flex gap-1">
                      {[1, 2, 3, 4].map((level) => (
                        <div
                          key={level}
                          className={`h-1 flex-1 rounded-full ${
                            level <= passwordStrength.score ? passwordStrength.color : 'bg-theme-soft'
                          }`}
                        />
                      ))}
                    </div>
                    <p className="text-xs text-theme-muted">Strength: {passwordStrength.label}</p>
                  </div>
                ) : null}
              </div>

              <div>
                <label className="block text-sm font-medium text-theme mb-2">Confirm password</label>
                <div className="relative">
                  <FiLock className="absolute left-4 top-1/2 -translate-y-1/2 text-theme-muted" size={16} />
                  <input
                    type={showPassword ? 'text' : 'password'}
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    placeholder="Re-enter password"
                    className="input-field pl-11"
                    autoComplete="new-password"
                    required
                  />
                </div>
                {passwordMismatch ? (
                  <p className="text-xs text-red-500 mt-1">Passwords do not match.</p>
                ) : null}
              </div>

              {errorBanner ? (
                <div className="rounded-xl border border-red-500/40 bg-red-500/10 p-3 text-xs text-red-500">
                  {errorBanner}
                </div>
              ) : null}

              <button
                type="submit"
                disabled={loading || newPassword.length < 8 || passwordMismatch}
                className="btn-primary w-full flex items-center justify-center gap-2"
              >
                {loading ? (
                  <><FiLoader className="animate-spin" size={16} /> Updating password...</>
                ) : (
                  <>Update password</>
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
