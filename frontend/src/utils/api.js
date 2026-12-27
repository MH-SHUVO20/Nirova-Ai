import axios from 'axios'
import toast from 'react-hot-toast'

// Same-origin '/api' by default (vite dev proxy, nginx, monolith image).
// Set VITE_API_URL at build time for split hosting (e.g. Cloudflare Pages
// frontend + Cloud Run backend) so the browser calls the backend origin.
const API_ORIGIN = (import.meta.env.VITE_API_URL || '').replace(/\/+$/, '')
const BASE_URL = API_ORIGIN ? `${API_ORIGIN}/api` : '/api'
const isAuthEndpoint = (url = '') => {
  return typeof url === 'string' && (url.startsWith('/auth/') || url.startsWith('/admin/'))
}

const api = axios.create({
  baseURL: BASE_URL,
  timeout: 10000,
  withCredentials: true,
})

const extractErrorMessage = (error) => {
  const detail = error?.response?.data?.detail
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0]
    return first?.msg || first?.message || 'Invalid request data.'
  }
  if (typeof detail === 'string' && detail.trim()) {
    return detail
  }
  return null
}

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

api.interceptors.request.use((config) => {
  return config
})

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const config = error.config || {}
    const status = error.response?.status
    const method = (config.method || '').toLowerCase()

    // Auto-retry idempotent startup requests so pages don't appear empty
    // when backend is warming/reloading. Skip ECONNABORTED retry for LLM summary.
    const isHealthSummary = typeof config.url === 'string' && config.url.startsWith('/health/summary')
    const shouldRetry =
      method === 'get' &&
      !isAuthEndpoint(config.url) &&
      !(isHealthSummary && error.code === 'ECONNABORTED') &&
      (error.code === 'ECONNABORTED' || !error.response || [502, 503, 504].includes(status))

    if (shouldRetry) {
      config.__retryCount = config.__retryCount || 0
      if (config.__retryCount < 2) {
        config.__retryCount += 1
        await wait(500 * config.__retryCount)
        return api(config)
      }
    }

    if (error.config?.silent) {
      return Promise.reject(error)
    }

    const isAuth = isAuthEndpoint(error.config?.url)

    // Auth screens handle their own errors; avoid duplicate global toasts.
    if (isAuth) {
      return Promise.reject(error)
    }

    if (status === 401) {
      localStorage.removeItem('nirovaai_user')
      window.location.href = '/login'
    } else if (status === 500) {
      toast.error('A server error occurred. Please try again later.')
    } else if (error.code === 'ECONNABORTED') {
      toast.error('Request timed out. AI analysis may take longer; please try again.')
    } else {
      const message = extractErrorMessage(error)
      if (message) {
        toast.error(message)
      } else {
        toast.error('An unexpected error occurred.')
      }
    }
    return Promise.reject(error)
  }
)

export { extractErrorMessage }

export const authAPI = {
  register: (data) => api.post('/auth/register', data),
  login:    (data) => api.post('/auth/login', data),
  getMe:    ()     => api.get('/auth/me'),
  health:   ()     => api.get('/auth/health'),
  logout:   ()     => api.post('/auth/logout'),
  logoutCleanup: () => api.post('/chat/logout-cleanup'),
  forgotPassword: (data) => api.post('/auth/forgot-password', data),
  verifyResetCode: (data) => api.post('/auth/verify-reset-code', data),
  resetPassword: (data) => api.post('/auth/reset-password', data),
}

export const symptomsAPI = {
  log:     (data) => api.post('/symptoms/log', data, { timeout: 60000 }),
  predict: (data) => api.post('/symptoms/predict', data, { timeout: 60000 }),
  predictDengue: (data) => api.post('/symptoms/predict-dengue', data, { timeout: 60000 }),
  history: (limit = 30) => api.get(`/symptoms/history?limit=${limit}`),
  latest:  () => api.get('/symptoms/latest'),
  getExcludedDiseases: () => api.get('/symptoms/excluded-diseases', { silent: true }),
  addExcludedDisease: (disease) => api.post('/symptoms/excluded-diseases', { disease }),
  removeExcludedDisease: (disease) => api.delete(`/symptoms/excluded-diseases/${encodeURIComponent(disease)}`),
}

