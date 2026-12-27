import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import toast from 'react-hot-toast'
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
} from 'recharts'
import {
  FiRefreshCw,
  FiActivity,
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
  FiGrid,
  FiDownload,
  FiMenu,
  FiHeart,
  FiCamera,
  FiExternalLink,
  FiAlertTriangle,
} from 'react-icons/fi'
import { useTheme } from '../context/ThemeContext'
import { adminAPI, extractErrorMessage } from '../utils/api'

const STATE_STYLES = {
  healthy: 'bg-emerald-500/12 text-emerald-600 dark:text-emerald-400 border-emerald-500/25',
  cooldown: 'bg-amber-500/12 text-amber-600 dark:text-amber-400 border-amber-500/25',
  unconfigured: 'bg-slate-500/12 text-theme-muted border-theme',
  fallback: 'bg-blue-500/12 text-blue-600 dark:text-blue-400 border-blue-500/25',
  ok: 'bg-emerald-500/12 text-emerald-600 dark:text-emerald-400 border-emerald-500/25',
  error: 'bg-red-500/12 text-red-600 dark:text-red-400 border-red-500/25',
  active: 'bg-emerald-500/12 text-emerald-600 dark:text-emerald-400 border-emerald-500/25',
  disabled: 'bg-red-500/12 text-red-600 dark:text-red-400 border-red-500/25',
}

const DOT_COLORS = {
  healthy: 'bg-emerald-500',
  ok: 'bg-emerald-500',
  cooldown: 'bg-amber-500',
  fallback: 'bg-blue-500',
  error: 'bg-red-500',
  unconfigured: 'bg-slate-400',
}

const NAV_ITEMS = [
  { id: 'overview', label: 'Overview', icon: FiGrid },
  { id: 'users', label: 'Users', icon: FiUsers },
  { id: 'llm', label: 'LLM Logs', icon: FiActivity },
  { id: 'chats', label: 'Chat Logs', icon: FiMessageSquare },
  { id: 'knowledge', label: 'Knowledge Base', icon: FiBookOpen },
  { id: 'system', label: 'System & Audit', icon: FiServer },
]

function formatTime(iso) {
  if (!iso) return '—'
  try {
    return new Date(iso).toLocaleString(undefined, {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    })
  } catch {
    return iso
  }
}

function getInitials(name, email) {
  const src = (name || email || '?').trim()
  const parts = src.split(/\s+/).filter(Boolean)
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase()
  return src.slice(0, 2).toUpperCase()
}

