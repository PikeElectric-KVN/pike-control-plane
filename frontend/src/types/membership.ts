export interface AppMembership {
  id: string
  app_id: string
  user_id: string
  role_id: string
  role_name: string
  user_email: string
  user_full_name: string
  portal_only: boolean
  is_org_admin: boolean
  created_at: string
}

export interface AppInvite {
  id: string
  app_id: string
  email: string
  role_id: string
  role_name: string
  token: string
  status: 'pending' | 'accepted' | 'expired'
  expires_at: string
  created_at: string
}
