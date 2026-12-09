function defaultApiBase(): string {
  // Allow empty string for same-origin production (Nginx reverse-proxy).
  if (import.meta.env.VITE_API_BASE !== undefined) {
    return import.meta.env.VITE_API_BASE as string
  }
  // Keep page host and API host identical (localhost vs 127.0.0.1) to avoid browser CORS/fetch failures.
  const host = typeof window !== 'undefined' ? window.location.hostname : '127.0.0.1'
  return `http://${host}:8000`
}

export const API_BASE: string = defaultApiBase()

export type Source = Record<string, unknown>

export interface StrategyScreenMatchResearch {
  signal?: { value?: number; reasoning?: string | null } | null
  risk_gate?: {
    allowed?: boolean
    blocked_reasons?: string[]
    caps_applied?: string[]
  } | null
  investment_plan?: { stance?: string; summary?: string } | null
  error?: string | null
  skipped?: boolean
  reason?: string
}

export interface StrategyScreenMatch {
  ticker: string
  hit_dates: string[]
  per_strategy?: Array<{ strategy_version_id: string; notes: unknown }>
  research?: StrategyScreenMatchResearch | null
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
  notes_plan?: {
    source_text?: string
    applied_summaries?: string[]
    narrative?: string[]
    unparsed?: string[]
  } | null
  strategy_direction?: string | null
  strategy_return?: number | null
  buy_hold_direction?: string | null
  buy_hold_return?: number | null
  trade_count?: number | null
  critique_summary?: string | null
  draft_patch_status?: string | null
  eval_set_id?: string | null
  accepted_version_id?: string | null
  eval_job_id?: string | null
  cases_ok?: number | null
  cases_total?: number | null
  old_avg_return?: number | null
  new_avg_return?: number | null
  avg_delta_return?: number | null
  pit_approx?: boolean | null
}

export interface PromotionDraft {
  status?: string
  base_strategy_version_id?: string
  strategy_id?: string
  base_rules_json?: Record<string, unknown>
  proposed_rules_json?: Record<string, unknown>
  diff_summary?: string[]
  rationale?: string
  changelog?: string
  source?: string
  patch_error?: string | null
}

export interface PromotionPayload {
  job_id: string
  attribution: {
    drivers?: Array<{ code?: string; detail?: string }>
    rule_issues?: string[]
    period_notes?: string[]
    relative_to_buy_hold?: {
      strategy_return?: number
      buy_hold_return?: number
      gap?: number
    }
    pit_approx?: boolean
    critique_summary?: string
  } | null
  draft_patch: PromotionDraft | null
  eval_set_id?: string | null
  accepted_version_id?: string | null
  eval_job_id?: string | null
}

export interface PromotionAcceptResult {
  new_version_id: string
  version: number
  eval_job_id: string
  strategy_id: string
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
  category: string
  visibility: string
  created_at: string
  latest_version: StrategyVersion | null
}

export const DEFAULT_STRATEGY_CATEGORY = '默认策略'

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
      if (typeof body.detail === 'string') {
        detail = body.detail
      } else if (body.detail && typeof body.detail === 'object') {
        const d = body.detail as { message?: unknown; unmapped?: unknown }
        if (typeof d.message === 'string') {
          const unmapped = Array.isArray(d.unmapped)
            ? d.unmapped.filter((x): x is string => typeof x === 'string')
            : []
          detail =
            unmapped.length > 0
              ? `${d.message}\n未覆盖：\n- ${unmapped.join('\n- ')}`
              : d.message
        } else {
          detail = JSON.stringify(body.detail)
        }
      } else if (body.detail) {
        detail = JSON.stringify(body.detail)
      }
    } catch {
      /* ignore non-JSON body */
    }
    throw new Error(`${res.status}: ${detail}`)
  }
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

