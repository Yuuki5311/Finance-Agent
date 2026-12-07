import { Fragment, useCallback, useEffect, useState } from 'react'
import {
  adminListActivity,
  adminListJobs,
  adminListUsers,
  adminUserStockGroups,
  adminUserStrategies,
} from './api'
import type {
  ActivityLogItem,
  AdminJob,
  AdminUser,
  StockGroup,
  StrategyListItem,
} from './api'
import JobResult, { JOB_TYPE_LABEL, STATUS_LABEL } from './JobResult'

type Tab = 'users' | 'jobs' | 'activity'

const PAGE = 50

function fmtTime(iso: string | null): string {
  if (!iso) return '—'
  return new Date(iso).toLocaleString('zh-CN', { hour12: false })
}

function jobSummaryText(job: AdminJob): string {
  const s = job.summary
  if (job.job_type === 'single_stock_analysis') return s.query ?? ''
  const strategies = (s.strategies ?? []).join('、') || '—'
  if (job.job_type === 'strategy_backtest') {
    return `${strategies} · ${s.ticker ?? ''} · ${s.start ?? ''} ~ ${s.end ?? ''}`
  }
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

export default function AdminPanel({ token, onBack }: { token: string; onBack: () => void }) {
  const [tab, setTab] = useState<Tab>('users')
  const [users, setUsers] = useState<AdminUser[]>([])
  const [userFilter, setUserFilter] = useState('')
  const [error, setError] = useState('')

  const [expandedUser, setExpandedUser] = useState<string | null>(null)
  const [userStrategies, setUserStrategies] = useState<StrategyListItem[]>([])
  const [userGroups, setUserGroups] = useState<StockGroup[]>([])

  const [jobType, setJobType] = useState('strategy_screen')
  const [jobs, setJobs] = useState<AdminJob[]>([])
  const [jobsTotal, setJobsTotal] = useState(0)
  const [openJobId, setOpenJobId] = useState<string | null>(null)

  const [keyword, setKeyword] = useState('')
  const [logs, setLogs] = useState<ActivityLogItem[]>([])
  const [logsTotal, setLogsTotal] = useState(0)
  const [loading, setLoading] = useState(false)

  const loadUsers = useCallback(async () => {
    try {
      setUsers(await adminListUsers(token))
    } catch (err) {
      setError((err as Error).message)
    }
  }, [token])

  const loadJobs = useCallback(
    async (append: boolean) => {
      setLoading(true)
      try {
        const page = await adminListJobs(token, {
          userId: userFilter || undefined,
          jobType: jobType || undefined,
          limit: PAGE,
          offset: append ? jobs.length : 0,
        })
        setJobsTotal(page.total)
        setJobs((prev) => (append ? [...prev, ...page.items] : page.items))
        setError('')
      } catch (err) {
        setError((err as Error).message)
      } finally {
        setLoading(false)
      }
    },
    [token, userFilter, jobType, jobs.length],
  )

  const loadLogs = useCallback(
    async (append: boolean) => {
      setLoading(true)
      try {
        const page = await adminListActivity(token, {
          userId: userFilter || undefined,
          q: keyword.trim() || undefined,
          limit: PAGE,
          offset: append ? logs.length : 0,
        })
        setLogsTotal(page.total)
        setLogs((prev) => (append ? [...prev, ...page.items] : page.items))
        setError('')
      } catch (err) {
        setError((err as Error).message)
      } finally {
        setLoading(false)
      }
    },
    [token, userFilter, keyword, logs.length],
  )

  useEffect(() => {
    void loadUsers()
  }, [loadUsers])

  // Reload the visible list whenever the tab or its filters change.
  useEffect(() => {
    if (tab === 'jobs') void loadJobs(false)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, userFilter, jobType])

  useEffect(() => {
    if (tab === 'activity') void loadLogs(false)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, userFilter])

  const toggleUser = async (user: AdminUser) => {
    if (expandedUser === user.id) {
      setExpandedUser(null)
      return
    }
    setExpandedUser(user.id)
    setUserStrategies([])
    setUserGroups([])
    try {
      const [s, g] = await Promise.all([
        adminUserStrategies(token, user.id),
        adminUserStockGroups(token, user.id),
      ])
      setUserStrategies(s)
      setUserGroups(g)
    } catch (err) {
      setError((err as Error).message)
    }
  }

  const openJob = (id: string) => setOpenJobId(id)

  const focusUser = (userId: string, next: Tab) => {
    setUserFilter(userId)
    setTab(next)
  }

  const tabs: { id: Tab; label: string }[] = [
    { id: 'users', label: '用户' },
    { id: 'jobs', label: '任务记录' },
    { id: 'activity', label: '操作日志' },
  ]

  return (
    <div className="panel">
      <div className="panel-head">
        <h2 className="panel-title">管理员后台</h2>
        <button type="button" className="btn-ghost dark" onClick={onBack}>
          ← 返回主页
        </button>
      </div>
      <p className="page-intro">
        查看所有用户的策略选股、其它任务，以及每位用户的全部操作（登录、增删改策略/股票组、提交任务、涨停备注等，密码不会被记录）。
      </p>

      <div className="chip-row admin-tabs" role="tablist">
        {tabs.map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            aria-selected={tab === t.id}
            className={`category-chip${tab === t.id ? ' category-chip-active' : ''}`}
            onClick={() => setTab(t.id)}
          >
            <span className="category-chip-name">{t.label}</span>
          </button>
        ))}
      </div>

      {tab !== 'users' && (
        <div className="admin-filters">
          <label className="admin-filter">
            用户
            <select value={userFilter} onChange={(e) => setUserFilter(e.target.value)}>
              <option value="">全部用户</option>
              {users.map((u) => (
                <option key={u.id} value={u.id}>
                  {u.username}
                  {u.role === 'admin' ? '（管理员）' : ''}
                </option>
              ))}
            </select>
          </label>
          {tab === 'jobs' && (
            <label className="admin-filter">
              类型
              <select value={jobType} onChange={(e) => setJobType(e.target.value)}>
                <option value="strategy_screen">策略选股</option>
                <option value="">全部任务</option>
                <option value="single_stock_analysis">单标分析</option>
                <option value="strategy_backtest">策略回溯</option>
              </select>
            </label>
          )}
          {tab === 'activity' && (
            <label className="admin-filter">
              关键词
              <input
                value={keyword}
                placeholder="如：选股、删除、登录"
                onChange={(e) => setKeyword(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') void loadLogs(false)
                }}
              />
            </label>
          )}
          <button
            type="button"
            className="btn-secondary"
            onClick={() => void (tab === 'jobs' ? loadJobs(false) : loadLogs(false))}
          >
            刷新
          </button>
        </div>
      )}

      {error && <p className="msg-error">{error}</p>}

      {tab === 'users' && (
        <div className="admin-table-wrap">
          <table className="admin-table">
            <thead>
              <tr>
                <th>用户名</th>
                <th>角色</th>
                <th>策略</th>
                <th>任务</th>
                <th>股票组</th>
                <th>最近活动</th>
                <th>注册时间</th>
                <th>查看</th>
              </tr>
            </thead>
            <tbody>
              {users.map((u) => (
                <Fragment key={u.id}>
                  <tr>
                    <td>
                      <strong>{u.username}</strong>
                      {!u.is_active && <span className="muted tiny"> （已停用）</span>}
                    </td>
                    <td>{u.role === 'admin' ? '管理员' : '成员'}</td>
                    <td>{u.strategy_count}</td>
                    <td>{u.job_count}</td>
                    <td>{u.group_count}</td>
                    <td>{fmtTime(u.last_active_at)}</td>
                    <td>{fmtTime(u.created_at)}</td>
                    <td className="admin-actions">
                      <button type="button" className="btn-ghost" onClick={() => focusUser(u.id, 'jobs')}>
                        任务
                      </button>
                      <button type="button" className="btn-ghost" onClick={() => focusUser(u.id, 'activity')}>
                        操作
                      </button>
                      <button type="button" className="btn-ghost" onClick={() => void toggleUser(u)}>
                        {expandedUser === u.id ? '收起' : '策略/组'}
                      </button>
                    </td>
                  </tr>
                  {expandedUser === u.id && (
                    <tr className="admin-detail-row">
                      <td colSpan={8}>
                        <div className="admin-user-detail">
                          <div>
                            <p className="section-label">策略（{userStrategies.length}）</p>
                            {userStrategies.length === 0 ? (
                              <p className="muted tiny">暂无</p>
                            ) : (
                              <ul className="admin-list">
                                {userStrategies.map((s) => (
                                  <li key={s.id}>
                                    <strong>{s.name}</strong>
                                    <span className="muted tiny">
                                      {' '}
                                      · {s.category}
                                      {s.latest_version ? ` · v${s.latest_version.version}` : ''}
                                    </span>
                                    {s.description && <div className="muted tiny">{s.description}</div>}
                                  </li>
                                ))}
                              </ul>
                            )}
                          </div>
                          <div>
                            <p className="section-label">股票组（{userGroups.length}）</p>
                            {userGroups.length === 0 ? (
                              <p className="muted tiny">暂无</p>
                            ) : (
                              <ul className="admin-list">
                                {userGroups.map((g) => (
                                  <li key={g.id}>
                                    <strong>{g.name}</strong>
                                    <span className="muted tiny"> · {g.ticker_count} 只</span>
                                  </li>
                                ))}
                              </ul>
                            )}
                          </div>
                        </div>
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {tab === 'jobs' && (
        <>
          <p className="muted tiny">共 {jobsTotal} 条，点击一行查看结果</p>
          <div className="admin-table-wrap">
            <table className="admin-table">
              <thead>
                <tr>
                  <th>时间</th>
                  <th>用户</th>
                  <th>类型</th>
                  <th>状态</th>
                  <th>内容</th>
                </tr>
              </thead>
              <tbody>
                {jobs.map((j) => (
                  <tr
                    key={j.id}
                    className={`admin-click-row${openJobId === j.id ? ' active' : ''}`}
                    onClick={() => openJob(j.id)}
                  >
                    <td>{fmtTime(j.created_at)}</td>
                    <td>{j.owner_username}</td>
                    <td>{JOB_TYPE_LABEL[j.job_type] ?? j.job_type}</td>
                    <td>
                      <span className={`admin-status admin-status-${j.status}`}>
                        {STATUS_LABEL[j.status] ?? j.status}
                      </span>
                    </td>
                    <td className="admin-wrap">{jobSummaryText(j)}</td>
                  </tr>
                ))}
                {jobs.length === 0 && !loading && (
                  <tr>
                    <td colSpan={5} className="muted">
                      暂无记录
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          {jobs.length < jobsTotal && (
            <button type="button" className="btn-secondary" disabled={loading} onClick={() => void loadJobs(true)}>
              加载更多
            </button>
          )}

          {openJobId && (
            <div className="admin-job-detail">
              <div className="panel-head">
                <h3 className="panel-title section">任务详情</h3>
                <button type="button" className="btn-ghost dark" onClick={() => setOpenJobId(null)}>
                  关闭
                </button>
              </div>
              <JobResult token={token} jobId={openJobId} />
            </div>
          )}
        </>
      )}

      {tab === 'activity' && (
        <>
          <p className="muted tiny">共 {logsTotal} 条（按时间倒序）</p>
          <div className="admin-table-wrap">
            <table className="admin-table">
              <thead>
                <tr>
                  <th>时间</th>
                  <th>用户</th>
                  <th>操作</th>
                  <th>结果</th>
                  <th>详情</th>
                </tr>
              </thead>
              <tbody>
                {logs.map((l) => {
                  const jobId = typeof l.detail?.job_id === 'string' ? (l.detail.job_id as string) : null
                  return (
                    <tr key={l.id}>
                      <td>{fmtTime(l.created_at)}</td>
                      <td>{l.username}</td>
                      <td>
                        <strong>{l.label}</strong>
                        <div className="muted tiny">
                          {l.method} {l.path}
                        </div>
                      </td>
                      <td>
                        <span className={`admin-status ${l.status_code < 400 ? 'admin-status-succeeded' : 'admin-status-failed'}`}>
                          {l.status_code}
                        </span>
                      </td>
                      <td className="admin-wrap">
                        {jobId && (
                          <button
                            type="button"
                            className="btn-ghost"
                            onClick={() => {
                              setTab('jobs')
                              setJobType('')
                              setUserFilter('')
                              openJob(jobId)
                            }}
                          >
                            查看任务
                          </button>
                        )}
                        {l.detail?.request != null && (
                          <details>
                            <summary>请求内容</summary>
                            <pre className="admin-json">{JSON.stringify(l.detail.request, null, 2)}</pre>
                          </details>
                        )}
                      </td>
                    </tr>
                  )
                })}
                {logs.length === 0 && !loading && (
                  <tr>
                    <td colSpan={5} className="muted">
                      暂无记录
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          {logs.length < logsTotal && (
            <button type="button" className="btn-secondary" disabled={loading} onClick={() => void loadLogs(true)}>
              加载更多
            </button>
          )}
        </>
      )}
    </div>
  )
}
