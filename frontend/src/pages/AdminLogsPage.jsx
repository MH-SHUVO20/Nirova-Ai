import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import toast from 'react-hot-toast'
import {
  FiRefreshCw,
  FiActivity,
  FiAlertTriangle,
  FiCheckCircle,
  FiZap,
  FiSearch,
  FiShield,
  FiMessageSquare,
  FiServer,
  FiLogOut,
  FiLoader,
  FiMoon,
  FiSun,
  FiUsers,
  FiTrash2,
  FiEye,
  FiX,
  FiSlash,
  FiUserCheck,
  FiClock,
  FiBookOpen,
  FiUpload,
} from 'react-icons/fi'
import { useTheme } from '../context/ThemeContext'
import { adminAPI, extractErrorMessage } from '../utils/api'

const STATE_STYLES = {
  healthy: 'bg-emerald-500/15 text-emerald-500 border-emerald-500/30',
  cooldown: 'bg-amber-500/15 text-amber-500 border-amber-500/30',
  unconfigured: 'bg-slate-500/15 text-theme-muted border-theme',
  fallback: 'bg-blue-500/15 text-blue-400 border-blue-500/30',
  ok: 'bg-emerald-500/15 text-emerald-500 border-emerald-500/30',
  error: 'bg-red-500/15 text-red-500 border-red-500/30',
  active: 'bg-emerald-500/15 text-emerald-500 border-emerald-500/30',
  disabled: 'bg-red-500/15 text-red-500 border-red-500/30',
}

function formatTime(iso) {
  if (!iso) return '—'
  try {
    return new Date(iso).toLocaleString()
  } catch {
    return iso
  }
}

