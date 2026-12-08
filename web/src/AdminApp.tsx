import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  adminListActivity,
  adminListInvites,
  adminListJobs,
  adminLlmBalance,
  adminLlmBalanceRefresh,
  adminLlmCost,
  adminOverview,
  adminStrategiesByUser,
  adminUserStats,
  adminUserStockGroups,
  adminUserStrategies,
} from './api'
import type {
  ActivityLogItem,
  AdminCountItem,
  AdminInviteItem,
  AdminJob,
  AdminLlmBalance,
  AdminLlmCost,
  AdminOverview,
  AdminUserStats,
  AdminUserStatsPage,
  AdminUserStrategies,
  StockGroup,
  StrategyListItem,
} from './api'
import JobResult, { JOB_TYPE_LABEL, STATUS_LABEL } from './JobResult'
import './admin.css'

type Module = 'overview' | 'users' | 'screen' | 'cost' | 'invites' | 'logs'

const NAV: { id: Module; label: string; hint: string; icon: string }[] = [
  { id: 'overview', label: '数据总览', hint: '平台活跃与功能使用', icon: '◧' },
  { id: 'users', label: '用户活跃', hint: '每位用户的活跃与操作', icon: '◉' },
  { id: 'screen', label: '策略选股', hint: '各用户名下的策略', icon: '◈' },
  { id: 'cost', label: 'API 开支', hint: 'DeepSeek 费用与余额', icon: '◇' },
  { id: 'invites', label: '邀请记录', hint: '全部邀请码与使用情况', icon: '◎' },
  { id: 'logs', label: '操作日志', hint: '全部操作明细', icon: '≡' },
]

const INVITE_STATUS_LABEL: Record<string, string> = {
  available: '未使用',
  used: '已使用',
  revoked: '已作废',
}

function fmtUsd(n: number | null | undefined): string {
  if (n == null || Number.isNaN(n)) return '—'
  return `$${n.toFixed(n >= 1 ? 2 : 4)}`
}

const FEATURE_COLOR: Record<string, string> = {
  我的策略: '#3b82f6',
  单标分析: '#8b5cf6',
  策略选股: '#f59e0b',
  策略回溯: '#ec4899',
  股票组: '#14b8a6',
  涨停聚焦: '#ef4444',
  查看报告: '#64748b',
}
const featureColor = (name: string) => FEATURE_COLOR[name] ?? '#94a3b8'

const RANGES = [7, 14, 30]
const PAGE = 30

function fmtTime(iso: string | null): string {
  if (!iso) return '—'
  return new Date(iso).toLocaleString('zh-CN', { hour12: false })
}

function fmtRel(iso: string | null): string {
  if (!iso) return '从未活跃'
  const diff = Date.now() - new Date(iso).getTime()
  const min = Math.floor(diff / 60000)
  if (min < 1) return '刚刚'
  if (min < 60) return `${min} 分钟前`
  const hour = Math.floor(min / 60)
  if (hour < 24) return `${hour} 小时前`
  const day = Math.floor(hour / 24)
  if (day < 30) return `${day} 天前`
  return fmtTime(iso).slice(0, 10)
}

function activityLevel(iso: string | null): 'online' | 'recent' | 'idle' | 'never' {
  if (!iso) return 'never'
  const hours = (Date.now() - new Date(iso).getTime()) / 3600000
  if (hours < 24) return 'online'
  if (hours < 24 * 7) return 'recent'
  return 'idle'
}

const LEVEL_TEXT = { online: '今日活跃', recent: '本周活跃', idle: '沉默', never: '未活跃' }

function shortDate(iso: string): string {
  return iso.slice(5)
}

// ---------------------------------------------------------------- small charts

function KpiCard({ label, value, sub }: { label: string; value: number | string; sub?: string }) {
  return (
    <div className="ad-kpi">
      <span className="ad-kpi-label">{label}</span>
      <strong className="ad-kpi-value">{value}</strong>
      {sub && <span className="ad-kpi-sub">{sub}</span>}
    </div>
  )
}