function downloadCsv(filename, headers, rows) {
  const esc = (v) => {
    let s = String(v ?? '')
    if (/^[=+\-@\t\r]/.test(s)) {
      s = `'${s}`
    }
    return `"${s.replace(/"/g, '""')}"`
  }
  const lines = [headers.map(esc).join(','), ...rows.map((r) => r.map(esc).join(','))]
  const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

function KpiCard({ icon: Icon, label, value, sub, tone = 'primary' }) {
  const tones = {
    primary: 'bg-primary-600/12 text-primary-600 dark:text-primary-400',
    emerald: 'bg-emerald-500/12 text-emerald-600 dark:text-emerald-400',
    blue: 'bg-blue-500/12 text-blue-600 dark:text-blue-400',
    amber: 'bg-amber-500/12 text-amber-600 dark:text-amber-400',
    red: 'bg-red-500/12 text-red-600 dark:text-red-400',
  }
  return (
    <div className="card p-5 flex items-start justify-between gap-3 hover:shadow-md transition-shadow">
      <div className="min-w-0">
        <p className="text-xs font-medium text-theme-muted">{label}</p>
        <p className="font-display text-2xl font-bold text-theme mt-1 leading-tight">{value}</p>
        {sub ? <p className="text-xs text-theme-muted mt-1">{sub}</p> : null}
      </div>
      <div className={`w-10 h-10 rounded-xl shrink-0 flex items-center justify-center ${tones[tone] || tones.primary}`}>
        <Icon size={18} />
      </div>
    </div>
  )
}

function StatusPill({ status, label }) {
  return (
    <span className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full border text-xs font-medium ${STATE_STYLES[status] || STATE_STYLES.unconfigured}`}>
      <span className={`w-1.5 h-1.5 rounded-full ${DOT_COLORS[status] || DOT_COLORS.unconfigured}`} />
      {label || status}
    </span>
  )
}

export default function AdminLogsPage() {
  const navigate = useNavigate()
  const { isDark, toggleTheme } = useTheme()
  const [adminUser, setAdminUser] = useState(null)
  const [authChecking, setAuthChecking] = useState(true)
  const [activeTab, setActiveTab] = useState('overview')
  const [sidebarOpen, setSidebarOpen] = useState(false)

  // Overview
  const [overview, setOverview] = useState(null)
  const [loading, setLoading] = useState(false)
  const [autoRefresh, setAutoRefresh] = useState(false)

  // Users
  const [usersList, setUsersList] = useState([])
  const [usersTotal, setUsersTotal] = useState(0)
  const [userSearch, setUserSearch] = useState('')
  const [debouncedUserSearch, setDebouncedUserSearch] = useState('')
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
  const [debouncedChatSearch, setDebouncedChatSearch] = useState('')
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

  // Request sequencing and file input refs
  const loadReqIdRef = useRef(0)
  const userDetailReqIdRef = useRef(0)
  const fileInputRef = useRef(null)

  useEffect(() => {
    const id = setTimeout(() => setDebouncedUserSearch(userSearch), 300)
    return () => clearTimeout(id)
  }, [userSearch])

  useEffect(() => {
    const id = setTimeout(() => setDebouncedChatSearch(chatSearch), 300)
    return () => clearTimeout(id)
  }, [chatSearch])

  useEffect(() => {
    adminAPI
      .me()
      .then((res) => setAdminUser(res.data))
      .catch(() => navigate('/admin/login', { replace: true }))
      .finally(() => setAuthChecking(false))
  }, [navigate])

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape') {
        userDetailReqIdRef.current += 1
        setSelectedUser(null)
        setConfirmDeleteUser(null)
        setLoadingDetail(false)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const loadData = useCallback(async (silent = false) => {
    const reqId = ++loadReqIdRef.current
    if (!silent) setLoading(true)
    try {
      const [ovRes, usrRes, logRes, chatRes, audRes, kbRes] = await Promise.allSettled([
        adminAPI.overview(),
        adminAPI.users({ q: debouncedUserSearch, status: userStatusFilter, limit: 100 }),
        adminAPI.llmLogs({ provider: providerFilter, status: statusFilter, limit: 150 }),
        adminAPI.chatLogs({ q: debouncedChatSearch, agentMode: agentFilter, limit: 80 }),
        adminAPI.auditLogs(80),
        adminAPI.knowledge(),
      ])

      if (reqId !== loadReqIdRef.current) return

      const allResults = [ovRes, usrRes, logRes, chatRes, audRes, kbRes]
      const unauthorized = allResults.some(
        (r) => r.status === 'rejected' && (r.reason?.response?.status === 401 || r.reason?.response?.status === 403)
      )
      if (unauthorized) {
        navigate('/admin/login', { replace: true })
        return
      }

      const labels = ['overview', 'users', 'LLM logs', 'chat logs', 'audit logs', 'knowledge base']
      const failed = allResults
        .map((r, i) => (r.status === 'rejected' ? labels[i] : null))
        .filter(Boolean)
      if (failed.length > 0 && !silent) {
        toast.error(`Failed to load: ${failed.join(', ')}`)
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
      if (!silent && reqId === loadReqIdRef.current) setLoading(false)
    }
  }, [debouncedUserSearch, userStatusFilter, providerFilter, statusFilter, debouncedChatSearch, agentFilter, navigate])

  useEffect(() => {
    if (adminUser) loadData()
  }, [adminUser, loadData])

  useEffect(() => {
    if (!autoRefresh || !adminUser) return
    const id = setInterval(() => loadData(true), 15000)
    return () => clearInterval(id)
  }, [autoRefresh, adminUser, loadData])

  const sys = overview?.system || {}
  const sum = overview?.summary_24h || {}
  const providers = overview?.llm?.providers || []

  const providerChartData = useMemo(
    () =>
      providers
        .filter((p) => p.name !== 'rule_based')
        .map((p) => ({
          name: p.name.charAt(0).toUpperCase() + p.name.slice(1),
          OK: p.ok_count || 0,
          Errors: p.error_count || 0,
          AvgMs: p.avg_latency_ms || 0,
        })),
    [providers]
  )

  const navBadges = {
    users: usersTotal,
    llm: llmLogs.length,
    chats: chatLogs.length,
    knowledge: kbTotal,
  }

  const handleLogout = async () => {
    try {
      await adminAPI.logout()
    } catch {
      // Ignore logout errors
    }
    navigate('/admin/login', { replace: true })
  }

  const handleViewUser = async (userId) => {
    const reqId = ++userDetailReqIdRef.current
    setLoadingDetail(true)
    setSelectedUser(null)
    try {
      const res = await adminAPI.userDetail(userId)
      if (reqId !== userDetailReqIdRef.current) return
      setSelectedUser(res.data)
    } catch (err) {
      if (reqId !== userDetailReqIdRef.current) return
      toast.error(extractErrorMessage(err) || 'Could not load user details')
    } finally {
      if (reqId === userDetailReqIdRef.current) setLoadingDetail(false)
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
      const notifyKnowledgeResult = (data, actionVerb) => {
        const count = data?.chunks_added || 0
        const src = data?.source || kbSource || 'source'
        const embedProvider = data?.embedding_provider || 'none'
        if (embedProvider === 'none') {
          toast(
            `${actionVerb} ${count} chunks from ${src} (text-only fallback: embeddings unavailable)`,
            { icon: <FiAlertTriangle className="text-amber-500 shrink-0" size={16} />, duration: 6000 }
          )
        } else {
          toast.success(`${actionVerb} ${count} chunks from ${src} (embeddings: ${embedProvider})`)
        }
      }

      if (kbFile) {
        const res = await adminAPI.uploadKnowledge(kbFile, kbSource, kbCategory)
        notifyKnowledgeResult(res.data, 'Indexed')
        setKbFile(null)
        if (fileInputRef.current) fileInputRef.current.value = ''
      } else {
        const res = await adminAPI.addKnowledgeText({
          source: kbSource,
          category: kbCategory,
          content: kbText,
        })
        notifyKnowledgeResult(res.data, 'Added')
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

  const exportUsersCsv = () => {
    downloadCsv(
      'nirovaai-users.csv',
      ['Name', 'Email', 'District', 'Age', 'Language', 'Status', 'Symptoms', 'Chats', 'Scans', 'Joined'],
      usersList.map((u) => [
        u.name, u.email, u.district, u.age ?? '', u.language,
        u.is_disabled ? 'Disabled' : 'Active',
        u.symptom_count, u.chat_count, u.vision_count, u.created_at || '',
      ])
    )
  }

  const exportLlmCsv = () => {
    downloadCsv(
      'nirovaai-llm-logs.csv',
      ['Timestamp', 'Provider', 'Model', 'Operation', 'Status', 'Latency_ms', 'PromptChars', 'ResponseChars', 'Error'],
      llmLogs.map((ev) => [
        ev.timestamp, ev.provider, ev.model, ev.operation, ev.status,
        ev.latency_ms, ev.prompt_chars, ev.response_chars, ev.error || '',
      ])
    )
  }

  if (authChecking || !adminUser) {
    return (
      <div className="min-h-screen bg-app flex items-center justify-center">
        <div className="flex flex-col items-center gap-3">
          <FiLoader className="animate-spin text-primary-500" size={26} />
          <p className="text-xs text-theme-muted">Loading Admin Console...</p>
        </div>
      </div>
    )
  }

  const activeNav = NAV_ITEMS.find((n) => n.id === activeTab) || NAV_ITEMS[0]

  return (
    <div className="min-h-screen bg-app transition-colors duration-300 flex">
      {/* Mobile Drawer Backdrop */}
      {sidebarOpen ? (
        <button
          onClick={() => setSidebarOpen(false)}
          className="fixed inset-0 z-30 bg-black/40 md:hidden"
          aria-label="Close sidebar"
        />
      ) : null}

      {/* Admin Sidebar */}
      <aside
        className={`w-64 surface-panel border-r border-theme flex flex-col fixed inset-y-0 left-0 z-40 transition-transform duration-300 ${
          sidebarOpen ? 'translate-x-0' : '-translate-x-full md:translate-x-0'
        }`}
      >
        {/* Brand */}
        <div className="h-16 px-5 border-b border-theme flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-primary-500 to-primary-700 flex items-center justify-center shadow-md shadow-primary-700/25">
              <FiShield className="text-white" size={17} />
            </div>
            <div>
              <p className="font-display font-bold text-theme text-sm leading-none">NirovaAI</p>
              <p className="text-[11px] text-primary-500 font-medium mt-0.5 leading-none">Admin Console</p>
            </div>
          </div>
          <button
            onClick={() => setSidebarOpen(false)}
            className="md:hidden p-1.5 rounded-lg text-theme-muted hover:text-theme"
            aria-label="Close menu"
          >
            <FiX size={18} />
          </button>
        </div>

        {/* Navigation */}
        <nav className="flex-1 p-3 space-y-1 overflow-y-auto">
          {NAV_ITEMS.map(({ id, label, icon: Icon }) => {
            const active = activeTab === id
            const badge = navBadges[id]
            return (
              <button
                key={id}
                onClick={() => { setActiveTab(id); setSidebarOpen(false) }}
                className={`w-full flex items-center justify-between gap-2 px-3.5 py-2.5 rounded-xl text-sm font-medium transition-all ${
                  active
                    ? 'bg-primary-600/15 text-primary-600 dark:text-primary-400 border border-primary-500/25'
                    : 'text-theme-muted hover:bg-theme-soft hover:text-theme border border-transparent'
                }`}
              >
                <span className="flex items-center gap-3">
                  <Icon size={17} />
                  {label}
                </span>
                {typeof badge === 'number' ? (
                  <span className={`text-[11px] px-2 py-0.5 rounded-full font-mono ${active ? 'bg-primary-600/20 text-primary-600 dark:text-primary-300' : 'bg-theme-soft text-theme-muted'}`}>
                    {badge}
                  </span>
                ) : null}
              </button>
            )
          })}
        </nav>

        {/* System Mini Status + Admin Profile */}
        <div className="p-3 border-t border-theme space-y-2.5">
          <div className="px-3 py-2 rounded-xl bg-theme-soft border border-theme flex items-center justify-between text-xs">
            <span className="flex items-center gap-2 text-theme-muted">
              <span className={`w-2 h-2 rounded-full ${sys.mongo_connected ? 'bg-emerald-500 animate-pulse' : 'bg-red-500'}`} />
              {sys.mongo_connected ? 'API Online' : 'Check DB'}
            </span>
            <span className="font-mono text-[11px] text-theme-muted">
              {sum.success_rate ?? 100}% OK
            </span>
          </div>

          <div className="flex items-center gap-2.5 px-3 py-2 rounded-xl bg-theme-soft">
            <div className="w-8 h-8 rounded-full bg-primary-600/20 text-primary-600 dark:text-primary-400 text-xs font-bold flex items-center justify-center shrink-0">
              {getInitials('Admin', adminUser.email)}
            </div>
            <div className="min-w-0 flex-1">
              <p className="text-xs font-semibold text-theme truncate">Administrator</p>
              <p className="text-[11px] text-theme-muted truncate">{adminUser.email}</p>
            </div>
          </div>

          <div className="flex gap-1.5">
            <Link
              to="/"
              className="flex-1 inline-flex items-center justify-center gap-1.5 px-2.5 py-2 rounded-xl border border-theme bg-theme-soft text-xs font-medium text-theme hover:shadow-sm transition-all"
            >
              <FiExternalLink size={12} /> Site
            </Link>
            <button
              onClick={handleLogout}
              className="flex-1 inline-flex items-center justify-center gap-1.5 px-2.5 py-2 rounded-xl border border-theme bg-theme-soft text-xs font-medium text-theme hover:text-red-500 hover:border-red-500/30 transition-all"
            >
              <FiLogOut size={12} /> Sign out
            </button>
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex-1 md:ml-64 min-h-screen flex flex-col">
        {/* Top Bar */}
        <header className="sticky top-0 z-20 h-16 border-b border-theme bg-theme-header backdrop-blur-md px-4 sm:px-6 lg:px-8 flex items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <button
              onClick={() => setSidebarOpen(true)}
              className="md:hidden p-2 rounded-xl border border-theme bg-theme-soft text-theme"
              aria-label="Open menu"
            >
              <FiMenu size={17} />
            </button>
            <div className="min-w-0">
              <h1 className="font-display text-lg font-bold text-theme truncate">{activeNav.label}</h1>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <label className="hidden sm:inline-flex items-center gap-2 px-3 py-1.5 rounded-xl border border-theme bg-theme-soft text-xs font-medium text-theme cursor-pointer">
              <input
                type="checkbox"
                checked={autoRefresh}
                onChange={(e) => setAutoRefresh(e.target.checked)}
                className="accent-primary-600"
              />
              Auto-refresh
            </label>
            <button
              onClick={handleTestProviders}
              disabled={testing}
              className="btn-primary inline-flex items-center gap-1.5 text-xs py-2 px-3.5"
            >
              <FiZap size={13} />
              <span className="hidden sm:inline">{testing ? 'Testing...' : 'Test LLMs'}</span>
            </button>
            <button
              onClick={() => loadData()}
              disabled={loading}
              className="p-2 rounded-xl border border-theme bg-theme-soft text-theme hover:shadow-sm transition-all"
              title="Refresh data"
            >
              <FiRefreshCw size={15} className={loading ? 'animate-spin' : ''} />
            </button>
            <button
              onClick={toggleTheme}
              className="p-2 rounded-xl border border-theme bg-theme-soft text-theme hover:shadow-sm transition-all"
              aria-label="Toggle color mode"
            >
              {isDark ? <FiSun size={15} /> : <FiMoon size={15} />}
            </button>
          </div>
        </header>

        <main className="flex-1 w-full max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6 space-y-6">
          {/* Live Probe Results Banner */}
          {probeResults ? (
            <div className="card p-4 space-y-3 border-primary-500/30">
              <div className="flex items-center justify-between">
                <p className="text-xs font-semibold uppercase tracking-wider text-theme-muted flex items-center gap-2">
                  <FiZap className="text-primary-500" size={14} /> Live LLM Probe Results
                </p>
                <button onClick={() => setProbeResults(null)} className="text-xs text-theme-muted hover:text-theme">
                  Dismiss
                </button>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                {probeResults.map((r) => (
                  <div key={r.provider} className="rounded-xl border border-theme bg-theme-soft p-3.5 space-y-1">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-sm text-theme capitalize">{r.provider}</span>
                      <StatusPill status={r.status} />
                    </div>
                    <p className="text-xs text-theme-muted">
                      <span className="font-mono text-theme">{r.model || '—'}</span> · {r.latency_ms}ms
                    </p>
                    {r.error ? <p className="text-xs text-red-500 break-words pt-1">{r.error}</p> : null}
                  </div>
                ))}
              </div>
            </div>
          ) : null}

          {/* ── OVERVIEW TAB ── */}
          {activeTab === 'overview' ? (
            <div className="space-y-6">
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
                <KpiCard icon={FiUsers} label="Total Users" value={sys.total_users ?? 0} sub={`${sys.new_users_7d ?? 0} joined last 7d`} tone="primary" />
                <KpiCard icon={FiMessageSquare} label="Chat Sessions" value={sys.total_chat_sessions ?? 0} sub={`${sum.total_calls ?? 0} LLM calls (24h)`} tone="blue" />
                <KpiCard icon={FiHeart} label="Symptom Logs" value={sys.total_symptom_logs ?? 0} sub={`${sys.unresolved_alerts ?? 0} open alerts`} tone="emerald" />
                <KpiCard icon={FiCamera} label="Vision Scans" value={sys.total_vision_analyses ?? 0} sub={`${kbTotal} RAG chunks`} tone="amber" />
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                {/* Provider Calls Chart */}
                <div className="card p-5 lg:col-span-2 space-y-4">
                  <div className="flex items-center justify-between">
                    <div>
                      <h2 className="font-display text-base font-bold text-theme">LLM Calls by Provider</h2>
                      <p className="text-xs text-theme-muted">Success rate: {sum.success_rate ?? 100}% · Avg latency: {sum.avg_latency_ms ?? 0}ms</p>
                    </div>
                    <button
                      onClick={handleResetCooldowns}
                      disabled={resetting}
                      className="px-3 py-1.5 rounded-xl border border-theme bg-theme-soft text-xs font-medium text-theme hover:shadow-sm disabled:opacity-50"
                    >
                      {resetting ? 'Resetting...' : 'Reset cooldowns'}
                    </button>
                  </div>
                  <div className="h-56">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={providerChartData} barSize={28}>
                        <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.2)" />
                        <XAxis dataKey="name" tick={{ fontSize: 12, fill: '#94a3b8' }} axisLine={false} tickLine={false} />
                        <YAxis allowDecimals={false} tick={{ fontSize: 12, fill: '#94a3b8' }} axisLine={false} tickLine={false} />
                        <Tooltip
                          contentStyle={{
                            backgroundColor: isDark ? '#0f172a' : '#ffffff',
                            borderColor: isDark ? '#334155' : '#e2e8f0',
                            borderRadius: '12px',
                            fontSize: '12px',
                          }}
                        />
                        <Bar dataKey="OK" fill="#10b981" radius={[6, 6, 0, 0]} />
                        <Bar dataKey="Errors" fill="#ef4444" radius={[6, 6, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </div>

                {/* Live Service Health */}
                <div className="card p-5 space-y-4">
                  <h2 className="font-display text-base font-bold text-theme">Infrastructure</h2>
                  <div className="space-y-3 text-xs">
                    {[
                      { name: 'MongoDB Atlas', ok: sys.mongo_connected, yes: 'Connected', no: 'Down' },
                      { name: 'Redis Cache', ok: sys.redis_connected, yes: 'Connected', no: 'Memory fallback', warn: true },
                      { name: 'SMTP (Email OTP)', ok: sys.smtp_configured, yes: 'Configured', no: 'Disabled', warn: true },
                      { name: 'Jina Embeddings', ok: sys.jina_embed_configured, yes: 'Active (512d)', no: 'Lexical only', warn: true },
                    ].map((svc) => (
                      <div key={svc.name} className="flex items-center justify-between py-2 border-b border-theme last:border-b-0">
                        <span className="text-theme font-medium">{svc.name}</span>
                        <StatusPill
                          status={svc.ok ? 'ok' : svc.warn ? 'cooldown' : 'error'}
                          label={svc.ok ? svc.yes : svc.no}
                        />
                      </div>
                    ))}
                    <div className="pt-1 flex items-center justify-between text-theme-muted">
                      <span>Routing Mode</span>
                      <span className="font-mono text-theme">{overview?.llm?.routing_mode || '—'}</span>
                    </div>
                  </div>
                </div>
              </div>

              {/* Provider Cards */}
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                {providers.filter((p) => p.name !== 'rule_based').map((p) => (
                  <div key={p.name} className="card p-5 space-y-2.5">
                    <div className="flex items-center justify-between">
                      <span className="font-display font-bold text-sm text-theme capitalize">{p.name}</span>
                      <StatusPill status={p.state} />
                    </div>
                    <div className="grid grid-cols-3 gap-2 text-center bg-theme-soft rounded-xl p-2.5 border border-theme text-xs">
                      <div>
                        <p className="text-theme-muted text-[11px]">OK</p>
                        <p className="font-bold text-emerald-500">{p.ok_count}</p>
                      </div>
                      <div>
                        <p className="text-theme-muted text-[11px]">Errors</p>
                        <p className="font-bold text-red-500">{p.error_count}</p>
                      </div>
                      <div>
                        <p className="text-theme-muted text-[11px]">Latency</p>
                        <p className="font-bold text-theme">{p.avg_latency_ms}ms</p>
                      </div>
                    </div>
                    <p className="text-xs text-theme-muted truncate">
                      Model: <span className="font-mono text-theme">{p.last_model || p.models?.[0] || '—'}</span>
                    </p>
                    {p.last_error ? (
                      <p className="text-xs text-red-500 line-clamp-2 break-words" title={p.last_error}>{p.last_error}</p>
                    ) : null}
                  </div>
                ))}
              </div>
            </div>
          ) : null}

          {/* ── USERS TAB ── */}
          {activeTab === 'users' ? (
            <div className="space-y-4">
              <div className="card p-4 flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-2">
                  <div className="relative">
                    <FiSearch className="absolute left-3 top-1/2 -translate-y-1/2 text-theme-muted" size={14} />
                    <input
                      type="text"
                      value={userSearch}
                      onChange={(e) => setUserSearch(e.target.value)}
                      placeholder="Search name, email, district..."
                      className="input-field py-2 pl-9 pr-3 text-xs w-64"
                    />
                  </div>
                  <select
                    value={userStatusFilter}
                    onChange={(e) => setUserStatusFilter(e.target.value)}
                    className="input-field py-2 px-3 text-xs w-auto"
                  >
                    <option value="all">All statuses</option>
                    <option value="active">Active</option>
                    <option value="disabled">Disabled</option>
                  </select>
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-xs text-theme-muted">{usersTotal} total · {sys.disabled_users ?? 0} disabled</span>
                  <button
                    onClick={exportUsersCsv}
                    className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-theme bg-theme-soft text-xs font-medium text-theme hover:shadow-sm"
                  >
                    <FiDownload size={13} /> Export CSV
                  </button>
                </div>
              </div>

              <div className="card p-0 overflow-hidden">
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-theme-soft border-b border-theme text-theme-muted uppercase tracking-wider text-[11px]">
                      <tr>
                        <th className="py-3 px-4">User</th>
                        <th className="py-3 px-4">Location / Age</th>
                        <th className="py-3 px-4">Lang</th>
                        <th className="py-3 px-4">Activity</th>
                        <th className="py-3 px-4">Status</th>
                        <th className="py-3 px-4">Joined</th>
                        <th className="py-3 px-4 text-right">Actions</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-theme">
                      {usersList.length === 0 ? (
                        <tr>
                          <td colSpan={7} className="py-12 text-center text-theme-muted">
                            No users matched your search.
                          </td>
                        </tr>
                      ) : (
                        usersList.map((u) => (
                          <tr key={u.id} className="hover:bg-theme-soft/50 transition-colors">
                            <td className="py-3 px-4">
                              <div className="flex items-center gap-3">
                                <div className="w-8 h-8 rounded-full bg-primary-600/15 text-primary-600 dark:text-primary-400 font-bold text-[11px] flex items-center justify-center shrink-0">
                                  {getInitials(u.name, u.email)}
                                </div>
                                <div className="min-w-0">
                                  <p className="font-semibold text-theme truncate">{u.name || 'Unnamed'}</p>
                                  <p className="text-theme-muted truncate">{u.email}</p>
                                </div>
                              </div>
                            </td>
                            <td className="py-3 px-4 text-theme-muted">{u.district || '—'} · {u.age ?? '—'}y</td>
                            <td className="py-3 px-4 uppercase font-mono text-theme-muted">{u.language}</td>
                            <td className="py-3 px-4">
                              <div className="flex items-center gap-1.5 font-mono text-[11px]">
                                <span className="px-2 py-0.5 rounded-md bg-emerald-500/10 text-emerald-600 dark:text-emerald-400" title="Symptoms">{u.symptom_count}S</span>
                                <span className="px-2 py-0.5 rounded-md bg-blue-500/10 text-blue-600 dark:text-blue-400" title="Chats">{u.chat_count}C</span>
                                <span className="px-2 py-0.5 rounded-md bg-amber-500/10 text-amber-600 dark:text-amber-400" title="Vision Scans">{u.vision_count}V</span>
                              </div>
                            </td>
                            <td className="py-3 px-4">
                              <StatusPill status={u.is_disabled ? 'disabled' : 'active'} label={u.is_disabled ? 'Disabled' : 'Active'} />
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
                                  className={`p-1.5 rounded-lg border border-theme bg-theme-soft ${u.is_disabled ? 'text-emerald-500' : 'text-amber-500'} disabled:opacity-50`}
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
            </div>
          ) : null}

          {/* ── LLM LOGS TAB ── */}
          {activeTab === 'llm' ? (
            <div className="space-y-4">
              <div className="card p-4 flex flex-wrap items-center justify-between gap-3">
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
                  <span className="text-xs text-theme-muted">Source: {llmSource}</span>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    onClick={handleResetCooldowns}
                    disabled={resetting}
                    className="px-3 py-2 rounded-xl border border-theme bg-theme-soft text-xs font-medium text-theme"
                  >
                    Reset cooldowns
                  </button>
                  <button
                    onClick={exportLlmCsv}
                    className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-theme bg-theme-soft text-xs font-medium text-theme"
                  >
                    <FiDownload size={13} /> CSV
                  </button>
                  <button
                    onClick={handleClearLlmLogs}
                    className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-theme bg-theme-soft text-xs text-red-500 hover:bg-red-500/10"
                  >
                    <FiTrash2 size={12} /> Clear
                  </button>
                </div>
              </div>

              <div className="card p-0 overflow-hidden">
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-theme-soft border-b border-theme text-theme-muted uppercase tracking-wider text-[11px]">
                      <tr>
                        <th className="py-3 px-4">Time</th>
                        <th className="py-3 px-4">Provider</th>
                        <th className="py-3 px-4">Model</th>
                        <th className="py-3 px-4">Task</th>
                        <th className="py-3 px-4">Status</th>
                        <th className="py-3 px-4">Latency</th>
                        <th className="py-3 px-4">In/Out</th>
                        <th className="py-3 px-4">Error Detail</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-theme">
                      {llmLogs.length === 0 ? (
                        <tr>
                          <td colSpan={8} className="py-12 text-center text-theme-muted">
                            No LLM events yet. Click <strong>Test LLMs</strong> in the top bar or send a chat message.
                          </td>
                        </tr>
                      ) : (
                        llmLogs.map((ev, idx) => (
                          <tr key={`${ev.timestamp}-${idx}`} className="hover:bg-theme-soft/50 transition-colors">
                            <td className="py-3 px-4 whitespace-nowrap text-theme-muted">{formatTime(ev.timestamp)}</td>
                            <td className="py-3 px-4 font-semibold text-theme capitalize">{ev.provider}</td>
                            <td className="py-3 px-4 font-mono text-theme-muted">{ev.model || '—'}</td>
                            <td className="py-3 px-4 font-mono text-theme-muted">{ev.operation}</td>
                            <td className="py-3 px-4">
                              <StatusPill status={ev.status} />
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
          ) : null}

          {/* ── CHAT LOGS TAB ── */}
          {activeTab === 'chats' ? (
            <div className="space-y-4">
              <div className="card p-4 flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-2">
                  <div className="relative">
                    <FiSearch className="absolute left-3 top-1/2 -translate-y-1/2 text-theme-muted" size={14} />
                    <input
                      type="text"
                      value={chatSearch}
                      onChange={(e) => setChatSearch(e.target.value)}
                      placeholder="Search email or message..."
                      className="input-field py-2 pl-9 pr-3 text-xs w-64"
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
                <span className="text-xs text-theme-muted">{chatLogs.length} sessions shown</span>
              </div>

              {chatLogs.length === 0 ? (
                <div className="card py-12 text-center text-sm text-theme-muted">
                  No chat sessions matched your filter.
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-3">
                  {chatLogs.map((c) => (
                    <div key={c.session_id} className="card p-4 space-y-2.5 hover:shadow-md transition-shadow">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                        <div className="flex items-center gap-2.5 min-w-0">
                          <div className="w-7 h-7 rounded-full bg-blue-500/15 text-blue-600 dark:text-blue-400 font-bold text-[10px] flex items-center justify-center shrink-0">
                            {getInitials('', c.user_email)}
                          </div>
                          <span className="font-semibold text-theme truncate">{c.user_email}</span>
                          <span className="px-2 py-0.5 rounded-full border border-theme bg-theme-soft text-theme-muted font-mono text-[11px]">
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
                        <p className="text-xs text-theme bg-theme-soft rounded-xl px-3.5 py-2.5 break-words border border-theme">
                          <span className="font-semibold text-primary-600 dark:text-primary-400 mr-1">User:</span>
                          {c.last_user_message}
                        </p>
                      ) : null}
                      {c.last_assistant_message ? (
                        <p className="text-xs text-theme-muted rounded-xl border border-theme px-3.5 py-2.5 break-words">
                          <span className="font-semibold text-emerald-600 dark:text-emerald-400 mr-1">LLM:</span>
                          {c.last_assistant_message}
                        </p>
                      ) : null}
                    </div>
                  ))}
                </div>
              )}
            </div>
          ) : null}

          {/* ── KNOWLEDGE BASE TAB ── */}
          {activeTab === 'knowledge' ? (
            <div className="grid grid-cols-1 lg:grid-cols-5 gap-5">
              <form onSubmit={handleUploadKnowledge} className="card p-5 lg:col-span-2 space-y-4">
                <div>
                  <h2 className="font-display text-base font-bold text-theme flex items-center gap-2">
                    <FiUpload size={16} className="text-primary-500" /> Add Medical Guideline
                  </h2>
                  <p className="text-xs text-theme-muted mt-1">
                    Upload WHO / DGHS / IEDCR PDFs (max 15 MB) or paste text. Auto-embedded with Jina AI when configured.
                  </p>
                </div>

                <div>
                  <label className="block text-xs font-medium text-theme mb-1.5">Source title</label>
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
                  <label className="block text-xs font-medium text-theme mb-1.5">Category</label>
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

                <label className="block rounded-xl border-2 border-dashed border-theme bg-theme-soft p-4 text-center cursor-pointer hover:border-primary-500/60 transition-colors">
                  <FiUpload className="mx-auto text-primary-500 mb-1.5" size={20} />
                  <p className="text-xs font-medium text-theme">
                    {kbFile ? kbFile.name : 'Click to choose PDF, TXT, or MD'}
                  </p>
                  <p className="text-[11px] text-theme-muted mt-0.5">Up to 15 MB · 800 chunks per upload</p>
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept=".pdf,.txt,.md"
                    onChange={(e) => setKbFile(e.target.files?.[0] || null)}
                    className="hidden"
                  />
                </label>

                {!kbFile ? (
                  <div>
                    <label className="block text-xs font-medium text-theme mb-1.5">Or paste guideline text</label>
                    <textarea
                      value={kbText}
                      onChange={(e) => setKbText(e.target.value)}
                      rows={4}
                      placeholder="Paste WHO / DGHS / IEDCR guideline paragraphs..."
                      className="input-field py-2 text-xs resize-y"
                    />
                  </div>
                ) : null}

                <button
                  type="submit"
                  disabled={kbUploading}
                  className="btn-primary w-full py-2.5 text-xs inline-flex items-center justify-center gap-2"
                >
                  {kbUploading ? (
                    <><FiLoader className="animate-spin" size={14} /> Indexing...</>
                  ) : (
                    <><FiUpload size={14} /> Index into Knowledge Base</>
                  )}
                </button>
              </form>

              <div className="card p-5 lg:col-span-3 space-y-4">
                <div className="flex items-center justify-between">
                  <h2 className="font-display text-base font-bold text-theme flex items-center gap-2">
                    <FiBookOpen size={16} className="text-primary-500" /> Indexed Sources ({kbSources.length})
                  </h2>
                  <span className="text-xs px-2.5 py-1 rounded-full bg-theme-soft border border-theme text-theme-muted font-mono">
                    {kbTotal} chunks
                  </span>
                </div>
                {kbSources.length === 0 ? (
                  <div className="py-12 text-center text-xs text-theme-muted border border-dashed border-theme rounded-xl">
                    Knowledge base is empty. Upload your first DGHS/WHO guideline PDF on the left.
                  </div>
                ) : (
                  <div className="space-y-2.5 max-h-[520px] overflow-y-auto pr-1">
                    {kbSources.map((src) => (
                      <div key={`${src.source}-${src.category}`} className="rounded-xl border border-theme bg-theme-soft p-3.5 space-y-1.5">
                        <div className="flex items-center justify-between gap-2 text-xs">
                          <div className="flex flex-wrap items-center gap-2 min-w-0">
                            <span className="font-semibold text-theme truncate">{src.source}</span>
                            <span className="px-2 py-0.5 rounded-full border border-theme bg-app text-theme-muted font-mono text-[11px]">{src.category}</span>
                            <span className="text-primary-600 dark:text-primary-400 font-semibold whitespace-nowrap">{src.chunk_count} chunks</span>
                          </div>
                          <button
                            onClick={() => handleDeleteKnowledge(src.source)}
                            className="p-1.5 rounded-lg border border-theme bg-app text-red-500 hover:bg-red-500/10"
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
          ) : null}

          {/* ── SYSTEM & AUDIT TAB ── */}
          {activeTab === 'system' ? (
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
              <div className="card p-5 space-y-3">
                <h2 className="font-display text-base font-bold text-theme flex items-center gap-2">
                  <FiServer size={16} className="text-primary-500" /> System Health
                </h2>
                <div className="text-xs space-y-2.5">
                  {[
                    { name: 'MongoDB Atlas', ok: sys.mongo_connected, yes: 'Connected', no: 'Down' },
                    { name: 'Redis Cache', ok: sys.redis_connected, yes: 'Connected', no: 'Memory fallback', warn: true },
                    { name: 'SMTP Email (OTP)', ok: sys.smtp_configured, yes: 'Configured', no: 'Disabled', warn: true },
                    { name: 'Jina AI Embeddings', ok: sys.jina_embed_configured, yes: 'Active (512d)', no: 'Lexical only', warn: true },
                  ].map((s) => (
                    <div key={s.name} className="flex items-center justify-between py-2 border-b border-theme">
                      <span className="text-theme-muted">{s.name}</span>
                      <StatusPill status={s.ok ? 'ok' : s.warn ? 'cooldown' : 'error'} label={s.ok ? s.yes : s.no} />
                    </div>
                  ))}
                  <div className="flex justify-between py-1 text-theme-muted">
                    <span>Unresolved Alerts</span>
                    <span className="text-theme font-semibold">{sys.unresolved_alerts ?? 0}</span>
                  </div>
                  <div className="flex justify-between py-1 text-theme-muted">
                    <span>LLM Routing Mode</span>
                    <span className="font-mono text-theme">{overview?.llm?.routing_mode || '—'}</span>
                  </div>
                  <div className="flex justify-between py-1 text-theme-muted gap-2">
                    <span>Provider Order</span>
                    <span className="font-mono text-theme text-right">{(overview?.llm?.provider_order || []).join(' → ') || '—'}</span>
                  </div>
                </div>
              </div>

              <div className="card p-5 lg:col-span-2 space-y-3">
                <div className="flex items-center justify-between">
                  <h2 className="font-display text-base font-bold text-theme flex items-center gap-2">
                    <FiClock size={16} className="text-primary-500" /> Admin Audit Log
                  </h2>
                  <span className="text-xs text-theme-muted">30-day retention</span>
                </div>
                {auditLogs.length === 0 ? (
                  <p className="text-xs text-theme-muted py-8 text-center">No admin actions recorded yet.</p>
                ) : (
                  <div className="divide-y divide-theme max-h-[460px] overflow-y-auto pr-1">
                    {auditLogs.map((a, idx) => (
                      <div key={`${a.created_at}-${idx}`} className="py-3 flex flex-wrap items-center justify-between gap-2 text-xs">
                        <div className="min-w-0">
                          <span className="font-mono font-semibold text-primary-600 dark:text-primary-400">{a.action}</span>
                          {a.target ? <span className="text-theme font-medium"> · {a.target}</span> : null}
                          {a.details ? <p className="text-theme-muted mt-0.5 break-words">{a.details}</p> : null}
                        </div>
                        <span className="text-theme-muted whitespace-nowrap">{formatTime(a.created_at)}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ) : null}
        </main>
      </div>

      {/* User Detail Modal */}
      {(selectedUser || loadingDetail) ? (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="card w-full max-w-2xl max-h-[85vh] overflow-y-auto space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="font-display text-lg font-bold text-theme">User Details</h3>
              <button
                onClick={() => { userDetailReqIdRef.current += 1; setSelectedUser(null); setLoadingDetail(false) }}
                className="p-1.5 rounded-lg text-theme-muted hover:text-theme"
              >
                <FiX size={18} />
              </button>
            </div>
            {loadingDetail ? (
              <div className="py-12 flex justify-center">
                <FiLoader className="animate-spin text-primary-500" size={24} />
              </div>
            ) : selectedUser ? (
              <div className="space-y-4 text-xs">
                <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 rounded-xl bg-theme-soft p-4 border border-theme">
                  <div><span className="text-theme-muted">Name</span><p className="font-semibold text-theme mt-0.5">{selectedUser.user.name}</p></div>
                  <div><span className="text-theme-muted">Email</span><p className="font-semibold text-theme break-all mt-0.5">{selectedUser.user.email}</p></div>
                  <div><span className="text-theme-muted">District / Age</span><p className="font-semibold text-theme mt-0.5">{selectedUser.user.district || '—'} · {selectedUser.user.age ?? '—'}</p></div>
                  <div><span className="text-theme-muted">Language</span><p className="font-semibold text-theme uppercase mt-0.5">{selectedUser.user.language}</p></div>
                  <div><span className="text-theme-muted">Status</span><div className="mt-0.5"><StatusPill status={selectedUser.user.is_disabled ? 'disabled' : 'active'} label={selectedUser.user.is_disabled ? 'Disabled' : 'Active'} /></div></div>
                  <div><span className="text-theme-muted">Joined</span><p className="font-semibold text-theme mt-0.5">{formatTime(selectedUser.user.created_at)}</p></div>
                </div>

                <div>
                  <p className="font-semibold text-theme mb-2">Recent Symptoms ({selectedUser.recent_symptoms.length})</p>
                  {selectedUser.recent_symptoms.length === 0 ? (
                    <p className="text-theme-muted">None yet.</p>
                  ) : (
                    <div className="space-y-1.5">
                      {selectedUser.recent_symptoms.map((s) => (
                        <div key={s.id} className="rounded-xl border border-theme px-3.5 py-2.5 flex justify-between gap-2">
                          <span className="text-theme truncate">{s.predicted_disease || (s.symptoms || []).join(', ') || 'Symptom entry'}</span>
                          <span className="text-theme-muted whitespace-nowrap">{formatTime(s.created_at)}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div>
                  <p className="font-semibold text-theme mb-2">Recent Chats ({selectedUser.recent_chats.length})</p>
                  {selectedUser.recent_chats.length === 0 ? (
                    <p className="text-theme-muted">None yet.</p>
                  ) : (
                    <div className="space-y-1.5">
                      {selectedUser.recent_chats.map((c) => (
                        <div key={c.session_id} className="rounded-xl border border-theme px-3.5 py-2.5">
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

                <div className="flex justify-end gap-2 pt-3 border-t border-theme">
                  <button
                    onClick={() => handleToggleUserStatus(selectedUser.user)}
                    className="px-4 py-2 rounded-xl border border-theme bg-theme-soft text-xs font-medium text-theme"
                  >
                    {selectedUser.user.is_disabled ? 'Re-enable Account' : 'Disable Account'}
                  </button>
                  <button
                    onClick={() => setConfirmDeleteUser(selectedUser.user)}
                    className="px-4 py-2 rounded-xl bg-red-600 text-white text-xs font-medium hover:bg-red-700"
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