export default function AdminLogsPage() {
  const navigate = useNavigate()
  const { isDark, toggleTheme } = useTheme()
  const [adminUser, setAdminUser] = useState(null)
  const [authChecking, setAuthChecking] = useState(true)
  const [tab, setTab] = useState('users') // 'users' | 'llm' | 'chats' | 'audit'

  // Overview
  const [overview, setOverview] = useState(null)
  const [loading, setLoading] = useState(false)
  const [autoRefresh, setAutoRefresh] = useState(false)

  // Users
  const [usersList, setUsersList] = useState([])
  const [usersTotal, setUsersTotal] = useState(0)
  const [userSearch, setUserSearch] = useState('')
  const [userStatusFilter, setUserStatusFilter] = useState('all')
  const [selectedUser, setSelectedUser] = useState(null)
  const [loadingDetail, setLoadingDetail] = useState(false)
  const [confirmDeleteUser, setConfirmDeleteUser] = useState(null)
  const [actingUserId, setActingUserId] = useState(null)

  // LLM logs
  const [llmLogs, setLlmLogs] = useState([])
  const [llmSource, setLlmSource] = useState('mongodb')
  const [providerFilter, setProviderFilter] = useState('all')
  const [statusFilter, setStatusFilter] = useState('all')
  const [testing, setTesting] = useState(false)
  const [resetting, setResetting] = useState(false)
  const [probeResults, setProbeResults] = useState(null)

  // Chat logs
  const [chatLogs, setChatLogs] = useState([])
  const [chatSearch, setChatSearch] = useState('')
  const [agentFilter, setAgentFilter] = useState('all')

  // Audit logs
  const [auditLogs, setAuditLogs] = useState([])

  // RAG Knowledge Base
  const [kbTotal, setKbTotal] = useState(0)
  const [kbSources, setKbSources] = useState([])
  const [kbFile, setKbFile] = useState(null)
  const [kbSource, setKbSource] = useState('')
  const [kbCategory, setKbCategory] = useState('guideline')
  const [kbText, setKbText] = useState('')
  const [kbUploading, setKbUploading] = useState(false)

  useEffect(() => {
    adminAPI
      .me()
      .then((res) => setAdminUser(res.data))
      .catch(() => navigate('/admin/login', { replace: true }))
      .finally(() => setAuthChecking(false))
  }, [navigate])

  const loadData = useCallback(async (silent = false) => {
    if (!silent) setLoading(true)
    try {
      const [ovRes, usrRes, logRes, chatRes, audRes, kbRes] = await Promise.allSettled([
        adminAPI.overview(),
        adminAPI.users({ q: userSearch, status: userStatusFilter, limit: 100 }),
        adminAPI.llmLogs({ provider: providerFilter, status: statusFilter, limit: 120 }),
        adminAPI.chatLogs({ q: chatSearch, agentMode: agentFilter, limit: 60 }),
        adminAPI.auditLogs(60),
        adminAPI.knowledge(),
      ])

      const unauthorized = [ovRes, usrRes, logRes, chatRes].some(
        (r) => r.status === 'rejected' && (r.reason?.response?.status === 401 || r.reason?.response?.status === 403)
      )
      if (unauthorized) {
        navigate('/admin/login', { replace: true })
        return
      }

      if (ovRes.status === 'fulfilled') setOverview(ovRes.value.data)
      if (usrRes.status === 'fulfilled') {
        setUsersList(usrRes.value.data?.users || [])
        setUsersTotal(usrRes.value.data?.total || 0)
      }
      if (logRes.status === 'fulfilled') {
        setLlmLogs(logRes.value.data?.logs || [])
        setLlmSource(logRes.value.data?.source || 'mongodb')
      }
      if (chatRes.status === 'fulfilled') {
        setChatLogs(chatRes.value.data?.chats || [])
      }
      if (audRes.status === 'fulfilled') {
        setAuditLogs(audRes.value.data?.logs || [])
      }
      if (kbRes.status === 'fulfilled') {
        setKbTotal(kbRes.value.data?.total_chunks || 0)
        setKbSources(kbRes.value.data?.sources || [])
      }
    } finally {
      if (!silent) setLoading(false)
    }
  }, [userSearch, userStatusFilter, providerFilter, statusFilter, chatSearch, agentFilter, navigate])

  useEffect(() => {
    if (adminUser) loadData()
  }, [adminUser, loadData])

  useEffect(() => {
    if (!autoRefresh || !adminUser) return
    const id = setInterval(() => loadData(true), 15000)
    return () => clearInterval(id)
  }, [autoRefresh, adminUser, loadData])

  const handleLogout = async () => {
    try {
      await adminAPI.logout()
    } catch {
      // Ignore logout errors
    }
    navigate('/admin/login', { replace: true })
  }

  const handleViewUser = async (userId) => {
    setLoadingDetail(true)
    setSelectedUser(null)
    try {
      const res = await adminAPI.userDetail(userId)
      setSelectedUser(res.data)
    } catch (err) {
      toast.error(extractErrorMessage(err) || 'Could not load user details')
    } finally {
      setLoadingDetail(false)
    }
  }

  const handleToggleUserStatus = async (user) => {
    setActingUserId(user.id)
    try {
      const nextDisabled = !user.is_disabled
      await adminAPI.setUserStatus(user.id, nextDisabled)
      toast.success(nextDisabled ? `Disabled ${user.email}` : `Re-enabled ${user.email}`)
      loadData(true)
      if (selectedUser?.user?.id === user.id) {
        setSelectedUser((prev) =>
          prev ? { ...prev, user: { ...prev.user, is_disabled: nextDisabled } } : prev
        )
      }
    } catch (err) {
      toast.error(extractErrorMessage(err) || 'Could not update user status')
    } finally {
      setActingUserId(null)
    }
  }

  const handleConfirmDeleteUser = async () => {
    if (!confirmDeleteUser) return
    setActingUserId(confirmDeleteUser.id)
    try {
      await adminAPI.deleteUser(confirmDeleteUser.id)
      toast.success(`Deleted ${confirmDeleteUser.email}`)
      if (selectedUser?.user?.id === confirmDeleteUser.id) setSelectedUser(null)
      setConfirmDeleteUser(null)
      loadData(true)
    } catch (err) {
      toast.error(extractErrorMessage(err) || 'Could not delete user')
    } finally {
      setActingUserId(null)
    }
  }

  const handleDeleteChat = async (sessionId) => {
    if (!window.confirm('Delete this chat session permanently?')) return
    try {
      await adminAPI.deleteChat(sessionId)
      toast.success('Chat session deleted')
      loadData(true)
    } catch (err) {
      toast.error(extractErrorMessage(err) || 'Could not delete chat')
    }
  }

  const handleClearLlmLogs = async () => {
    if (!window.confirm('Clear all stored LLM telemetry logs?')) return
    try {
      const res = await adminAPI.clearLlmLogs()
      toast.success(res.data?.message || 'LLM logs cleared')
      loadData(true)
    } catch (err) {
      toast.error(extractErrorMessage(err) || 'Could not clear logs')
    }
  }

  const handleUploadKnowledge = async (e) => {
    e.preventDefault()
    if (!kbFile && !kbText.trim()) {
      toast.error('Upload a PDF/TXT/MD file or paste guideline text')
      return
    }
    setKbUploading(true)
    try {
      if (kbFile) {
        const res = await adminAPI.uploadKnowledge(kbFile, kbSource, kbCategory)
        toast.success(`Indexed ${res.data?.chunks_added || 0} chunks from ${res.data?.source}`)
        setKbFile(null)
      } else {
        const res = await adminAPI.addKnowledgeText({
          source: kbSource,
          category: kbCategory,
          content: kbText,
        })
        toast.success(`Added ${res.data?.chunks_added || 0} chunks to ${res.data?.source}`)
        setKbText('')
      }
      setKbSource('')
      loadData(true)
    } catch (err) {
      toast.error(extractErrorMessage(err) || 'Could not add knowledge guideline')
    } finally {
      setKbUploading(false)
    }
  }

  const handleDeleteKnowledge = async (sourceName) => {
    if (!window.confirm(`Delete all chunks from "${sourceName}"?`)) return
    try {
      const res = await adminAPI.deleteKnowledge(sourceName)
      toast.success(res.data?.message || 'Source deleted')
      loadData(true)
    } catch (err) {
      toast.error(extractErrorMessage(err) || 'Could not delete source')
    }
  }

  const handleTestProviders = async () => {
    setTesting(true)
    setProbeResults(null)
    try {
      const res = await adminAPI.testProviders()
      setProbeResults(res.data?.results || [])
      if (res.data?.llm) {
        setOverview((prev) => (prev ? { ...prev, llm: res.data.llm } : prev))
      }
      toast.success('Provider probe finished')
      loadData(true)
    } catch (err) {
      toast.error(extractErrorMessage(err) || 'Provider test failed')
    } finally {
      setTesting(false)
    }
  }

  const handleResetCooldowns = async () => {
    setResetting(true)
    try {
      const res = await adminAPI.resetProviders()
      if (res.data?.llm) {
        setOverview((prev) => (prev ? { ...prev, llm: res.data.llm } : prev))
      }
      toast.success('Cooldowns cleared')
      loadData(true)
    } catch (err) {
      toast.error(extractErrorMessage(err) || 'Could not clear cooldowns')
    } finally {
      setResetting(false)
    }
  }

  if (authChecking || !adminUser) {
    return (
      <div className="min-h-screen bg-app flex items-center justify-center">
        <FiLoader className="animate-spin text-primary-500" size={24} />
      </div>
    )
  }

  const sys = overview?.system || {}
  const sum = overview?.summary_24h || {}
  const providers = overview?.llm?.providers || []

  return (
    <div className="min-h-screen bg-app transition-colors duration-300">
      {/* Standalone Admin Console Header */}
      <header className="sticky top-0 z-20 border-b border-theme bg-theme-header backdrop-blur-md">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 h-16 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-primary-600/15 border border-primary-500/30 flex items-center justify-center">
              <FiShield className="text-primary-500" size={18} />
            </div>
            <div>
              <h1 className="font-display text-base sm:text-lg font-bold text-theme leading-tight">
                NirovaAI Admin Console
              </h1>
              <p className="text-xs text-theme-muted leading-none mt-0.5">{adminUser.email}</p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Link
              to="/"
              className="hidden sm:inline-flex px-3 py-2 rounded-xl border border-theme bg-theme-soft text-xs font-medium text-theme hover:shadow-sm transition-all"
            >
              View Site
            </Link>
            <button
              onClick={toggleTheme}
              className="p-2 rounded-xl border border-theme bg-theme-soft text-theme hover:shadow-sm transition-all"
              aria-label="Toggle color mode"
            >
              {isDark ? <FiSun size={16} /> : <FiMoon size={16} />}
            </button>
            <button
              onClick={handleLogout}
              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-theme bg-theme-soft text-xs font-medium text-theme hover:text-red-500 hover:border-red-500/30 transition-all"
            >
              <FiLogOut size={14} /> Sign out
            </button>
          </div>
        </div>
      </header>

      <main className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6 sm:py-8 space-y-6">
        {/* Top Action Bar */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="font-display text-2xl font-bold text-theme">Platform Overview</h2>
            <p className="text-sm text-theme-muted mt-0.5">
              Manage users, inspect chat &amp; LLM logs, and monitor system health.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label className="inline-flex items-center gap-2 px-3 py-2 rounded-xl border border-theme bg-theme-soft text-xs font-medium text-theme cursor-pointer">
              <input
                type="checkbox"
                checked={autoRefresh}
                onChange={(e) => setAutoRefresh(e.target.checked)}
                className="accent-primary-600"
              />
              Auto-refresh (15s)
            </label>
            <button
              onClick={handleResetCooldowns}
              disabled={resetting}
              className="px-3 py-2 rounded-xl border border-theme bg-theme-soft text-theme text-xs font-medium hover:shadow-sm transition-all disabled:opacity-50"
            >
              {resetting ? 'Resetting...' : 'Reset cooldowns'}
            </button>
            <button
              onClick={handleTestProviders}
              disabled={testing}
              className="btn-primary inline-flex items-center gap-2 text-xs py-2 px-4"
            >
              <FiZap size={14} />
              {testing ? 'Testing...' : 'Test all providers'}
            </button>
            <button
              onClick={() => loadData()}
              disabled={loading}
              className="p-2 rounded-xl border border-theme bg-theme-soft text-theme hover:shadow-sm transition-all"
              aria-label="Refresh"
            >
              <FiRefreshCw size={16} className={loading ? 'animate-spin' : ''} />
            </button>
          </div>
        </div>

        {/* Platform KPI Strip */}
        <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-7 gap-3">
          <div className="card p-4">
            <p className="text-xs text-theme-muted">Total Users</p>
            <p className="font-display text-2xl font-bold text-theme mt-1">{sys.total_users ?? 0}</p>
          </div>
          <div className="card p-4">
            <p className="text-xs text-theme-muted">New (7d)</p>
            <p className="font-display text-2xl font-bold text-primary-500 mt-1">{sys.new_users_7d ?? 0}</p>
          </div>
          <div className="card p-4">
            <p className="text-xs text-theme-muted">Disabled</p>
            <p className="font-display text-2xl font-bold text-red-500 mt-1">{sys.disabled_users ?? 0}</p>
          </div>
          <div className="card p-4">
            <p className="text-xs text-theme-muted">Chat Sessions</p>
            <p className="font-display text-2xl font-bold text-theme mt-1">{sys.total_chat_sessions ?? 0}</p>
          </div>
          <div className="card p-4">
            <p className="text-xs text-theme-muted">Symptom Logs</p>
            <p className="font-display text-2xl font-bold text-theme mt-1">{sys.total_symptom_logs ?? 0}</p>
          </div>
          <div className="card p-4">
            <p className="text-xs text-theme-muted">Vision Scans</p>
            <p className="font-display text-2xl font-bold text-theme mt-1">{sys.total_vision_analyses ?? 0}</p>
          </div>
          <div className="card p-4">
            <p className="text-xs text-theme-muted">LLM OK (24h)</p>
            <p className="font-display text-2xl font-bold text-emerald-500 mt-1">{sum.success_rate ?? 100}%</p>
          </div>
        </div>

        {/* Live Probe Results */}
        {probeResults ? (
          <div className="card space-y-2">
            <div className="flex items-center justify-between">
              <p className="text-xs font-semibold uppercase tracking-wide text-theme-muted">Live Probe Results</p>
              <button onClick={() => setProbeResults(null)} className="text-xs text-theme-muted hover:text-theme">
                Dismiss
              </button>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              {probeResults.map((r) => (
                <div key={r.provider} className="rounded-xl border border-theme bg-theme-soft p-3 text-sm space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-theme capitalize">{r.provider}</span>
                    <span className={`text-xs px-2 py-0.5 rounded-full border ${STATE_STYLES[r.status] || STATE_STYLES.unconfigured}`}>
                      {r.status}
                    </span>
                  </div>
                  <p className="text-xs text-theme-muted">
                    Model: <span className="font-mono text-theme">{r.model || '—'}</span> · {r.latency_ms}ms
                  </p>
                  {r.error ? <p className="text-xs text-red-500 break-words">{r.error}</p> : null}
                </div>
              ))}
            </div>
          </div>
        ) : null}

        {/* Navigation Tabs */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="inline-flex flex-wrap rounded-xl border border-theme bg-theme-soft p-1 gap-1">
            {[
              { id: 'users', label: `Users (${usersTotal})`, icon: FiUsers },
              { id: 'llm', label: `LLM Logs (${llmLogs.length})`, icon: FiActivity },
              { id: 'chats', label: `Chat Logs (${chatLogs.length})`, icon: FiMessageSquare },
              { id: 'knowledge', label: `Knowledge (${kbTotal})`, icon: FiBookOpen },
              { id: 'audit', label: `System & Audit`, icon: FiServer },
            ].map(({ id, label, icon: Icon }) => (
              <button
                key={id}
                onClick={() => setTab(id)}
                className={`inline-flex items-center gap-2 px-3.5 py-2 rounded-lg text-xs sm:text-sm font-medium transition-all ${
                  tab === id ? 'bg-primary-600 text-white' : 'text-theme-muted hover:text-theme'
                }`}
              >
                <Icon size={14} /> {label}
              </button>
            ))}
          </div>

          {tab === 'users' ? (
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <FiSearch className="absolute left-3 top-1/2 -translate-y-1/2 text-theme-muted" size={14} />
                <input
                  type="text"
                  value={userSearch}
                  onChange={(e) => setUserSearch(e.target.value)}
                  placeholder="Search name, email, district..."
                  className="input-field py-2 pl-9 pr-3 text-xs w-60"
                />
              </div>
              <select
                value={userStatusFilter}
                onChange={(e) => setUserStatusFilter(e.target.value)}
                className="input-field py-2 px-3 text-xs w-auto"
              >
                <option value="all">All users</option>
                <option value="active">Active</option>
                <option value="disabled">Disabled</option>
              </select>
            </div>
          ) : tab === 'llm' ? (
            <div className="flex flex-wrap items-center gap-2">
              <select
                value={providerFilter}
                onChange={(e) => setProviderFilter(e.target.value)}
                className="input-field py-2 px-3 text-xs w-auto"
              >
                <option value="all">All providers</option>
                <option value="groq">Groq</option>
                <option value="gemini">Gemini</option>
                <option value="huggingface">Hugging Face</option>
                <option value="rule_based">Rule-based fallback</option>
              </select>
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="input-field py-2 px-3 text-xs w-auto"
              >
                <option value="all">All statuses</option>
                <option value="ok">OK</option>
                <option value="error">Error</option>
                <option value="fallback">Fallback</option>
              </select>
              <button
                onClick={handleClearLlmLogs}
                className="inline-flex items-center gap-1 px-3 py-2 rounded-xl border border-theme bg-theme-soft text-xs text-red-500 hover:bg-red-500/10"
              >
                <FiTrash2 size={12} /> Clear
              </button>
            </div>
          ) : tab === 'chats' ? (
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <FiSearch className="absolute left-3 top-1/2 -translate-y-1/2 text-theme-muted" size={14} />
                <input
                  type="text"
                  value={chatSearch}
                  onChange={(e) => setChatSearch(e.target.value)}
                  placeholder="Search email or message..."
                  className="input-field py-2 pl-9 pr-3 text-xs w-56"
                />
              </div>
              <select
                value={agentFilter}
                onChange={(e) => setAgentFilter(e.target.value)}
                className="input-field py-2 px-3 text-xs w-auto"
              >
                <option value="all">All modes</option>
                <option value="chat">chat</option>
                <option value="dashboard">dashboard</option>
                <option value="symptoms">symptoms</option>
                <option value="dengue">dengue</option>
                <option value="skin">skin</option>
                <option value="lab">lab</option>
                <option value="prescription">prescription</option>
                <option value="timeline">timeline</option>
              </select>
            </div>
          ) : null}
        </div>

        {/* Tab Body */}
        {tab === 'users' ? (
          <div className="card p-0 overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-theme-soft border-b border-theme text-theme-muted uppercase tracking-wide">
                  <tr>
                    <th className="py-3 px-4">User</th>
                    <th className="py-3 px-4">Location / Age</th>
                    <th className="py-3 px-4">Lang</th>
                    <th className="py-3 px-4">Activity (Sym / Chat / Scan)</th>
                    <th className="py-3 px-4">Status</th>
                    <th className="py-3 px-4">Joined</th>
                    <th className="py-3 px-4 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-theme">
                  {usersList.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="py-10 text-center text-theme-muted">
                        No users found.
                      </td>
                    </tr>
                  ) : (
                    usersList.map((u) => (
                      <tr key={u.id} className="hover:bg-theme-soft/50 transition-colors">
                        <td className="py-3 px-4">
                          <p className="font-semibold text-theme">{u.name || 'Unnamed'}</p>
                          <p className="text-theme-muted">{u.email}</p>
                        </td>
                        <td className="py-3 px-4 text-theme-muted">
                          {u.district || '—'} · {u.age ?? '—'}y
                        </td>
                        <td className="py-3 px-4 uppercase font-mono text-theme-muted">{u.language}</td>
                        <td className="py-3 px-4 font-mono text-theme">
                          {u.symptom_count} / {u.chat_count} / {u.vision_count}
                        </td>
                        <td className="py-3 px-4">
                          <span className={`inline-flex items-center px-2 py-0.5 rounded-full border ${u.is_disabled ? STATE_STYLES.disabled : STATE_STYLES.active}`}>
                            {u.is_disabled ? 'Disabled' : 'Active'}
                          </span>
                        </td>
                        <td className="py-3 px-4 whitespace-nowrap text-theme-muted">{formatTime(u.created_at)}</td>
                        <td className="py-3 px-4">
                          <div className="flex items-center justify-end gap-1.5">
                            <button
                              onClick={() => handleViewUser(u.id)}
                              className="p-1.5 rounded-lg border border-theme bg-theme-soft text-theme hover:text-primary-500"
                              title="View details"
                            >
                              <FiEye size={13} />
                            </button>
                            <button
                              onClick={() => handleToggleUserStatus(u)}
                              disabled={actingUserId === u.id}
                              className={`p-1.5 rounded-lg border border-theme bg-theme-soft ${
                                u.is_disabled ? 'text-emerald-500' : 'text-amber-500'
                              } disabled:opacity-50`}
                              title={u.is_disabled ? 'Re-enable user' : 'Disable user'}
                            >
                              {u.is_disabled ? <FiUserCheck size={13} /> : <FiSlash size={13} />}
                            </button>
                            <button
                              onClick={() => setConfirmDeleteUser(u)}
                              disabled={actingUserId === u.id}
                              className="p-1.5 rounded-lg border border-theme bg-theme-soft text-red-500 hover:bg-red-500/10 disabled:opacity-50"
                              title="Delete user"
                            >
                              <FiTrash2 size={13} />
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        ) : tab === 'llm' ? (
          <div className="space-y-4">
            {/* Provider Cards */}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              {providers.filter((p) => p.name !== 'rule_based').map((p) => (
                <div key={p.name} className="card p-4 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-sm font-semibold text-theme capitalize">{p.name}</span>
                    <span className={`text-xs px-2 py-0.5 rounded-full border ${STATE_STYLES[p.state] || STATE_STYLES.unconfigured}`}>
                      {p.state}
                    </span>
                  </div>
                  <div className="text-xs space-y-1 text-theme-muted">
                    <p>OK: <span className="text-emerald-500 font-medium">{p.ok_count}</span> · Err: <span className="text-red-500 font-medium">{p.error_count}</span> · Avg: {p.avg_latency_ms}ms</p>
                    <p className="truncate">Last model: <span className="font-mono text-theme">{p.last_model || p.models?.[0] || '—'}</span></p>
                    {p.cooldown_until ? (
                      <p className="text-amber-500">Cooldown until {formatTime(p.cooldown_until)}</p>
                    ) : null}
                    {p.last_error ? (
                      <p className="text-red-500 line-clamp-2 break-words" title={p.last_error}>{p.last_error}</p>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>

            <div className="card p-0 overflow-hidden">
              <div className="px-4 py-2 border-b border-theme text-xs text-theme-muted flex justify-between">
                <span>24h Summary: {sum.total_calls ?? 0} calls · {sum.errors ?? 0} errors · {sum.fallbacks ?? 0} fallbacks · {sum.avg_latency_ms ?? 0}ms avg</span>
                <span>Source: {llmSource}</span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="bg-theme-soft border-b border-theme text-theme-muted uppercase tracking-wide">
                    <tr>
                      <th className="py-3 px-4">Time</th>
                      <th className="py-3 px-4">Provider</th>
                      <th className="py-3 px-4">Model</th>
                      <th className="py-3 px-4">Op</th>
                      <th className="py-3 px-4">Status</th>
                      <th className="py-3 px-4">Latency</th>
                      <th className="py-3 px-4">In/Out</th>
                      <th className="py-3 px-4">Error Detail</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-theme">
                    {llmLogs.length === 0 ? (
                      <tr>
                        <td colSpan={8} className="py-10 text-center text-theme-muted">
                          No LLM events yet. Click <strong>Test all providers</strong> above or send a chat message.
                        </td>
                      </tr>
                    ) : (
                      llmLogs.map((ev, idx) => (
                        <tr key={`${ev.timestamp}-${idx}`} className="hover:bg-theme-soft/50 transition-colors">
                          <td className="py-3 px-4 whitespace-nowrap text-theme-muted">{formatTime(ev.timestamp)}</td>
                          <td className="py-3 px-4 font-medium text-theme capitalize">{ev.provider}</td>
                          <td className="py-3 px-4 font-mono text-theme-muted">{ev.model || '—'}</td>
                          <td className="py-3 px-4 text-theme-muted">{ev.operation}</td>
                          <td className="py-3 px-4">
                            <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border ${STATE_STYLES[ev.status] || STATE_STYLES.unconfigured}`}>
                              {ev.status === 'ok' ? <FiCheckCircle size={11} /> : <FiAlertTriangle size={11} />}
                              {ev.status}
                            </span>
                          </td>
                          <td className="py-3 px-4 font-mono text-theme">{ev.latency_ms}ms</td>
                          <td className="py-3 px-4 font-mono text-theme-muted">{ev.prompt_chars}/{ev.response_chars}</td>
                          <td className="py-3 px-4 text-red-500 max-w-xs break-words">{ev.error || '—'}</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        ) : tab === 'chats' ? (
          <div className="space-y-3">
            {chatLogs.length === 0 ? (
              <div className="card py-10 text-center text-sm text-theme-muted">
                No chat sessions matched your filter.
              </div>
            ) : (
              chatLogs.map((c) => (
                <div key={c.session_id} className="card p-4 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <div className="flex items-center gap-2">
                      <span className="font-semibold text-theme">{c.user_email}</span>
                      <span className="px-2 py-0.5 rounded-full border border-theme bg-theme-soft text-theme-muted font-mono">
                        {c.agent_mode}
                      </span>
                      <span className="text-theme-muted">{c.message_count} msgs</span>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="text-theme-muted">{formatTime(c.updated_at)}</span>
                      <button
                        onClick={() => handleDeleteChat(c.session_id)}
                        className="p-1.5 rounded-lg border border-theme bg-theme-soft text-red-500 hover:bg-red-500/10"
                        title="Delete chat session"
                      >
                        <FiTrash2 size={12} />
                      </button>
                    </div>
                  </div>
                  {c.last_user_message ? (
                    <p className="text-xs text-theme bg-theme-soft rounded-lg px-3 py-2 break-words">
                      <span className="font-semibold text-primary-500">User:</span> {c.last_user_message}
                    </p>
                  ) : null}
                  {c.last_assistant_message ? (
                    <p className="text-xs text-theme-muted rounded-lg border border-theme px-3 py-2 break-words">
                      <span className="font-semibold text-emerald-500">LLM:</span> {c.last_assistant_message}
                    </p>
                  ) : null}
                </div>
              ))
            )}
          </div>
        ) : tab === 'knowledge' ? (
          <div className="grid grid-cols-1 lg:grid-cols-5 gap-4">
            <form onSubmit={handleUploadKnowledge} className="card p-5 lg:col-span-2 space-y-3">
              <div className="flex items-center gap-2 text-sm font-semibold text-theme">
                <FiUpload size={16} /> Add Medical Guideline (RAG)
              </div>
              <p className="text-xs text-theme-muted">
                Upload free WHO / DGHS / IEDCR PDFs (max 15 MB, up to 800 chunks) or paste text. Only the top matching paragraphs are sent to the LLM — cutting token cost and improving accuracy.
              </p>
              <div>
                <label className="block text-xs font-medium text-theme mb-1">Source title</label>
                <input
                  type="text"
                  value={kbSource}
                  onChange={(e) => setKbSource(e.target.value)}
                  placeholder="e.g. DGHS Dengue Guideline 2025"
                  className="input-field py-2 text-xs"
                  required={!kbFile}
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-theme mb-1">Category</label>
                <select
                  value={kbCategory}
                  onChange={(e) => setKbCategory(e.target.value)}
                  className="input-field py-2 text-xs"
                >
                  <option value="guideline">guideline</option>
                  <option value="dengue">dengue</option>
                  <option value="infectious">infectious</option>
                  <option value="chronic">chronic</option>
                  <option value="maternal">maternal</option>
                  <option value="nutrition">nutrition</option>
                  <option value="emergency">emergency</option>
                  <option value="medicines">medicines</option>
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-theme mb-1">Upload PDF / TXT / MD</label>
                <input
                  type="file"
                  accept=".pdf,.txt,.md"
                  onChange={(e) => setKbFile(e.target.files?.[0] || null)}
                  className="block w-full text-xs text-theme-muted file:mr-3 file:py-1.5 file:px-3 file:rounded-lg file:border file:border-theme file:bg-theme-soft file:text-theme file:text-xs"
                />
              </div>
              {!kbFile ? (
                <div>
                  <label className="block text-xs font-medium text-theme mb-1">Or paste guideline text</label>
                  <textarea
                    value={kbText}
                    onChange={(e) => setKbText(e.target.value)}
                    rows={4}
                    placeholder="Paste WHO / DGHS / IEDCR guideline paragraphs here..."
                    className="input-field py-2 text-xs resize-y"
                  />
                </div>
              ) : null}
              <button
                type="submit"
                disabled={kbUploading}
                className="btn-primary w-full py-2 text-xs inline-flex items-center justify-center gap-2"
              >
                {kbUploading ? <><FiLoader className="animate-spin" size={14} /> Indexing...</> : <><FiUpload size={14} /> Index into Knowledge Base</>}
              </button>
            </form>

            <div className="card p-5 lg:col-span-3 space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-sm font-semibold text-theme">
                  <FiBookOpen size={16} /> Indexed Sources ({kbSources.length})
                </div>
                <span className="text-xs text-theme-muted">{kbTotal} total chunks</span>
              </div>
              {kbSources.length === 0 ? (
                <p className="text-xs text-theme-muted py-6 text-center">
                  Knowledge base is empty. Upload a DGHS/WHO guideline PDF on the left to ground AI answers and reduce token usage.
                </p>
              ) : (
                <div className="space-y-2 max-h-[420px] overflow-y-auto">
                  {kbSources.map((src) => (
                    <div key={`${src.source}-${src.category}`} className="rounded-xl border border-theme bg-theme-soft p-3 space-y-1">
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <div className="flex items-center gap-2 min-w-0">
                          <span className="font-semibold text-theme truncate">{src.source}</span>
                          <span className="px-2 py-0.5 rounded-full border border-theme text-theme-muted font-mono">{src.category}</span>
                          <span className="text-primary-500 font-medium whitespace-nowrap">{src.chunk_count} chunks</span>
                        </div>
                        <button
                          onClick={() => handleDeleteKnowledge(src.source)}
                          className="p-1.5 rounded-lg border border-theme text-red-500 hover:bg-red-500/10"
                          title="Delete source"
                        >
                          <FiTrash2 size={12} />
                        </button>
                      </div>
                      <p className="text-xs text-theme-muted line-clamp-2">{src.sample}</p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <div className="card p-5 space-y-3">
              <div className="flex items-center gap-2 text-sm font-semibold text-theme">
                <FiServer size={16} /> System Health
              </div>
              <div className="text-xs space-y-2 text-theme-muted">
                <div className="flex justify-between">
                  <span>MongoDB Atlas</span>
                  <span className={sys.mongo_connected ? 'text-emerald-500 font-medium' : 'text-red-500 font-medium'}>
                    {sys.mongo_connected ? 'Connected' : 'Down'}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span>Redis Cache</span>
                  <span className={sys.redis_connected ? 'text-emerald-500 font-medium' : 'text-amber-500 font-medium'}>
                    {sys.redis_connected ? 'Connected' : 'Memory fallback'}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span>SMTP Email (OTP)</span>
                  <span className={sys.smtp_configured ? 'text-emerald-500 font-medium' : 'text-amber-500 font-medium'}>
                    {sys.smtp_configured ? 'Configured' : 'Disabled'}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span>Jina AI Embeddings</span>
                  <span className={sys.jina_embed_configured ? 'text-emerald-500 font-medium' : 'text-amber-500 font-medium'}>
                    {sys.jina_embed_configured ? 'Configured' : 'Lexical only'}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span>Unresolved Alerts</span>
                  <span className="text-theme font-medium">{sys.unresolved_alerts ?? 0}</span>
                </div>
                <div className="flex justify-between">
                  <span>LLM Routing Mode</span>
                  <span className="font-mono text-theme">{overview?.llm?.routing_mode || '—'}</span>
                </div>
                <div className="flex justify-between">
                  <span>Provider Order</span>
                  <span className="font-mono text-theme">{(overview?.llm?.provider_order || []).join(' → ') || '—'}</span>
                </div>
              </div>
            </div>

            <div className="card p-5 lg:col-span-2 space-y-3">
              <div className="flex items-center gap-2 text-sm font-semibold text-theme">
                <FiClock size={16} /> Admin Audit Log (last 30 days)
              </div>
              {auditLogs.length === 0 ? (
                <p className="text-xs text-theme-muted py-4">No admin actions recorded yet.</p>
              ) : (
                <div className="divide-y divide-theme max-h-96 overflow-y-auto">
                  {auditLogs.map((a, idx) => (
                    <div key={`${a.created_at}-${idx}`} className="py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
                      <div>
                        <span className="font-mono font-semibold text-primary-500">{a.action}</span>
                        {a.target ? <span className="text-theme"> · {a.target}</span> : null}
                        {a.details ? <span className="text-theme-muted"> — {a.details}</span> : null}
                      </div>
                      <span className="text-theme-muted whitespace-nowrap">{formatTime(a.created_at)}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}
      </main>

      {/* User Detail Modal */}
      {(selectedUser || loadingDetail) ? (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="card w-full max-w-2xl max-h-[85vh] overflow-y-auto space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="font-display text-lg font-bold text-theme">User Details</h3>
              <button
                onClick={() => { setSelectedUser(null); setLoadingDetail(false) }}
                className="p-1.5 rounded-lg text-theme-muted hover:text-theme"
              >
                <FiX size={18} />
              </button>
            </div>
            {loadingDetail ? (
              <div className="py-10 flex justify-center">
                <FiLoader className="animate-spin text-primary-500" size={24} />
              </div>
            ) : selectedUser ? (
              <div className="space-y-4 text-xs">
                <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 rounded-xl bg-theme-soft p-3 border border-theme">
                  <div><span className="text-theme-muted">Name:</span> <p className="font-semibold text-theme">{selectedUser.user.name}</p></div>
                  <div><span className="text-theme-muted">Email:</span> <p className="font-semibold text-theme break-all">{selectedUser.user.email}</p></div>
                  <div><span className="text-theme-muted">District / Age:</span> <p className="font-semibold text-theme">{selectedUser.user.district || '—'} · {selectedUser.user.age ?? '—'}</p></div>
                  <div><span className="text-theme-muted">Language:</span> <p className="font-semibold text-theme uppercase">{selectedUser.user.language}</p></div>
                  <div><span className="text-theme-muted">Status:</span> <p className={`font-semibold ${selectedUser.user.is_disabled ? 'text-red-500' : 'text-emerald-500'}`}>{selectedUser.user.is_disabled ? 'Disabled' : 'Active'}</p></div>
                  <div><span className="text-theme-muted">Joined:</span> <p className="font-semibold text-theme">{formatTime(selectedUser.user.created_at)}</p></div>
                </div>

                <div>
                  <p className="font-semibold text-theme mb-1.5">Recent Symptoms ({selectedUser.recent_symptoms.length})</p>
                  {selectedUser.recent_symptoms.length === 0 ? (
                    <p className="text-theme-muted">None yet.</p>
                  ) : (
                    <div className="space-y-1.5">
                      {selectedUser.recent_symptoms.map((s) => (
                        <div key={s.id} className="rounded-lg border border-theme px-3 py-2 flex justify-between gap-2">
                          <span className="text-theme truncate">{s.predicted_disease || (s.symptoms || []).join(', ') || 'Symptom entry'}</span>
                          <span className="text-theme-muted whitespace-nowrap">{formatTime(s.created_at)}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div>
                  <p className="font-semibold text-theme mb-1.5">Recent Chats ({selectedUser.recent_chats.length})</p>
                  {selectedUser.recent_chats.length === 0 ? (
                    <p className="text-theme-muted">None yet.</p>
                  ) : (
                    <div className="space-y-1.5">
                      {selectedUser.recent_chats.map((c) => (
                        <div key={c.session_id} className="rounded-lg border border-theme px-3 py-2">
                          <div className="flex justify-between text-theme-muted mb-1">
                            <span className="font-mono">{c.agent_mode} · {c.message_count} msgs</span>
                            <span>{formatTime(c.updated_at)}</span>
                          </div>
                          <p className="text-theme truncate">{c.preview || '—'}</p>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="flex justify-end gap-2 pt-2 border-t border-theme">
                  <button
                    onClick={() => handleToggleUserStatus(selectedUser.user)}
                    className="px-3 py-2 rounded-xl border border-theme bg-theme-soft text-xs font-medium text-theme"
                  >
                    {selectedUser.user.is_disabled ? 'Re-enable Account' : 'Disable Account'}
                  </button>
                  <button
                    onClick={() => setConfirmDeleteUser(selectedUser.user)}
                    className="px-3 py-2 rounded-xl bg-red-600 text-white text-xs font-medium hover:bg-red-700"
                  >
                    Delete Account
                  </button>
                </div>
              </div>
            ) : null}
          </div>
        </div>
      ) : null}

      {/* Delete Confirmation Modal */}
      {confirmDeleteUser ? (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="card w-full max-w-md space-y-4">
            <h3 className="font-display text-lg font-bold text-theme">Delete user account?</h3>
            <p className="text-sm text-theme-muted">
              This will permanently delete <strong className="text-theme">{confirmDeleteUser.email}</strong> and all of their symptoms, chats, alerts, and vision analyses. This cannot be undone.
            </p>
            <div className="flex justify-end gap-2">
              <button
                onClick={() => setConfirmDeleteUser(null)}
                className="px-4 py-2 rounded-xl border border-theme bg-theme-soft text-xs font-medium text-theme"
              >
                Cancel
              </button>
              <button
                onClick={handleConfirmDeleteUser}
                disabled={actingUserId === confirmDeleteUser.id}
                className="px-4 py-2 rounded-xl bg-red-600 text-white text-xs font-medium hover:bg-red-700 disabled:opacity-50"
              >
                {actingUserId === confirmDeleteUser.id ? 'Deleting...' : 'Delete permanently'}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  )
}
