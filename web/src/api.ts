export const API_BASE: string = import.meta.env.VITE_API_BASE ?? 'http://localhost:8000'

export type Source = Record<string, unknown>

export interface JobStatus {
  id: string
  job_type: string
  status: string
  error_text: string | null
  result_summary: Record<string, unknown> | null
}

export interface Report {
  job_id: string
  report_markdown: string
  sources: Source[]
}

async function request<T>(path: string, init: RequestInit = {}, token?: string): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (token) headers.Authorization = `Bearer ${token}`
  const res = await fetch(`${API_BASE}${path}`, { ...init, headers: { ...headers, ...(init.headers as object) } })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      if (typeof body.detail === 'string') detail = body.detail
      else if (body.detail) detail = JSON.stringify(body.detail)
    } catch {
      /* ignore non-JSON body */
    }
    throw new Error(`${res.status}: ${detail}`)
  }
  return (await res.json()) as T
}

export async function login(email: string, password: string): Promise<string> {
  const data = await request<{ access_token: string }>('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ email, password }),
  })
  return data.access_token
}

export async function register(email: string, password: string): Promise<void> {
  await request('/auth/register', { method: 'POST', body: JSON.stringify({ email, password }) })
}

export async function createJob(token: string, query: string): Promise<string> {
  const data = await request<{ job_id: string }>(
    '/jobs/single-stock',
    { method: 'POST', body: JSON.stringify({ query }) },
    token,
  )
  return data.job_id
}

export function getJob(token: string, jobId: string): Promise<JobStatus> {
  return request<JobStatus>(`/jobs/${jobId}`, {}, token)
}

export function getReport(token: string, jobId: string): Promise<Report> {
  return request<Report>(`/jobs/${jobId}/report`, {}, token)
}