export const chatAPI = {
  ask: (data) => api.post('/chat/ask', data, { timeout: 60000 }),
  history: (limit = 10, agent_mode = 'chat') =>
    api.get(`/chat/history?limit=${limit}&agent_mode=${encodeURIComponent(agent_mode)}`),
  contextPreview: (agentMode = 'general') => api.get(
    `/chat/context-preview?agent_mode=${encodeURIComponent(agentMode)}`,
    { silent: true }
  ),
}

export const healthAPI = {
  timeline: (days = 30) => api.get(`/health/timeline?days=${days}`),
  alerts:   () => api.get('/health/alerts'),
  summary:  () => api.get('/health/summary', { timeout: 60000 }),
  resolveAlert: (id) => api.patch(`/health/alerts/${id}/resolve`),
}

export const visionAPI = {
  analyzeSkin: (file) => {
    const form = new FormData()
    form.append('file', file)
    return api.post('/vision/skin', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000
    })
  },
  analyzeLab: (file) => {
    const form = new FormData()
    form.append('file', file)
    return api.post('/vision/lab-report', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000
    })
  },
  analyzePrescription: (file) => {
    const form = new FormData()
    form.append('file', file)
    return api.post('/vision/prescription', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000
    })
  },
}

export const createChatSocket = () => {
  let wsUrl = BASE_URL
  if (wsUrl.startsWith('/')) {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    wsUrl = `${protocol}//${window.location.host}${wsUrl}`
  } else {
    wsUrl = wsUrl.replace(/^http/, 'ws')
  }
  return new WebSocket(`${wsUrl}/chat/ws`)
}

export const adminAPI = {
  login: (data) => api.post('/admin/login', data),
  logout: () => api.post('/admin/logout'),
  me: () => api.get('/admin/me'),
  overview: () => api.get('/admin/overview'),
  users: ({ q = '', status = 'all', limit = 50, skip = 0 } = {}) =>
    api.get(`/admin/users?q=${encodeURIComponent(q)}&status=${encodeURIComponent(status)}&limit=${limit}&skip=${skip}`),
  userDetail: (id) => api.get(`/admin/users/${encodeURIComponent(id)}`),
  setUserStatus: (id, is_disabled) => api.patch(`/admin/users/${encodeURIComponent(id)}/status`, { is_disabled }),
  deleteUser: (id) => api.delete(`/admin/users/${encodeURIComponent(id)}`),
  llmLogs: ({ provider = 'all', status = 'all', limit = 100 } = {}) =>
    api.get(`/admin/llm-logs?provider=${encodeURIComponent(provider)}&status=${encodeURIComponent(status)}&limit=${limit}`),
  clearLlmLogs: () => api.delete('/admin/llm-logs'),
  chatLogs: ({ q = '', agentMode = 'all', limit = 50 } = {}) =>
    api.get(`/admin/chat-logs?q=${encodeURIComponent(q)}&agent_mode=${encodeURIComponent(agentMode)}&limit=${limit}`),
  deleteChat: (sessionId) => api.delete(`/admin/chat-logs/${encodeURIComponent(sessionId)}`),
  auditLogs: (limit = 50) => api.get(`/admin/audit-logs?limit=${limit}`),
  knowledge: () => api.get('/admin/knowledge'),
  uploadKnowledge: (file, source, category) => {
    const form = new FormData()
    form.append('file', file)
    form.append('source', source || '')
    form.append('category', category || 'guideline')
    return api.post('/admin/knowledge/upload', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    })
  },
  addKnowledgeText: (data) => api.post('/admin/knowledge/text', data),
  deleteKnowledge: (source) => api.delete(`/admin/knowledge?source=${encodeURIComponent(source)}`),
  resetProviders: () => api.post('/admin/providers/reset'),
  testProviders: () => api.post('/admin/providers/test', {}, { timeout: 60000 }),
}

export default api