/** Daily operations (bars) with the number of active users (line). */
function TrendChart({ points }: { points: AdminOverview['daily'] }) {
  const W = 720
  const H = 220
  const pad = { l: 34, r: 16, t: 14, b: 28 }
  const iw = W - pad.l - pad.r
  const ih = H - pad.t - pad.b
  const maxOps = Math.max(4, ...points.map((p) => p.ops))
  const maxUsers = Math.max(2, ...points.map((p) => p.active_users))
  const step = iw / points.length
  const barW = Math.min(28, step * 0.58)
  const x = (i: number) => pad.l + step * i + step / 2
  const yOps = (v: number) => pad.t + ih - (v / maxOps) * ih
  const yUsers = (v: number) => pad.t + ih - (v / maxUsers) * ih
  const ticks = [0, 0.5, 1].map((t) => Math.round(maxOps * t))
  const labelEvery = points.length > 20 ? 4 : points.length > 10 ? 2 : 1
  const line = points.map((p, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${yUsers(p.active_users).toFixed(1)}`).join(' ')
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="ad-chart" role="img" aria-label="每日操作数与活跃用户数">
      {ticks.map((t) => (
        <g key={t}>
          <line x1={pad.l} x2={W - pad.r} y1={yOps(t)} y2={yOps(t)} className="ad-grid" />
          <text x={pad.l - 6} y={yOps(t) + 4} textAnchor="end" className="ad-axis">
            {t}
          </text>
        </g>
      ))}
      {points.map((p, i) => (
        <g key={p.date}>
          <rect
            x={x(i) - barW / 2}
            y={yOps(p.ops)}
            width={barW}
            height={Math.max(p.ops > 0 ? 2 : 0, pad.t + ih - yOps(p.ops))}
            rx={3}
            className="ad-bar"
          >
            <title>{`${p.date}\n操作 ${p.ops} 次 · 活跃用户 ${p.active_users} 人`}</title>
          </rect>
          {i % labelEvery === 0 && (
            <text x={x(i)} y={H - 8} textAnchor="middle" className="ad-axis">
              {shortDate(p.date)}
            </text>
          )}
        </g>
      ))}
      <path d={line} className="ad-line" fill="none" />
      {points.map((p, i) => (
        <circle key={p.date} cx={x(i)} cy={yUsers(p.active_users)} r={3.2} className="ad-dot">
          <title>{`${p.date} 活跃用户 ${p.active_users} 人`}</title>
        </circle>
      ))}
    </svg>
  )
}

function HBars({ items, empty }: { items: AdminCountItem[]; empty: string }) {
  if (items.length === 0) return <p className="ad-muted">{empty}</p>
  const max = Math.max(...items.map((i) => i.count), 1)
  const total = items.reduce((n, i) => n + i.count, 0)
  return (
    <ul className="ad-hbars">
      {items.map((i) => (
        <li key={i.name}>
          <span className="ad-hbar-name">{i.name}</span>
          <span className="ad-hbar-track">
            <span
              className="ad-hbar-fill"
              style={{ width: `${(i.count / max) * 100}%`, background: featureColor(i.name) }}
            />
          </span>
          <span className="ad-hbar-num">
            {i.count}
            <em>{Math.round((i.count / total) * 100)}%</em>
          </span>
        </li>
      ))}
    </ul>
  )
}

function Sparkline({ values, dates }: { values: number[]; dates: string[] }) {
  const W = 220
  const H = 44
  const max = Math.max(1, ...values)
  const step = W / values.length
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="ad-spark" role="img" aria-label="每日操作趋势">
      {values.map((v, i) => {
        const h = v === 0 ? 2 : Math.max(4, (v / max) * (H - 6))
        return (
          <rect
            key={dates[i] ?? i}
            x={i * step + 1.5}
            y={H - h}
            width={Math.max(2, step - 3)}
            height={h}
            rx={2}
            className={v === 0 ? 'ad-spark-zero' : 'ad-spark-bar'}
          >
            <title>{`${dates[i] ?? ''}：${v} 次操作`}</title>
          </rect>
        )
      })}
    </svg>
  )
}

function FeatureStack({ items }: { items: AdminCountItem[] }) {
  if (items.length === 0) return <p className="ad-muted">近期没有使用任何功能</p>
  const total = items.reduce((n, i) => n + i.count, 0)
  return (
    <div>
      <div className="ad-stack">
        {items.map((i) => (
          <span
            key={i.name}
            className="ad-stack-seg"
            style={{ flex: i.count, background: featureColor(i.name) }}
            title={`${i.name}：${i.count} 次`}
          />
        ))}
      </div>
      <div className="ad-legend">
        {items.map((i) => (
          <span key={i.name} className="ad-legend-item">
            <i style={{ background: featureColor(i.name) }} />
            {i.name} <b>{i.count}</b>
            <em>{Math.round((i.count / total) * 100)}%</em>
          </span>
        ))}
      </div>
    </div>
  )
}

function FeatureTag({ name }: { name: string | null }) {
  if (!name) return null
  return (
    <span className="ad-tag" style={{ borderColor: featureColor(name), color: featureColor(name) }}>
      {name}
    </span>
  )
}

function JobModal({ token, jobId, onClose }: { token: string; jobId: string; onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  return (
    <div className="ad-modal-backdrop" onClick={onClose}>
      <div className="ad-modal" role="dialog" aria-label="任务结果" onClick={(e) => e.stopPropagation()}>
        <div className="ad-modal-head">
          <h3>任务结果</h3>
          <button type="button" className="ad-btn ad-btn-ghost" onClick={onClose}>
            关闭
          </button>
        </div>
        <div className="ad-modal-body">
          <JobResult token={token} jobId={jobId} />
        </div>
      </div>
    </div>
  )
}

function RangePicker({ days, onChange }: { days: number; onChange: (d: number) => void }) {
  return (
    <div className="ad-seg" role="group" aria-label="统计时间范围">
      {RANGES.map((d) => (
        <button
          key={d}
          type="button"
          className={d === days ? 'on' : ''}
          aria-pressed={d === days}
          onClick={() => onChange(d)}
        >
          近 {d} 天
        </button>
      ))}
    </div>
  )
}

// ---------------------------------------------------------------- 数据总览

function OverviewModule({ token, days, onDays }: { token: string; days: number; onDays: (d: number) => void }) {
  const [data, setData] = useState<AdminOverview | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let cancelled = false
    adminOverview(token, days)
      .then((d) => {
        if (!cancelled) {
          setData(d)
          setError('')
        }
      })
      .catch((e: Error) => !cancelled && setError(e.message))
    return () => {
      cancelled = true
    }
  }, [token, days])

  if (error) return <p className="ad-error">{error}</p>
  if (!data) return <p className="ad-muted">加载中…</p>
  const statusItems = data.job_status.map((s) => ({ name: STATUS_LABEL[s.name] ?? s.name, count: s.count }))
  const typeItems = data.job_types.map((s) => ({ name: JOB_TYPE_LABEL[s.name] ?? s.name, count: s.count }))
  const totalOps = data.daily.reduce((n, p) => n + p.ops, 0)
  return (
    <>
      <div className="ad-head">
        <div>
          <h2>数据总览</h2>
          <p className="ad-muted">普通用户的整体活跃情况（不含管理员账号）。</p>
        </div>
        <RangePicker days={days} onChange={onDays} />
      </div>
      {data.llm_summary?.low_balance && (
        <div className="ad-alert" role="alert">
          DeepSeek 余额不足（低于告警阈值或账户不可用），请及时充值。
        </div>
      )}
      <div className="ad-kpis">
        <KpiCard label="注册用户" value={data.user_count} />
        <KpiCard label="今日活跃" value={data.active_today} sub="今天有过操作" />
        <KpiCard label="近 7 日活跃" value={data.active_7d} sub="最近 7 天有过操作" />
        <KpiCard label="策略总数" value={data.strategy_count} />
        <KpiCard label="股票组" value={data.group_count} />
        <KpiCard label="任务总数" value={data.job_count} sub="分析 / 选股 / 回溯" />
        <KpiCard label="累计操作" value={data.op_count} sub={`近 ${data.days} 天 ${totalOps} 次`} />
        <KpiCard
          label="今日 API 费用"
          value={fmtUsd(data.llm_summary?.today_cost_usd ?? 0)}
          sub="估算 · USD"
        />
        <KpiCard
          label={`近 ${data.days} 日 API 费用`}
          value={fmtUsd(data.llm_summary?.period_cost_usd ?? 0)}
          sub="估算 · USD"
        />
        <KpiCard
          label="DeepSeek 余额"
          value={
            data.llm_summary?.balance_total == null
              ? '—'
              : `${data.llm_summary.balance_currency === 'CNY' ? '¥' : '$'}${data.llm_summary.balance_total.toFixed(2)}`
          }
          sub={data.llm_summary?.low_balance ? '余额偏低' : '最近快照'}
        />
      </div>
      <div className="ad-grid-2">
        <section className="ad-card ad-span-2">
          <div className="ad-card-head">
            <h3>每日操作与活跃用户</h3>
            <span className="ad-chart-legend">
              <i className="ad-swatch-bar" /> 操作次数 <i className="ad-swatch-line" /> 活跃用户数
            </span>
          </div>
          <TrendChart points={data.daily} />
        </section>
        <section className="ad-card">
          <h3>功能使用占比</h3>
          <p className="ad-muted">近 {data.days} 天各功能被使用的次数</p>
          <HBars items={data.features} empty="近期还没有用户使用功能" />
        </section>
        <section className="ad-card">
          <h3>最活跃用户</h3>
          <p className="ad-muted">近 {data.days} 天操作次数排行</p>
          {data.top_users.length === 0 ? (
            <p className="ad-muted">暂无数据</p>
          ) : (
            <ol className="ad-rank">
              {data.top_users.map((u, i) => (
                <li key={u.user_id}>
                  <span className="ad-rank-no">{i + 1}</span>
                  <span className="ad-rank-name">{u.username}</span>
                  <span className="ad-rank-num">{u.ops} 次</span>
                </li>
              ))}
            </ol>
          )}
        </section>
        <section className="ad-card">
          <h3>任务类型</h3>
          <HBars items={typeItems} empty="暂无任务" />
        </section>
        <section className="ad-card">
          <h3>任务状态</h3>
          <HBars items={statusItems} empty="暂无任务" />
        </section>
      </div>
    </>
  )
}

// ---------------------------------------------------------------- 用户活跃

function UserOpsTimeline({ token, user, onOpenJob }: { token: string; user: AdminUserStats; onOpenJob: (id: string) => void }) {
  const [logs, setLogs] = useState<ActivityLogItem[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const load = useCallback(
    async (append: boolean, offset: number) => {
      setLoading(true)
      try {
        const page = await adminListActivity(token, { userId: user.user_id, limit: PAGE, offset })
        setTotal(page.total)
        setLogs((prev) => (append ? [...prev, ...page.items] : page.items))
        setError('')
      } catch (e) {
        setError((e as Error).message)
      } finally {
        setLoading(false)
      }
    },
    [token, user.user_id],
  )

  useEffect(() => {
    void load(false, 0)
  }, [load])

  return (
    <div className="ad-timeline-wrap">
      <div className="ad-card-head">
        <h4>操作记录（共 {total} 条，新→旧）</h4>
        <button type="button" className="ad-btn ad-btn-ghost" onClick={() => void load(false, 0)}>
          刷新
        </button>
      </div>
      {error && <p className="ad-error">{error}</p>}
      {logs.length === 0 && !loading && <p className="ad-muted">暂无操作记录</p>}
      <ol className="ad-timeline">
        {logs.map((l) => {
          const jobId = typeof l.detail?.job_id === 'string' ? (l.detail.job_id as string) : null
          const failed = l.status_code >= 400
          return (
            <li key={l.id} className={failed ? 'failed' : ''}>
              <span className="ad-tl-dot" style={{ background: failed ? '#dc2626' : featureColor(l.feature ?? '') }} />
              <div className="ad-tl-body">
                <div className="ad-tl-line">
                  <strong>{l.label}</strong>
                  <FeatureTag name={l.feature} />
                  {failed && <span className="ad-tag ad-tag-bad">失败 {l.status_code}</span>}
                  <time>{fmtTime(l.created_at)}</time>
                </div>
                {l.summary && <p className="ad-tl-summary">{l.summary}</p>}
                {jobId && (
                  <button type="button" className="ad-link" onClick={() => onOpenJob(jobId)}>
                    查看任务结果 →
                  </button>
                )}
              </div>
            </li>
          )
        })}
      </ol>
      {logs.length < total && (
        <button type="button" className="ad-btn" disabled={loading} onClick={() => void load(true, logs.length)}>
          加载更多
        </button>
      )}
    </div>
  )
}

const TICKER_PREVIEW = 120

function GroupCard({ g }: { g: StockGroup }) {
  const [all, setAll] = useState(false)
  const shown = all ? g.tickers : g.tickers.slice(0, TICKER_PREVIEW)
  return (
    <div className="ad-strategy ad-group">
      <div className="ad-strategy-top">
        <strong>{g.name}</strong>
        <span className="ad-tag ad-tag-soft">{g.ticker_count} 只</span>
      </div>
      {g.description && <p className="ad-muted">{g.description}</p>}
      {g.tickers.length === 0 ? (
        <p className="ad-muted">组内暂无股票</p>
      ) : (
        <div className="ad-chips">
          {shown.map((t) => (
            <span key={t} className="ad-chip">
              {t}
            </span>
          ))}
          {g.tickers.length > TICKER_PREVIEW && (
            <button type="button" className="ad-link" onClick={() => setAll(!all)}>
              {all ? '收起' : `显示全部 ${g.tickers.length} 只`}
            </button>
          )}
        </div>
      )}
      <small className="ad-muted">更新于 {fmtTime(g.updated_at)}</small>
    </div>
  )
}

/** A user's strategies and stock groups, loaded on demand from the admin API. */
function UserHoldings({ token, user }: { token: string; user: AdminUserStats }) {
  const [strategies, setStrategies] = useState<StrategyListItem[] | null>(null)
  const [groups, setGroups] = useState<StockGroup[] | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let cancelled = false
    Promise.all([adminUserStrategies(token, user.user_id), adminUserStockGroups(token, user.user_id)])
      .then(([s, g]) => {
        if (cancelled) return
        setStrategies(s)
        setGroups(g)
      })
      .catch((e: Error) => !cancelled && setError(e.message))
    return () => {
      cancelled = true
    }
  }, [token, user.user_id])

  if (error) return <p className="ad-error ad-holdings">{error}</p>
  if (!strategies || !groups) return <p className="ad-muted ad-holdings">加载中…</p>

  const byCategory = new Map<string, StrategyListItem[]>()
  for (const s of strategies) byCategory.set(s.category, [...(byCategory.get(s.category) ?? []), s])

  return (
    <div className="ad-holdings">
      <section>
        <h4 className="ad-holdings-title">
          策略 <span>{strategies.length}</span>
        </h4>
        {strategies.length === 0 ? (
          <p className="ad-muted">该用户还没有创建策略</p>
        ) : (
          [...byCategory.entries()].map(([category, list]) => (
            <div key={category} className="ad-category">
              <h5>
                {category}
                <span>{list.length}</span>
              </h5>
              <div className="ad-strategy-grid">
                {list.map((s) => (
                  <StrategyCard key={s.id} s={s} />
                ))}
              </div>
            </div>
          ))
        )}
      </section>
      <section>
        <h4 className="ad-holdings-title">
          股票组 <span>{groups.length}</span>
        </h4>
        {groups.length === 0 ? (
          <p className="ad-muted">该用户还没有股票组</p>
        ) : (
          <div className="ad-strategy-grid">
            {groups.map((g) => (
              <GroupCard key={g.id} g={g} />
            ))}
          </div>
        )}
      </section>
    </div>
  )
}

function UsersModule({
  token,
  days,
  onDays,
  onOpenJob,
}: {
  token: string
  days: number
  onDays: (d: number) => void
  onOpenJob: (id: string) => void
}) {
  const [page, setPage] = useState<AdminUserStatsPage | null>(null)
  const [error, setError] = useState('')
  const [open, setOpen] = useState<string | null>(null)
  const [openHold, setOpenHold] = useState<string | null>(null)
  const [keyword, setKeyword] = useState('')
  const [shown, setShown] = useState(20)

  useEffect(() => {
    let cancelled = false
    adminUserStats(token, days)
      .then((p) => {
        if (!cancelled) {
          setPage(p)
          setError('')
        }
      })
      .catch((e: Error) => !cancelled && setError(e.message))
    return () => {
      cancelled = true
    }
  }, [token, days])

  const items = useMemo(() => {
    const k = keyword.trim().toLowerCase()
    return (page?.items ?? []).filter((u) => !k || u.username.toLowerCase().includes(k))
  }, [page, keyword])

  if (error) return <p className="ad-error">{error}</p>
  if (!page) return <p className="ad-muted">加载中…</p>
  return (
    <>
      <div className="ad-head">
        <div>
          <h2>用户活跃</h2>
          <p className="ad-muted">每位用户的活跃趋势、使用过的功能和完整操作记录；按近 {days} 天操作次数排序。</p>
        </div>
        <RangePicker days={days} onChange={onDays} />
      </div>
      <div className="ad-toolbar">
        <input
          className="ad-input"
          placeholder="搜索用户名"
          value={keyword}
          onChange={(e) => {
            setKeyword(e.target.value)
            setShown(20)
          }}
        />
        <span className="ad-muted">共 {items.length} 位用户</span>
      </div>
      {items.length === 0 && <p className="ad-muted">没有匹配的用户</p>}
      <div className="ad-user-list">
        {items.slice(0, shown).map((u) => {
          const level = activityLevel(u.last_active_at)
          const expanded = open === u.user_id
          const holdingsOpen = openHold === u.user_id
          return (
            <article key={u.user_id} className={`ad-card ad-user${expanded || holdingsOpen ? ' open' : ''}`}>
              <header className="ad-user-head">
                <div className="ad-avatar">{u.username.slice(0, 1).toUpperCase()}</div>
                <div className="ad-user-id">
                  <strong>{u.username}</strong>
                  <span className={`ad-level ad-level-${level}`}>{LEVEL_TEXT[level]}</span>
                  {!u.is_active && <span className="ad-tag ad-tag-bad">已停用</span>}
                  <small>
                    最近活动 {fmtRel(u.last_active_at)} · 注册于 {fmtTime(u.created_at).slice(0, 10)}
                  </small>
                </div>
                <div className="ad-user-actions">
                  <button
                    type="button"
                    className="ad-btn"
                    aria-expanded={holdingsOpen}
                    onClick={() => setOpenHold(holdingsOpen ? null : u.user_id)}
                  >
                    {holdingsOpen ? '收起策略与股票组' : '策略与股票组'}
                  </button>
                  <button
                    type="button"
                    className="ad-btn"
                    aria-expanded={expanded}
                    onClick={() => setOpen(expanded ? null : u.user_id)}
                  >
                    {expanded ? '收起操作记录' : '查看操作记录'}
                  </button>
                </div>
              </header>
              <div className="ad-user-body">
                <div className="ad-user-metrics">
                  <div>
                    <b>{u.ops_range}</b>
                    <span>近 {days} 天操作</span>
                  </div>
                  <div>
                    <b>{u.active_days}</b>
                    <span>活跃天数</span>
                  </div>
                  <div>
                    <b>{u.login_count}</b>
                    <span>登录次数</span>
                  </div>
                  <button
                    type="button"
                    className={`ad-metric-btn${holdingsOpen ? ' on' : ''}`}
                    onClick={() => setOpenHold(holdingsOpen ? null : u.user_id)}
                    aria-expanded={holdingsOpen}
                  >
                    <b>{u.strategy_count}</b>
                    <span>策略 ›</span>
                  </button>
                  <button
                    type="button"
                    className={`ad-metric-btn${holdingsOpen ? ' on' : ''}`}
                    onClick={() => setOpenHold(holdingsOpen ? null : u.user_id)}
                    aria-expanded={holdingsOpen}
                  >
                    <b>{u.group_count}</b>
                    <span>股票组 ›</span>
                  </button>
                  <div>
                    <b>{u.job_count}</b>
                    <span>任务</span>
                  </div>
                </div>
                <div className="ad-user-trend">
                  <span className="ad-label">每日操作（{shortDate(page.dates[0] ?? '')} ~ {shortDate(page.dates[page.dates.length - 1] ?? '')}）</span>
                  <Sparkline values={u.daily} dates={page.dates} />
                </div>
                <div className="ad-user-features">
                  <span className="ad-label">使用过的功能</span>
                  <FeatureStack items={u.features} />
                </div>
              </div>
              {holdingsOpen && <UserHoldings token={token} user={u} />}
              {expanded && <UserOpsTimeline token={token} user={u} onOpenJob={onOpenJob} />}
            </article>
          )
        })}
      </div>
      {items.length > shown && (
        <button type="button" className="ad-btn ad-more" onClick={() => setShown(shown + 20)}>
          显示更多（还有 {items.length - shown} 位）
        </button>
      )}
    </>
  )
}

// ---------------------------------------------------------------- 策略选股

function rulesLines(rules: Record<string, unknown> | undefined): string[] {
  if (!rules) return ['（无最新版本规则）']
  const clauses = (v: unknown) =>
    Array.isArray(v)
      ? v
          .map((c) => {
            const clause = c as Record<string, unknown>
            const params = JSON.stringify(clause.params ?? {})
            return `${String(clause.when ?? '')}${params === '{}' ? '' : ` ${params}`}`
          })
          .join('；')
      : ''
  const risk = rules.risk && typeof rules.risk === 'object' ? (rules.risk as Record<string, unknown>) : {}
  return [
    `入场：${clauses(rules.entry) || '（无）'}`,
    `出场：${clauses(rules.exit) || '（无）'}`,
    `风控：止损 ${String(risk.stop_loss_pct ?? '无')} · 止盈 ${String(risk.take_profit_pct ?? '无')} · 仓位 ${String(risk.max_position_pct ?? '无')}`,
  ]
}

function StrategyCard({ s }: { s: StrategyListItem }) {
  const source =
    s.latest_version && typeof s.latest_version.rules_json.source_text === 'string'
      ? (s.latest_version.rules_json.source_text as string)
      : ''
  return (
    <div className="ad-strategy">
      <div className="ad-strategy-top">
        <strong>{s.name}</strong>
        <span className="ad-tag">{s.category}</span>
        {s.latest_version && <span className="ad-tag ad-tag-soft">v{s.latest_version.version}</span>}
      </div>
      {s.description && <p className="ad-muted">{s.description}</p>}
      <details>
        <summary>规则与原文</summary>
        {source && <p className="ad-source">{source}</p>}
        <pre className="ad-rules">{rulesLines(s.latest_version?.rules_json).join('\n')}</pre>
        <small className="ad-muted">创建于 {fmtTime(s.created_at)}</small>
      </details>
    </div>
  )
}

function jobLine(job: AdminJob): string {
  const s = job.summary
  const strategies = (s.strategies ?? []).join('、') || '—'
  const universe =
    s.universe === 'custom'
      ? `自定义${(s.stock_groups ?? []).length ? `（组：${(s.stock_groups ?? []).join('、')}）` : ''}${s.ticker_count ? ` ${s.ticker_count} 只` : ''}`
      : s.universe === 'all_a'
        ? '全 A 股'
        : '沪深股通随机样本'
  const result =
    job.status === 'succeeded' && s.match_count != null
      ? ` · 扫描 ${s.scanned ?? '?'} 只，命中 ${s.match_count} 只`
      : ''
  return `${strategies} · ${s.start ?? ''} ~ ${s.end ?? ''} · ${universe}${result}`
}

function UserScreens({ token, userId, onOpenJob }: { token: string; userId: string; onOpenJob: (id: string) => void }) {
  const [jobs, setJobs] = useState<AdminJob[] | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let cancelled = false
    adminListJobs(token, { userId, jobType: 'strategy_screen', limit: 20 })
      .then((p) => !cancelled && setJobs(p.items))
      .catch((e: Error) => !cancelled && setError(e.message))
    return () => {
      cancelled = true
    }
  }, [token, userId])
  if (error) return <p className="ad-error">{error}</p>
  if (!jobs) return <p className="ad-muted">加载中…</p>
  if (jobs.length === 0) return <p className="ad-muted">还没有运行过选股</p>
  return (
    <ul className="ad-screen-list">
      {jobs.map((j) => (
        <li key={j.id}>
          <div>
            <span className={`ad-status ad-status-${j.status}`}>{STATUS_LABEL[j.status] ?? j.status}</span>
            <time>{fmtTime(j.created_at)}</time>
          </div>
          <p>{jobLine(j)}</p>
          <button type="button" className="ad-link" onClick={() => onOpenJob(j.id)}>
            查看选股结果 →
          </button>
        </li>
      ))}
    </ul>
  )
}

function ScreenModule({ token, onOpenJob }: { token: string; onOpenJob: (id: string) => void }) {
  const [users, setUsers] = useState<AdminUserStrategies[] | null>(null)
  const [error, setError] = useState('')
  const [keyword, setKeyword] = useState('')
  const [collapsed, setCollapsed] = useState<string[]>([])
  const [showScreens, setShowScreens] = useState<string[]>([])
  const [shown, setShown] = useState(20)
  const [onlyWith, setOnlyWith] = useState(false)

  useEffect(() => {
    let cancelled = false
    adminStrategiesByUser(token)
      .then((u) => !cancelled && setUsers(u))
      .catch((e: Error) => !cancelled && setError(e.message))
    return () => {
      cancelled = true
    }
  }, [token])

  const filtered = useMemo(() => {
    const k = keyword.trim().toLowerCase()
    return (users ?? [])
      .filter((u) => !onlyWith || u.strategies.length > 0)
      .sort(
        (a, b) =>
          b.strategies.length - a.strategies.length ||
          b.screen_job_count - a.screen_job_count ||
          a.created_at.localeCompare(b.created_at),
      )
      .map((u) => {
        if (!k) return u
        const userHit = u.username.toLowerCase().includes(k)
        const strategies = userHit
          ? u.strategies
          : u.strategies.filter((s) => `${s.name} ${s.category} ${s.description}`.toLowerCase().includes(k))
        return strategies.length || userHit ? { ...u, strategies } : null
      })
      .filter((u): u is AdminUserStrategies => u !== null)
  }, [users, keyword, onlyWith])

  const toggle = (list: string[], id: string) => (list.includes(id) ? list.filter((x) => x !== id) : [...list, id])

  if (error) return <p className="ad-error">{error}</p>
  if (!users) return <p className="ad-muted">加载中…</p>
  const totalStrategies = users.reduce((n, u) => n + u.strategies.length, 0)
  return (
    <>
      <div className="ad-head">
        <div>
          <h2>策略选股</h2>
          <p className="ad-muted">
            所有用户的策略，按用户归类；展开可看每个用户的选股记录与结果。共 {users.length} 位用户、{totalStrategies} 条策略。
          </p>
        </div>
      </div>
      <div className="ad-toolbar">
        <input
          className="ad-input"
          placeholder="搜索用户或策略名"
          value={keyword}
          onChange={(e) => {
            setKeyword(e.target.value)
            setShown(20)
          }}
        />
        <label className="ad-check">
          <input type="checkbox" checked={onlyWith} onChange={(e) => setOnlyWith(e.target.checked)} />
          只看有策略的用户
        </label>
      </div>
      {filtered.length === 0 && <p className="ad-muted">没有匹配的内容</p>}
      <div className="ad-user-list">
        {filtered.slice(0, shown).map((u) => {
          const isCollapsed = collapsed.includes(u.user_id)
          const byCategory = new Map<string, StrategyListItem[]>()
          for (const s of u.strategies) {
            byCategory.set(s.category, [...(byCategory.get(s.category) ?? []), s])
          }
          return (
            <section key={u.user_id} className="ad-card ad-owner">
              <header className="ad-user-head">
                <div className="ad-avatar">{u.username.slice(0, 1).toUpperCase()}</div>
                <div className="ad-user-id">
                  <strong>{u.username}</strong>
                  {!u.is_active && <span className="ad-tag ad-tag-bad">已停用</span>}
                  <small>
                    {u.strategies.length} 条策略 · 选股 {u.screen_job_count} 次
                    {u.last_screen_at ? ` · 最近选股 ${fmtRel(u.last_screen_at)}` : ''}
                  </small>
                </div>
                <button
                  type="button"
                  className="ad-btn ad-btn-ghost"
                  aria-expanded={!isCollapsed}
                  onClick={() => setCollapsed(toggle(collapsed, u.user_id))}
                >
                  {isCollapsed ? '展开' : '收起'}
                </button>
              </header>
              {!isCollapsed && (
                <div className="ad-owner-body">
                  {u.strategies.length === 0 ? (
                    <p className="ad-muted">该用户还没有创建策略</p>
                  ) : (
                    [...byCategory.entries()].map(([category, list]) => (
                      <div key={category} className="ad-category">
                        <h4>
                          {category}
                          <span>{list.length}</span>
                        </h4>
                        <div className="ad-strategy-grid">
                          {list.map((s) => (
                            <StrategyCard key={s.id} s={s} />
                          ))}
                        </div>
                      </div>
                    ))
                  )}
                  <div className="ad-screens">
                    <button
                      type="button"
                      className="ad-btn"
                      onClick={() => setShowScreens(toggle(showScreens, u.user_id))}
                    >
                      {showScreens.includes(u.user_id) ? '收起选股记录' : `选股记录（${u.screen_job_count}）`}
                    </button>
                    {showScreens.includes(u.user_id) && (
                      <UserScreens token={token} userId={u.user_id} onOpenJob={onOpenJob} />
                    )}
                  </div>
                </div>
              )}
            </section>
          )
        })}
      </div>
      {filtered.length > shown && (
        <button type="button" className="ad-btn ad-more" onClick={() => setShown(shown + 20)}>
          显示更多（还有 {filtered.length - shown} 位）
        </button>
      )}
    </>
  )
}

// ---------------------------------------------------------------- API 开支

function CostBars({
  items,
}: {
  items: Array<{ name: string; cost_usd: number; calls: number }>
}) {
  if (items.length === 0) return <p className="ad-muted">暂无数据</p>
  const max = Math.max(...items.map((i) => i.cost_usd), 0.0001)
  return (
    <ul className="ad-hbars">
      {items.map((it) => (
        <li key={it.name}>
          <div className="ad-hbar-meta">
            <span>{it.name}</span>
            <span>
              {fmtUsd(it.cost_usd)} · {it.calls} 次
            </span>
          </div>
          <div className="ad-hbar-track">
            <div className="ad-hbar-fill" style={{ width: `${(it.cost_usd / max) * 100}%` }} />
          </div>
        </li>
      ))}
    </ul>
  )
}

function CostTrend({ points }: { points: AdminLlmCost['daily'] }) {
  const w = 640
  const h = 160
  const pad = 24
  const max = Math.max(...points.map((p) => p.cost_usd), 0.0001)
  const step = points.length > 1 ? (w - pad * 2) / (points.length - 1) : 0
  const coords = points.map((p, i) => {
    const x = pad + i * step
    const y = h - pad - (p.cost_usd / max) * (h - pad * 2)
    return `${x},${y}`
  })
  return (
    <svg className="ad-trend" viewBox={`0 0 ${w} ${h}`} role="img" aria-label="每日 API 费用">
      <polyline fill="none" stroke="currentColor" strokeWidth="2" points={coords.join(' ')} />
      {points.map((p, i) => (
        <circle key={p.date} cx={pad + i * step} cy={h - pad - (p.cost_usd / max) * (h - pad * 2)} r="3" />
      ))}
    </svg>
  )
}

function CostModule({ token, days, onDays }: { token: string; days: number; onDays: (d: number) => void }) {
  const [cost, setCost] = useState<AdminLlmCost | null>(null)
  const [balance, setBalance] = useState<AdminLlmBalance | null>(null)
  const [error, setError] = useState('')
  const [refreshing, setRefreshing] = useState(false)

  const load = useCallback(async () => {
    const [c, b] = await Promise.all([adminLlmCost(token, days), adminLlmBalance(token, days)])
    setCost(c)
    setBalance(b)
    setError('')
  }, [token, days])

  useEffect(() => {
    let cancelled = false
    load().catch((e: Error) => !cancelled && setError(e.message))
    return () => {
      cancelled = true
    }
  }, [load])

  const onRefresh = async () => {
    setRefreshing(true)
    try {
      await adminLlmBalanceRefresh(token)
      await load()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setRefreshing(false)
    }
  }

  if (error && !cost) return <p className="ad-error">{error}</p>
  if (!cost || !balance) return <p className="ad-muted">加载中…</p>

  const bal = balance.latest
  return (
    <>
      <div className="ad-head">
        <div>
          <h2>API 开支</h2>
          <p className="ad-muted">DeepSeek 调用费用估算与账户余额监测。</p>
        </div>
        <div className="ad-head-actions">
          <RangePicker days={days} onChange={onDays} />
          <button type="button" className="ad-btn" onClick={onRefresh} disabled={refreshing}>
            {refreshing ? '刷新中…' : '刷新余额'}
          </button>
        </div>
      </div>
      {(balance.low_balance || error) && (
        <div className="ad-alert" role="alert">
          {balance.low_balance
            ? `DeepSeek 余额不足（阈值 ${fmtUsd(balance.alert_threshold_usd)} 或账户不可用），请及时充值。`
            : error}
        </div>
      )}
      <div className="ad-kpis">
        <KpiCard label="今日费用" value={fmtUsd(cost.today_cost_usd)} sub="估算 · USD" />
        <KpiCard label={`近 ${cost.days} 日费用`} value={fmtUsd(cost.period_cost_usd)} sub="估算 · USD" />
        <KpiCard label="期间调用" value={cost.period_calls} sub={`输入 ${cost.period_prompt_tokens} · 输出 ${cost.period_completion_tokens}`} />
        <KpiCard
          label="当前余额"
          value={bal ? `${bal.currency === 'CNY' ? '¥' : '$'}${bal.total_balance.toFixed(2)}` : '—'}
          sub={bal ? `更新于 ${fmtTime(bal.created_at)}` : '尚无快照，可点刷新'}
        />
      </div>
      <div className="ad-grid-2">
        <section className="ad-card ad-span-2">
          <div className="ad-card-head">
            <h3>每日费用</h3>
            <span className="ad-muted">USD</span>
          </div>
          <CostTrend points={cost.daily} />
        </section>
        <section className="ad-card">
          <h3>按模型</h3>
          <CostBars items={cost.by_model} />
        </section>
        <section className="ad-card">
          <h3>按功能</h3>
          <CostBars items={cost.by_feature} />
        </section>
        <section className="ad-card ad-span-2">
          <h3>按用户（Top 20）</h3>
          {cost.by_user.length === 0 ? (
            <p className="ad-muted">暂无数据</p>
          ) : (
            <table className="ad-table">
              <thead>
                <tr>
                  <th>用户</th>
                  <th>费用</th>
                  <th>调用</th>
                </tr>
              </thead>
              <tbody>
                {cost.by_user.map((u) => (
                  <tr key={u.user_id}>
                    <td>{u.username}</td>
                    <td>{fmtUsd(u.cost_usd)}</td>
                    <td>{u.calls}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      </div>
      <p className="ad-muted ad-footnote">{cost.pricing_note}</p>
    </>
  )
}

// ---------------------------------------------------------------- 邀请记录

function InvitesModule({ token }: { token: string }) {
  const [items, setItems] = useState<AdminInviteItem[]>([])
  const [total, setTotal] = useState(0)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const load = useCallback(
    async (append: boolean) => {
      setLoading(true)
      try {
        const page = await adminListInvites(token, PAGE, append ? items.length : 0)
        setTotal(page.total)
        setItems((prev) => (append ? [...prev, ...page.items] : page.items))
        setError('')
      } catch (e) {
        setError((e as Error).message)
      } finally {
        setLoading(false)
      }
    },
    [token, items.length],
  )

  useEffect(() => {
    void load(false)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token])

  return (
    <>
      <div className="ad-head">
        <div>
          <h2>邀请记录</h2>
          <p className="ad-muted">全站邀请码：谁生成、谁使用、是否作废。</p>
        </div>
      </div>
      {error && <p className="ad-error">{error}</p>}
      <section className="ad-card">
        <table className="ad-table">
          <thead>
            <tr>
              <th>邀请码</th>
              <th>状态</th>
              <th>生成者</th>
              <th>使用者</th>
              <th>生成时间</th>
              <th>备注</th>
            </tr>
          </thead>
          <tbody>
            {items.map((it) => (
              <tr key={it.id}>
                <td>
                  <code>{it.code}</code>
                </td>
                <td>{INVITE_STATUS_LABEL[it.status] ?? it.status}</td>
                <td>{it.created_by_username}</td>
                <td>{it.used_by_username ?? '—'}</td>
                <td>{fmtTime(it.created_at)}</td>
                <td>{it.note ?? '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {items.length === 0 && !loading && <p className="ad-muted">暂无邀请码</p>}
        {items.length < total && (
          <button type="button" className="ad-btn" disabled={loading} onClick={() => void load(true)}>
            {loading ? '加载中…' : '显示更多'}
          </button>
        )}
      </section>
    </>
  )
}

// ---------------------------------------------------------------- 操作日志

function LogsModule({ token, onOpenJob }: { token: string; onOpenJob: (id: string) => void }) {
  const [users, setUsers] = useState<AdminUserStats[]>([])
  const [userId, setUserId] = useState('')
  const [keyword, setKeyword] = useState('')
  const [logs, setLogs] = useState<ActivityLogItem[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    adminUserStats(token, 7)
      .then((p) => setUsers(p.items))
      .catch(() => undefined)
  }, [token])

  const load = useCallback(
    async (append: boolean, offset: number) => {
      setLoading(true)
      try {
        const page = await adminListActivity(token, {
          userId: userId || undefined,
          q: keyword.trim() || undefined,
          limit: 50,
          offset,
        })
        setTotal(page.total)
        setLogs((prev) => (append ? [...prev, ...page.items] : page.items))
        setError('')
      } catch (e) {
        setError((e as Error).message)
      } finally {
        setLoading(false)
      }
    },
    [token, userId, keyword],
  )

  useEffect(() => {
    void load(false, 0)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, userId])

  return (
    <>
      <div className="ad-head">
        <div>
          <h2>操作日志</h2>
          <p className="ad-muted">全部用户的登录、增删改与任务提交明细（密码不会被记录）。共 {total} 条。</p>
        </div>
      </div>
      <div className="ad-toolbar">
        <select className="ad-input" value={userId} onChange={(e) => setUserId(e.target.value)}>
          <option value="">全部用户</option>
          {users.map((u) => (
            <option key={u.user_id} value={u.user_id}>
              {u.username}
            </option>
          ))}
        </select>
        <input
          className="ad-input"
          placeholder="关键词：选股、删除、登录…"
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && void load(false, 0)}
        />
        <button type="button" className="ad-btn" onClick={() => void load(false, 0)}>
          查询
        </button>
      </div>
      {error && <p className="ad-error">{error}</p>}
      <div className="ad-card ad-table-card">
        <table className="ad-table">
          <thead>
            <tr>
              <th>时间</th>
              <th>用户</th>
              <th>操作</th>
              <th>内容</th>
              <th>结果</th>
            </tr>
          </thead>
          <tbody>
            {logs.map((l) => {
              const jobId = typeof l.detail?.job_id === 'string' ? (l.detail.job_id as string) : null
              return (
                <tr key={l.id}>
                  <td className="ad-nowrap">{fmtTime(l.created_at)}</td>
                  <td>{l.username}</td>
                  <td>
                    <strong>{l.label}</strong> <FeatureTag name={l.feature} />
                  </td>
                  <td className="ad-wrap">
                    {l.summary ?? <span className="ad-muted">{`${l.method} ${l.path}`}</span>}
                    {jobId && (
                      <button type="button" className="ad-link" onClick={() => onOpenJob(jobId)}>
                        查看任务 →
                      </button>
                    )}
                  </td>
                  <td>
                    <span className={`ad-status ${l.status_code < 400 ? 'ad-status-succeeded' : 'ad-status-failed'}`}>
                      {l.status_code}
                    </span>
                  </td>
                </tr>
              )
            })}
            {logs.length === 0 && !loading && (
              <tr>
                <td colSpan={5} className="ad-muted">
                  暂无记录
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {logs.length < total && (
        <button type="button" className="ad-btn" disabled={loading} onClick={() => void load(true, logs.length)}>
          加载更多
        </button>
      )}
    </>
  )
}

// ---------------------------------------------------------------- shell

export default function AdminApp({ token, username, onLogout }: { token: string; username: string; onLogout: () => void }) {
  const [module, setModule] = useState<Module>('overview')
  const [days, setDays] = useState(14)
  const [jobId, setJobId] = useState<string | null>(null)
  const closeJob = useCallback(() => setJobId(null), [])

  return (
    <div className="ad-shell">
      <aside className="ad-side">
        <div className="ad-brand">
          <span className="ad-brand-mark">F</span>
          <div>
            <strong>Finance Agent</strong>
            <small>管理后台</small>
          </div>
        </div>
        <nav className="ad-nav" aria-label="管理模块">
          {NAV.map((n) => (
            <button
              key={n.id}
              type="button"
              className={module === n.id ? 'on' : ''}
              aria-current={module === n.id ? 'page' : undefined}
              onClick={() => setModule(n.id)}
            >
              <span className="ad-nav-icon" aria-hidden="true">
                {n.icon}
              </span>
              <span>
                <b>{n.label}</b>
                <small>{n.hint}</small>
              </span>
            </button>
          ))}
        </nav>
        <div className="ad-side-foot">
          <span className="ad-me">
            <i /> {username || '管理员'}
          </span>
          <button type="button" className="ad-btn ad-btn-ghost ad-btn-side" onClick={onLogout}>
            退出登录
          </button>
        </div>
      </aside>
      <main className="ad-main">
        {module === 'overview' && <OverviewModule token={token} days={days} onDays={setDays} />}
        {module === 'users' && <UsersModule token={token} days={days} onDays={setDays} onOpenJob={setJobId} />}
        {module === 'screen' && <ScreenModule token={token} onOpenJob={setJobId} />}
        {module === 'cost' && <CostModule token={token} days={days} onDays={setDays} />}
        {module === 'invites' && <InvitesModule token={token} />}
        {module === 'logs' && <LogsModule token={token} onOpenJob={setJobId} />}
      </main>
      {jobId && <JobModal token={token} jobId={jobId} onClose={closeJob} />}
    </div>
  )
}
