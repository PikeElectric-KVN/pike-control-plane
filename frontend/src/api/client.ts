import axios from 'axios'
import { useAppStore } from '../store/appStore'

export const apiClient = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL ?? '/api/v1',
  headers: { 'Content-Type': 'application/json' },
})

apiClient.interceptors.request.use((config) => {
  const token = localStorage.getItem('pike_token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  // Tables are visible to every app in the org, but /tables/{id}/... routes
  // carry no app in their path — so tell the backend which app this request is
  // being made from. It resolves permissions, field restrictions and saved
  // views against that app instead of whichever app happens to own the table.
  // The backend ignores the header unless the app is in the table's org and the
  // user is a member, and falls back to the owner when it's absent or stale.
  // On the org-level Tables / DB Designer screens there is no current app, so
  // they name the app whose role grants table access (`actingAppId`).
  const { currentApp, actingAppId } = useAppStore.getState()
  const appId = currentApp?.id ?? actingAppId
  if (appId) {
    config.headers['X-Pike-App-Id'] = appId
  }
  return config
})

apiClient.interceptors.response.use(
  (res) => res,
  (err) => {
    if (err.response?.status === 401 && !err.config?.url?.includes('/auth/')) {
      localStorage.removeItem('pike_token')
      // Offline-safe: redirecting to /login while offline causes a loop (the
      // login page can't reach the backend). Instead notify the published
      // portal, which shows a "session expired" banner without navigating.
      if (typeof navigator !== 'undefined' && navigator.onLine === false) {
        window.dispatchEvent(new CustomEvent('pike:auth-expired'))
      } else {
        // Preserve where the user was (e.g. a /published/... portal link) so
        // login can send them back instead of dumping them on /home. Mirrors
        // the sessionStorage key Login.tsx / OAuthCallbackPage read.
        try {
          const here = window.location.pathname + window.location.search
          if (here && here !== '/login') {
            sessionStorage.setItem('pike_post_login_redirect', here)
          }
        } catch { /* sessionStorage may be unavailable; fall through */ }
        window.location.href = '/login'
      }
    }
    // Unwrap backend error message so callers see the real reason
    const backendError = err.response?.data?.error
    const backendMessage = backendError?.message ?? err.response?.data?.detail
    if (backendMessage) {
      err.message = backendMessage
    }
    if (backendError?.field_errors) {
      err.fieldErrors = backendError.field_errors as Record<string, string>
    }
    return Promise.reject(err)
  },
)

export interface PaginatedResponse<T> {
  items: T[]
  total: number
  page: number
  page_size: number
  pages: number
}
