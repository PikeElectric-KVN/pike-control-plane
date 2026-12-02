import { useEffect } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useAuthStore } from '@/store/authStore'
import { useBrandThemeClass } from '@/components/layout/BrandLogo'
import { cn } from '@/utils/cn'

// Mirror of the constant in Login.tsx — declared here rather than imported so
// the auth page module doesn't depend on the login form's internals.
const POST_LOGIN_REDIRECT_KEY = 'pike_post_login_redirect'

export function OAuthCallbackPage() {
  const brandTheme = useBrandThemeClass()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const { setToken } = useAuthStore()

  useEffect(() => {
    const token = params.get('token')

    if (!token) {
      navigate('/login?sso_error=1', { replace: true })
      return
    }

    setToken(token)
    // Return the user to the URL they were on before they hit /login (e.g. a
    // /published/... portal link). Login.tsx writes this key just before the
    // Microsoft redirect; if it's missing the user came straight to SSO and
    // there's nowhere specific to send them, so fall back to /home.
    const target = sessionStorage.getItem(POST_LOGIN_REDIRECT_KEY) || '/home'
    sessionStorage.removeItem(POST_LOGIN_REDIRECT_KEY)
    navigate(target, { replace: true })
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className={cn(brandTheme, 'min-h-screen flex items-center justify-center bg-background')}>
      <div className="flex flex-col items-center gap-3">
        <div className="h-7 w-7 border-2 border-primary border-t-transparent rounded-full animate-spin" />
        <p className="text-sm text-muted-foreground">Signing you in…</p>
      </div>
    </div>
  )
}
