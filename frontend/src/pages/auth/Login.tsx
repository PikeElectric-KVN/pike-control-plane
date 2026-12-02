import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { z } from 'zod'
import { useMutation } from '@tanstack/react-query'
import { useLocation, useNavigate, useSearchParams, Link } from 'react-router-dom'
import { authApi } from '@/api/auth'
import { useAuthStore } from '@/store/authStore'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { BrandLogo, useBrandThemeClass } from '@/components/layout/BrandLogo'
import { cn } from '@/utils/cn'

// Carries the post-login target across the SSO redirect (the Microsoft bounce
// is a full page navigation, so React Router's location.state is wiped).
// OAuthCallbackPage reads + clears this key after setting the token.
const POST_LOGIN_REDIRECT_KEY = 'pike_post_login_redirect'

/** Pull the post-login redirect target. Prefer the navigation `state.from`
 *  (set by the auth guards in AppShell / PublishedPortal); fall back to the
 *  sessionStorage stash used for SSO; finally `/home`. */
function resolvePostLoginTarget(stateFrom: string | undefined): string {
  if (stateFrom) return stateFrom
  if (typeof window !== 'undefined') {
    const stashed = sessionStorage.getItem(POST_LOGIN_REDIRECT_KEY)
    if (stashed) return stashed
  }
  return '/home'
}

// Microsoft logo SVG (official brand icon)
function MicrosoftIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 21 21" fill="none" xmlns="http://www.w3.org/2000/svg">
      <rect x="1" y="1" width="9" height="9" fill="#F25022"/>
      <rect x="11" y="1" width="9" height="9" fill="#7FBA00"/>
      <rect x="1" y="11" width="9" height="9" fill="#00A4EF"/>
      <rect x="11" y="11" width="9" height="9" fill="#FFB900"/>
    </svg>
  )
}

const schema = z.object({
  email: z.email('Invalid email'),
  password: z.string().min(1, 'Password is required'),
})
type FormData = z.infer<typeof schema>

export function Login() {
  const brandTheme = useBrandThemeClass()
  const navigate = useNavigate()
  const location = useLocation()
  const [searchParams] = useSearchParams()
  const { setToken } = useAuthStore()
  const { register, handleSubmit, formState: { errors } } = useForm<FormData>({
    resolver: zodResolver(schema),
  })

  const ssoError = searchParams.get('sso_error') === '1'
  // Auth guards (AppShell, PublishedPortal) navigate here with
  // `state.from = '/the/original/url'`. Capture it so both the email/password
  // flow and the SSO bounce return the user to where they started.
  const stateFrom = (location.state as { from?: string } | null)?.from

  const handleMicrosoftSSO = () => {
    // SSO is a full-page redirect — React Router state doesn't survive it.
    // Stash the original URL in sessionStorage so OAuthCallbackPage can pick
    // it up after Microsoft sends the user back.
    if (stateFrom) {
      sessionStorage.setItem(POST_LOGIN_REDIRECT_KEY, stateFrom)
    }
    window.location.href = `${import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000/api/v1'}/auth/microsoft/login`
  }

  const mutation = useMutation({
    mutationFn: (data: FormData) =>
      authApi.login('00000000-0000-0000-0000-000000000000', { email: data.email, password: data.password }),
    onSuccess: (res) => {
      setToken(res.access_token)
      const target = resolvePostLoginTarget(stateFrom)
      sessionStorage.removeItem(POST_LOGIN_REDIRECT_KEY)
      navigate(target, { replace: true })
    },
  })

  return (
    <div className={cn(brandTheme, 'min-h-screen flex items-center justify-center bg-background')}>
      <div className="w-full max-w-sm">
        <div className="text-center mb-8">
          <h1 className="mb-3 flex justify-center"><BrandLogo className="h-14" /></h1>
          <p className="text-sm text-muted-foreground">Sign in to your account</p>
        </div>
        <div className="rounded-lg border border-border bg-card p-6 shadow-sm">
          {/* Microsoft SSO */}
          <Button
            type="button"
            variant="outline"
            className="w-full flex items-center gap-2 mb-4"
            onClick={handleMicrosoftSSO}
          >
            <MicrosoftIcon />
            Sign in with Microsoft
          </Button>

          <div className="relative my-4">
            <div className="absolute inset-0 flex items-center">
              <div className="w-full border-t border-border" />
            </div>
            <div className="relative flex justify-center text-xs">
              <span className="bg-card px-2 text-muted-foreground">or continue with email</span>
            </div>
          </div>

          <form onSubmit={handleSubmit((d) => mutation.mutate(d))} className="space-y-4">
            <Input
              label="Email"
              type="email"
              placeholder="you@example.com"
              error={errors.email?.message}
              {...register('email')}
            />
            <Input
              label="Password"
              type="password"
              placeholder="••••••••"
              error={errors.password?.message}
              {...register('password')}
            />
            {(mutation.error || ssoError) && (
              <p className="text-sm text-destructive">
                {ssoError ? 'Microsoft sign-in failed. Please try again.' : 'Invalid credentials. Please try again.'}
              </p>
            )}
            <Button type="submit" className="w-full" isLoading={mutation.isPending}>
              Sign in
            </Button>
          </form>
          <p className="text-center text-sm text-muted-foreground mt-4">
            Don't have an account?{' '}
            <Link to="/register" className="text-primary hover:underline">
              Register
            </Link>
          </p>
        </div>
      </div>
    </div>
  )
}