export async function login(username: string, password: string): Promise<string> {
  const data = await request<{ access_token: string }>('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  })
  return data.access_token
}

export async function register(username: string, password: string, inviteCode: string): Promise<void> {
  await request('/auth/register', {
    method: 'POST',
    body: JSON.stringify({ username, password, invite_code: inviteCode }),
  })
}

export interface InviteItem {
  id: string
  code: string
  created_at: string
  used_at: string | null
  used_by: string | null
  revoked_at: string | null
  note: string | null
  status: 'available' | 'used' | 'revoked' | string
}

export interface InviteList {
  month_quota: number
  month_used: number
  month_remaining: number
  items: InviteItem[]
}

export interface AdminInviteItem {
  id: string
  code: string
  created_by: string
  created_by_username: string
  created_at: string
  used_by: string | null
  used_by_username: string | null
  used_at: string | null
  revoked_at: string | null
  note: string | null
  status: string
}

export function listInvites(token: string): Promise<InviteList> {
  return request<InviteList>('/invites', {}, token)
}

export function createInvite(token: string, note?: string): Promise<InviteItem> {
  return request<InviteItem>('/invites', { method: 'POST', body: JSON.stringify({ note: note || null }) }, token)
}

export function revokeInvite(token: string, id: string): Promise<InviteItem> {
  return request<InviteItem>(`/invites/${id}/revoke`, { method: 'POST' }, token)
}

export function adminListInvites(
  token: string,
  limit = 50,
  offset = 0,
): Promise<{ total: number; items: AdminInviteItem[] }> {
  return request(`/admin/invites?limit=${limit}&offset=${offset}`, {}, token)
}

async function fileToAttachment(file: File): Promise<{
  filename: string
  content_type: string
  content_base64: string
}> {
  const buffer = await file.arrayBuffer()
  const bytes = new Uint8Array(buffer)
  let binary = ''
  for (let i = 0; i < bytes.length; i += 1) binary += String.fromCharCode(bytes[i]!)
  return {
    filename: file.name,
    content_type: file.type || 'application/octet-stream',
    content_base64: btoa(binary),
  }
}

export async function createSingleStockJob(
  token: string,
  query: string,
  options?: {
    contextText?: string
    files?: File[]
  },
): Promise<string> {
  const body: Record<string, unknown> = { query }
  const contextText = options?.contextText?.trim()
  if (contextText) body.context_text = contextText
  if (options?.files?.length) {
    body.attachments = await Promise.all(options.files.map((file) => fileToAttachment(file)))
  }
  const data = await request<{ job_id: string }>(
    '/jobs/single-stock',
    { method: 'POST', body: JSON.stringify(body) },
    token,
  )
  return data.job_id
}

export async function createStrategyBacktestJob(
  token: string,
  body: {
    strategyVersionIds: string[]
    ticker: string
    start: string
    end: string
    notes?: string
  },
): Promise<string> {
  const data = await request<{ job_id: string }>(
    '/jobs/strategy-backtest',
    {
      method: 'POST',
      body: JSON.stringify({
        strategy_version_ids: body.strategyVersionIds,
        strategy_version_id: body.strategyVersionIds[0],
        ticker: body.ticker,
        start: body.start,
        end: body.end,
        notes: body.notes?.trim() || null,
      }),
    },
    token,
  )
  return data.job_id
}

export async function getPromotion(token: string, jobId: string): Promise<PromotionPayload> {
  return request<PromotionPayload>(`/jobs/${jobId}/promotion`, undefined, token)
}

export async function patchPromotionDraft(
  token: string,
  jobId: string,
  body: {
    proposedRulesJson: Record<string, unknown>
    changelog?: string
    rationale?: string
  },
): Promise<PromotionPayload> {
  return request<PromotionPayload>(
    `/jobs/${jobId}/promotion/draft`,
    {
      method: 'PATCH',
      body: JSON.stringify({
        proposed_rules_json: body.proposedRulesJson,
        changelog: body.changelog ?? null,
        rationale: body.rationale ?? null,
      }),
    },
    token,
  )
}

export async function rejectPromotion(token: string, jobId: string): Promise<PromotionPayload> {
  return request<PromotionPayload>(
    `/jobs/${jobId}/promotion/reject`,
    { method: 'POST', body: '{}' },
    token,
  )
}

export async function acceptPromotion(token: string, jobId: string): Promise<PromotionAcceptResult> {
  return request<PromotionAcceptResult>(
    `/jobs/${jobId}/promotion/accept`,
    { method: 'POST', body: '{}' },
    token,
  )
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

export function listStrategyCategories(token: string): Promise<{ name: string }[]> {
  return request<{ name: string }[]>('/strategies/categories', {}, token)
}

export function createStrategyCategory(token: string, name: string): Promise<{ name: string }> {
  return request<{ name: string }>(
    '/strategies/categories',
    { method: 'POST', body: JSON.stringify({ name }) },
    token,
  )
}

export function patchStrategy(
  token: string,
  strategyId: string,
  patch: { name?: string; description?: string; category?: string },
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
  stockGroupIds?: string[]
  sampleSize?: number
  notes?: string
  enableResearchDebate?: boolean
  debateTopN?: number
}

export interface StockGroup {
  id: string
  name: string
  description: string
  tickers: string[]
  ticker_count: number
  created_at: string
  updated_at: string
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
        stock_group_ids: input.stockGroupIds,
        sample_size: input.sampleSize,
        notes: input.notes?.trim() || undefined,
        enable_research_debate: Boolean(input.enableResearchDebate),
        debate_top_n: input.debateTopN ?? 5,
      }),
    },
    token,
  )
  return data.job_id
}

