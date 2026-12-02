import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import type { User } from '@/types'

interface AuthState {
  token: string | null
  user: User | null
  orgId: string | null
  setToken: (token: string) => void
  setUser: (user: User) => void
  setOrgId: (orgId: string) => void
  logout: () => void
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      token: null,
      user: null,
      orgId: null,
      setToken: (token) => {
        localStorage.setItem('pike_token', token)
        set({ token })
      },
      setUser: (user) => set({ user }),
      setOrgId: (orgId) => set({ orgId }),
      logout: () => {
        localStorage.removeItem('pike_token')
        set({ token: null, user: null, orgId: null })
      },
    }),
    {
      name: 'pike-auth',
      partialize: (s) => ({ token: s.token, orgId: s.orgId }),
    },
  ),
)
