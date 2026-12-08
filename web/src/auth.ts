export const TOKEN_KEY = 'finance_agent_token'
export const NAME_KEY = 'finance_agent_username'

/** Reads the role claim of a JWT without verifying it (the server enforces it). */
export function tokenRole(token: string | null): string | null {
  if (!token) return null
  try {
    const payload = token.split('.')[1] ?? ''
    const json = atob(payload.replace(/-/g, '+').replace(/_/g, '/'))
    return (JSON.parse(json) as { role?: string }).role ?? null
  } catch {
    return null
  }
}