export function listStockGroups(token: string): Promise<StockGroup[]> {
  return request<StockGroup[]>('/stock-groups', undefined, token)
}

export function createStockGroup(
  token: string,
  input: { name: string; description?: string; tickers?: string[] },
): Promise<StockGroup> {
  return request<StockGroup>(
    '/stock-groups',
    { method: 'POST', body: JSON.stringify(input) },
    token,
  )
}

export function patchStockGroup(
  token: string,
  groupId: string,
  patch: { name?: string; description?: string; tickers?: string[] },
): Promise<StockGroup> {
  return request<StockGroup>(
    `/stock-groups/${groupId}`,
    { method: 'PATCH', body: JSON.stringify(patch) },
    token,
  )
}

export function addStockGroupTickers(
  token: string,
  groupId: string,
  tickers: string[],
): Promise<StockGroup> {
  return request<StockGroup>(
    `/stock-groups/${groupId}/tickers`,
    { method: 'POST', body: JSON.stringify({ tickers }) },
    token,
  )
}

export function removeStockGroupTickers(
  token: string,
  groupId: string,
  tickers: string[],
): Promise<StockGroup> {
  return request<StockGroup>(
    `/stock-groups/${groupId}/tickers/remove`,
    { method: 'POST', body: JSON.stringify({ tickers }) },
    token,
  )
}

export function deleteStockGroup(token: string, groupId: string): Promise<void> {
  return request<void>(`/stock-groups/${groupId}`, { method: 'DELETE' }, token)
}

export interface LimitUpEntry {
  ticker: string
  name: string
  board_count: number
  display_board: number
  industry: string
  has_note: boolean
}

export interface LimitUpDay {
  date: string
  entries: LimitUpEntry[]
}

export interface LimitUpLadder {
  as_of: string | null
  days: LimitUpDay[]
  max_board: number
  group_id: string | null
  synced_tickers: string[]
}

export interface LimitUpNote {
  trade_date: string
  ticker: string
  board_count: number
  note_text: string
  updated_at?: string | null
}

// No `days` => all stored history (rows are never deleted). Pass `days` only to narrow the view.
export function fetchLimitUpLadder(token: string, days?: number): Promise<LimitUpLadder> {
  const q = days ? `?days=${days}` : ''
  return request<LimitUpLadder>(`/limit-up/ladder${q}`, {}, token)
}

