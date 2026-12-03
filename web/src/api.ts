export const API_BASE: string = import.meta.env.VITE_API_BASE ?? 'http://localhost:8000'

export type Source = Record<string, unknown>

export interface StrategyScreenMatch {
  ticker: string
  hit_dates: string[]
  per_strategy?: Array<{ strategy_version_id: string; notes: unknown }>
}

export interface JobResultSummary {
  ticker?: string | null
  as_of?: string | null
  source_count?: number
  universe?: string | null
  universe_note?: string | null
  sampled_tickers?: string[] | null
  matches?: StrategyScreenMatch[]
  match_count?: number
  scanned?: number | null
  progress?: { done: number; total: number } | null
}

export interface JobStatus {
  id: string
  job_type: string
  status: string
  error_text: string | null
  result_summary: JobResultSummary | null
}

export interface Report {
  job_id: string
  report_markdown: string
  sources: Source[]
}

export interface StrategyVersion {
  id: string
  strategy_id: string
  version: number
  rules_json: Record<string, unknown>
  changelog: string
  created_at: string
}

export interface StrategyListItem {
  id: string
  name: string
  description: string
  visibility: string
  created_at: string
  latest_version: StrategyVersion | null
}

export interface StrategyDraft {
  name: string | null
  rules_json: Record<string, unknown>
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
  if (res.status === 204) return undefined as T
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

export async function createSingleStockJob(
  token: string,
  query: string,
  strategyVersionIds?: string[],
): Promise<string> {
  const body: Record<string, unknown> = { query }
  if (strategyVersionIds) body.strategy_version_ids = strategyVersionIds
  const data = await request<{ job_id: string }>(
    '/jobs/single-stock',
    { method: 'POST', body: JSON.stringify(body) },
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

export function listStrategies(token: string): Promise<StrategyListItem[]> {
  return request<StrategyListItem[]>('/strategies', {}, token)
}

export function patchStrategy(
  token: string,
  strategyId: string,
  patch: { name?: string; description?: string },
): Promise<StrategyListItem> {
  return request<StrategyListItem>(
    `/strategies/${strategyId}`,
    { method: 'PATCH', body: JSON.stringify(patch) },
    token,
  )
}

export function deleteStrategy(token: string, strategyId: string): Promise<void> {
  return request<void>(`/strategies/${strategyId}`, { method: 'DELETE' }, token)
}

export function createStrategyVersion(
  token: string,
  strategyId: string,
  rulesJson: Record<string, unknown>,
  changelog?: string,
): Promise<StrategyVersion> {
  return request<StrategyVersion>(
    `/strategies/${strategyId}/versions`,
    {
      method: 'POST',
      body: JSON.stringify({ rules_json: rulesJson, changelog: changelog || null }),
    },
    token,
  )
}

export interface StrategyScreenJobInput {
  strategyVersionIds: string[]
  start: string
  end: string
  universe?: 'connect_sample' | 'custom' | 'all_a'
  tickers?: string[]
  sampleSize?: number
}

export async function createStrategyScreenJob(token: string, input: StrategyScreenJobInput): Promise<string> {
  const data = await request<{ job_id: string }>(
    '/jobs/strategy-screen',
    {
      method: 'POST',
      body: JSON.stringify({
        strategy_version_ids: input.strategyVersionIds,
        start: input.start,
        end: input.end,
        universe: input.universe,
        tickers: input.tickers,
        sample_size: input.sampleSize,
      }),
    },
    token,
  )
  return data.job_id
}

export function draftStrategy(token: string, text: string, name?: string): Promise<StrategyDraft> {
  return request<StrategyDraft>(
    '/strategies/draft',
    { method: 'POST', body: JSON.stringify({ text, name: name || null }) },
    token,
  )
}

export async function createStrategy(
  token: string,
  name: string,
  rulesJson: Record<string, unknown>,
  description = '',
): Promise<{ latest_version_id: string | null }> {
  return request(
    '/strategies',
    {
      method: 'POST',
      body: JSON.stringify({ name, description, rules_json: rulesJson, changelog: 'initial' }),
    },
    token,
  )
}
