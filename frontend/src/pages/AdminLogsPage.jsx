import { useCallback, useEffect, useState } from 'react'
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
} from 'react-icons/fi'
import { useAuth } from '../context/AuthContext'
import { adminAPI, extractErrorMessage } from '../utils/api'

const STATE_STYLES = {
  healthy: 'bg-emerald-500/15 text-emerald-500 border-emerald-500/30',
  cooldown: 'bg-amber-500/15 text-amber-500 border-amber-500/30',
  unconfigured: 'bg-slate-500/15 text-theme-muted border-theme',
  fallback: 'bg-blue-500/15 text-blue-400 border-blue-500/30',
  ok: 'bg-emerald-500/15 text-emerald-500 border-emerald-500/30',
  error: 'bg-red-500/15 text-red-500 border-red-500/30',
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
  const { user } = useAuth()
  const [tab, setTab] = useState('llm') // 'llm' | 'chats'
  const [overview, setOverview] = useState(null)
  const [llmLogs, setLlmLogs] = useState([])
  const [llmSource, setLlmSource] = useState('mongodb')
  const [chatLogs, setChatLogs] = useState([])
  const [providerFilter, setProviderFilter] = useState('all')
  const [statusFilter, setStatusFilter] = useState('all')
  const [chatSearch, setChatSearch] = useState('')
  const [agentFilter, setAgentFilter] = useState('all')
  const [loading, setLoading] = useState(true)
  const [testing, setTesting] = useState(false)
  const [resetting, setResetting] = useState(false)
  const [probeResults, setProbeResults] = useState(null)
  const [autoRefresh, setAutoRefresh] = useState(false)

  const loadData = useCallback(async (silent = false) => {
    if (!silent) setLoading(true)
    try {
      const [ovRes, logRes, chatRes] = await Promise.all([
        adminAPI.overview(),
        adminAPI.llmLogs({ provider: providerFilter, status: statusFilter, limit: 120 }),
        adminAPI.chatLogs({ q: chatSearch, agentMode: agentFilter, limit: 60 }),
      ])
      setOverview(ovRes.data)
      setLlmLogs(logRes.data?.logs || [])
      setLlmSource(logRes.data?.source || 'mongodb')
      setChatLogs(chatRes.data?.chats || [])
    } catch (err) {
      if (!silent) {
        toast.error(extractErrorMessage(err) || 'Could not load admin logs')
      }
    } finally {
      if (!silent) setLoading(false)
    }
  }, [providerFilter, statusFilter, chatSearch, agentFilter])

  useEffect(() => {
    if (user?.is_admin) {
      loadData()
    } else {
      setLoading(false)
    }
  }, [user?.is_admin, loadData])

  useEffect(() => {
    if (!autoRefresh || !user?.is_admin) return
    const id = setInterval(() => loadData(true), 15000)
    return () => clearInterval(id)
  }, [autoRefresh, user?.is_admin, loadData])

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
    } catch (err) {
      toast.error(extractErrorMessage(err) || 'Could not clear cooldowns')
    } finally {
      setResetting(false)
    }
  }

  if (!user?.is_admin) {
    return (
      <div className="card max-w-lg mx-auto text-center py-12 space-y-3">
        <FiShield className="mx-auto text-amber-500" size={32} />
        <h3 className="font-display text-xl font-bold text-theme">Admin access required</h3>
        <p className="text-sm text-theme-muted">
          Add your account email to <code className="px-1.5 py-0.5 rounded bg-theme-soft">ADMIN_EMAILS</code> in the backend environment to unlock LLM logs and diagnostics.
        </p>
      </div>
    )
  }

  const sys = overview?.system || {}
  const sum = overview?.summary_24h || {}
  const providers = overview?.llm?.providers || []

  return (
    <div className="space-y-6">
      {/* Header controls */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="font-display text-2xl font-bold text-theme">Admin LLM &amp; Error Logs</h3>
          <p className="text-sm text-theme-muted mt-0.5">
            Monitor provider health, latency, fallbacks, errors, and recent chat sessions.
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

      {/* Live Probe Results */}
      {probeResults ? (
        <div className="card space-y-2">
          <p className="text-xs font-semibold uppercase tracking-wide text-theme-muted">Live Probe Results</p>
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

      {/* KPI Strip */}
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-4">
        <div className="card p-4">
          <p className="text-xs text-theme-muted">LLM Calls (24h)</p>
          <p className="font-display text-2xl font-bold text-theme mt-1">{sum.total_calls ?? 0}</p>
        </div>
        <div className="card p-4">
          <p className="text-xs text-theme-muted">Success Rate (24h)</p>
          <p className="font-display text-2xl font-bold text-emerald-500 mt-1">{sum.success_rate ?? 100}%</p>
        </div>
        <div className="card p-4">
          <p className="text-xs text-theme-muted">Errors (24h)</p>
          <p className="font-display text-2xl font-bold text-red-500 mt-1">{sum.errors ?? 0}</p>
        </div>
        <div className="card p-4">
          <p className="text-xs text-theme-muted">Fallbacks (24h)</p>
          <p className="font-display text-2xl font-bold text-amber-500 mt-1">{sum.fallbacks ?? 0}</p>
        </div>
        <div className="card p-4">
          <p className="text-xs text-theme-muted">Avg Latency (24h)</p>
          <p className="font-display text-2xl font-bold text-theme mt-1">{sum.avg_latency_ms ?? 0}ms</p>
        </div>
      </div>

      {/* System Status + Provider Cards */}
      <div className="grid grid-cols-1 lg:grid-cols-4 gap-4">
        <div className="card p-4 space-y-2">
          <div className="flex items-center gap-2 text-sm font-semibold text-theme">
            <FiServer size={15} /> System
          </div>
          <div className="text-xs space-y-1.5 text-theme-muted">
            <div className="flex justify-between">
              <span>MongoDB</span>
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
              <span>SMTP Email</span>
              <span className={sys.smtp_configured ? 'text-emerald-500 font-medium' : 'text-amber-500 font-medium'}>
                {sys.smtp_configured ? 'Configured' : 'Disabled'}
              </span>
            </div>
            <div className="flex justify-between">
              <span>Users / Chats</span>
              <span className="text-theme font-medium">{sys.total_users ?? 0} / {sys.total_chat_sessions ?? 0}</span>
            </div>
            <div className="flex justify-between">
              <span>Routing Mode</span>
              <span className="font-mono text-theme">{overview?.llm?.routing_mode || '—'}</span>
            </div>
          </div>
        </div>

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

      {/* Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-xl border border-theme bg-theme-soft p-1">
          <button
            onClick={() => setTab('llm')}
            className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium transition-all ${
              tab === 'llm' ? 'bg-primary-600 text-white' : 'text-theme-muted hover:text-theme'
            }`}
          >
            <FiActivity size={15} /> LLM Call Logs ({llmLogs.length})
          </button>
          <button
            onClick={() => setTab('chats')}
            className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium transition-all ${
              tab === 'chats' ? 'bg-primary-600 text-white' : 'text-theme-muted hover:text-theme'
            }`}
          >
            <FiMessageSquare size={15} /> Chat Logs ({chatLogs.length})
          </button>
        </div>

        {tab === 'llm' ? (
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
        ) : (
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
        )}
      </div>

      {/* Table Area */}
      {tab === 'llm' ? (
        <div className="card p-0 overflow-hidden">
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
                  <th className="py-3 px-4">Chars (in/out)</th>
                  <th className="py-3 px-4">Error Detail</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-theme">
                {llmLogs.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="py-10 text-center text-theme-muted">
                      No LLM events recorded yet. Send a chat message or click <strong>Test all providers</strong> above.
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
      ) : (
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
                  <span className="text-theme-muted">{formatTime(c.updated_at)}</span>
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
      )}
    </div>
  )
}