export function refreshLimitUp(token: string, days = 15): Promise<LimitUpLadder> {
  return request<LimitUpLadder>(
    '/limit-up/refresh',
    { method: 'POST', body: JSON.stringify({ days }) },
    token,
  )
}

export function upsertLimitUpNote(
  token: string,
  input: {
    trade_date: string
    ticker: string
    board_count: number
    note_text: string
  },
): Promise<LimitUpNote | null> {
  return request<LimitUpNote | null>(
    '/limit-up/notes',
    { method: 'PUT', body: JSON.stringify(input) },
    token,
  )
}

export function getLimitUpNote(
  token: string,
  tradeDate: string,
  ticker: string,
): Promise<LimitUpNote | null> {
  const q = new URLSearchParams({ trade_date: tradeDate, ticker })
  return request<LimitUpNote | null>(`/limit-up/notes?${q}`, {}, token)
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
  category?: string,
): Promise<{ latest_version_id: string | null }> {
  return request(
    '/strategies',
    {
      method: 'POST',
      body: JSON.stringify({
        name,
        description,
        category: category ?? null,
        rules_json: rulesJson,
        changelog: 'initial',
      }),
    },
    token,
  )
}

export interface AdminUser {
  id: string
  username: string
  role: string
  is_active: boolean
  created_at: string
  strategy_count: number
  job_count: number
  group_count: number
  last_active_at: string | null
}

export interface AdminJob {
  id: string
  owner_user_id: string
  owner_username: string
  job_type: string
  status: string
  created_at: string
  updated_at: string
  error_text: string | null
  summary: {
    query?: string
    strategies?: string[]
    stock_groups?: string[]
    start?: string
    end?: string
    universe?: string | null
    ticker?: string
    ticker_count?: number
    match_count?: number | null
    scanned?: number | null
  }
}

export interface ActivityLogItem {
  id: string
  user_id: string | null
  username: string
  method: string
  path: string
  status_code: number
  label: string
  detail: Record<string, unknown> | null
  summary: string | null
  feature: string | null
  created_at: string
}

export interface Page<T> {
  total: number
  items: T[]
}

export function adminListUsers(token: string): Promise<AdminUser[]> {
  return request<AdminUser[]>('/admin/users', {}, token)
}

export function adminListJobs(
  token: string,
  opts: { userId?: string; jobType?: string; limit?: number; offset?: number },
): Promise<Page<AdminJob>> {
  const q = new URLSearchParams()
  if (opts.userId) q.set('user_id', opts.userId)
  if (opts.jobType) q.set('job_type', opts.jobType)
  q.set('limit', String(opts.limit ?? 50))
  q.set('offset', String(opts.offset ?? 0))
  return request<Page<AdminJob>>(`/admin/jobs?${q}`, {}, token)
}

export function adminListActivity(
  token: string,
  opts: { userId?: string; q?: string; limit?: number; offset?: number },
): Promise<Page<ActivityLogItem>> {
  const q = new URLSearchParams()
  if (opts.userId) q.set('user_id', opts.userId)
  if (opts.q) q.set('q', opts.q)
  q.set('limit', String(opts.limit ?? 50))
  q.set('offset', String(opts.offset ?? 0))
  return request<Page<ActivityLogItem>>(`/admin/activity?${q}`, {}, token)
}

export function adminUserStrategies(token: string, userId: string): Promise<StrategyListItem[]> {
  return request<StrategyListItem[]>(`/admin/users/${userId}/strategies`, {}, token)
}

export function adminUserStockGroups(token: string, userId: string): Promise<StockGroup[]> {
  return request<StockGroup[]>(`/admin/users/${userId}/stock-groups`, {}, token)
}

export interface RecentActivity {
  id: string
  label: string
  summary: string
  created_at: string
  job: { id: string; job_type: string; status: string; error_text: string | null } | null
}

