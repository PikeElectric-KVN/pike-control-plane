import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { z } from 'zod'
import { useMutation } from '@tanstack/react-query'
import { useNavigate, Link } from 'react-router-dom'
import { authApi } from '@/api/auth'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { BrandLogo, useBrandThemeClass } from '@/components/layout/BrandLogo'
import { cn } from '@/utils/cn'

const DEFAULT_ORG_ID = '00000000-0000-0000-0000-000000000000'

const schema = z.object({
  full_name: z.string().min(2, 'Full name is required'),
  email: z.email('Invalid email'),
  password: z.string().min(8, 'Password must be at least 8 characters'),
})
type FormData = z.infer<typeof schema>

export function Register() {
  const brandTheme = useBrandThemeClass()
  const navigate = useNavigate()
  const { register, handleSubmit, formState: { errors } } = useForm<FormData>({
    resolver: zodResolver(schema),
  })

  const mutation = useMutation({
    mutationFn: (data: FormData) =>
      authApi.register(DEFAULT_ORG_ID, {
        email: data.email,
        password: data.password,
        full_name: data.full_name,
      }),
    onSuccess: () => {
      navigate('/login')
    },
  })

  return (
    <div className={cn(brandTheme, 'min-h-screen flex items-center justify-center bg-background')}>
      <div className="w-full max-w-sm">
        <div className="text-center mb-8">
          <h1 className="mb-3 flex justify-center"><BrandLogo className="h-14" /></h1>
          <p className="text-sm text-muted-foreground">Create your account</p>
        </div>
        <div className="rounded-lg border border-border bg-card p-6 shadow-sm">
          <form onSubmit={handleSubmit((d) => mutation.mutate(d))} className="space-y-4">
            <Input
              label="Full Name"
              placeholder="Jane Smith"
              error={errors.full_name?.message}
              {...register('full_name')}
            />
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
            {mutation.error && (
              <p className="text-sm text-destructive">Registration failed. Please try again.</p>
            )}
            <Button type="submit" className="w-full" isLoading={mutation.isPending}>
              Create account
            </Button>
          </form>
          <p className="text-center text-sm text-muted-foreground mt-4">
            Already have an account?{' '}
            <Link to="/login" className="text-primary hover:underline">
              Sign in
            </Link>
          </p>
        </div>
      </div>
    </div>
  )
}