export function fetchRecentActivity(token: string, limit = 20): Promise<RecentActivity[]> {
  return request<RecentActivity[]>(`/activity/recent?limit=${limit}`, {}, token)
}

export interface AdminCountItem {
  name: string
  count: number
}

export interface AdminLlmSummary {
  today_cost_usd: number
  period_cost_usd: number
  balance_total: number | null
  balance_currency: string | null
  low_balance: boolean
}

export interface AdminOverview {
  days: number
  user_count: number
  active_today: number
  active_7d: number
  strategy_count: number
  group_count: number
  job_count: number
  op_count: number
  daily: Array<{ date: string; ops: number; active_users: number }>
  features: AdminCountItem[]
  job_types: AdminCountItem[]
  job_status: AdminCountItem[]
  top_users: Array<{ user_id: string; username: string; ops: number }>
  llm_summary?: AdminLlmSummary | null
}

export interface AdminLlmDailyPoint {
  date: string
  cost_usd: number
  calls: number
  prompt_tokens: number
  completion_tokens: number
}

export interface AdminLlmBucket {
  name: string
  cost_usd: number
  calls: number
  prompt_tokens: number
  completion_tokens: number
}

export interface AdminLlmCost {
  days: number
  currency: string
  today_cost_usd: number
  period_cost_usd: number
  today_prompt_tokens: number
  today_completion_tokens: number
  period_prompt_tokens: number
  period_completion_tokens: number
  period_calls: number
  daily: AdminLlmDailyPoint[]
  by_model: AdminLlmBucket[]
  by_feature: AdminLlmBucket[]
  by_user: Array<{ user_id: string; username: string; cost_usd: number; calls: number }>
  pricing_note: string
}

export interface AdminLlmBalanceSnapshot {
  id: string
  provider: string
  currency: string
  total_balance: number
  granted_balance: number
  topped_up_balance: number
  is_available: boolean
  created_at: string
}

export interface AdminLlmBalance {
  latest: AdminLlmBalanceSnapshot | null
  low_balance: boolean
  alert_threshold_usd: number
  history: AdminLlmBalanceSnapshot[]
}

export interface AdminUserStats {
  user_id: string
  username: string
  is_active: boolean
  created_at: string
  last_active_at: string | null
  strategy_count: number
  group_count: number
  job_count: number
  ops_total: number
  ops_range: number
  login_count: number
  active_days: number
  daily: number[]
  features: AdminCountItem[]
}

export interface AdminUserStatsPage {
  days: number
  dates: string[]
  items: AdminUserStats[]
}

export interface AdminUserStrategies {
  user_id: string
  username: string
  created_at: string
  is_active: boolean
  screen_job_count: number
  last_screen_at: string | null
  strategies: StrategyListItem[]
}

export function adminOverview(token: string, days: number): Promise<AdminOverview> {
  return request<AdminOverview>(`/admin/stats/overview?days=${days}`, {}, token)
}

export function adminUserStats(token: string, days: number): Promise<AdminUserStatsPage> {
  return request<AdminUserStatsPage>(`/admin/stats/users?days=${days}`, {}, token)
}

export function adminStrategiesByUser(token: string): Promise<AdminUserStrategies[]> {
  return request<AdminUserStrategies[]>('/admin/strategies', {}, token)
}

export function adminLlmCost(token: string, days: number): Promise<AdminLlmCost> {
  return request<AdminLlmCost>(`/admin/stats/llm-cost?days=${days}`, {}, token)
}

export function adminLlmBalance(token: string, days = 7): Promise<AdminLlmBalance> {
  return request<AdminLlmBalance>(`/admin/stats/llm-balance?days=${days}`, {}, token)
}

export function adminLlmBalanceRefresh(token: string): Promise<AdminLlmBalanceSnapshot> {
  return request<AdminLlmBalanceSnapshot>('/admin/stats/llm-balance/refresh', { method: 'POST' }, token)
}
