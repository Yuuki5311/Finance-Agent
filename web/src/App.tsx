import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import ReactMarkdown from 'react-markdown'
import {
  createSingleStockJob,
  createStrategy,
  createStrategyScreenJob,
  createStrategyVersion,
  deleteStrategy,
  draftStrategy,
  getJob,
  getReport,
  listStrategies,
  login,
  patchStrategy,
  register,
} from './api'
import type { Report, Source, StrategyDraft, StrategyListItem, StrategyScreenMatch } from './api'

const TOKEN_KEY = 'finance_agent_token'
const POLL_MS = 2000

function isoDate(date: Date): string {
  return date.toISOString().slice(0, 10)
}

function initialStartDate(): string {
  const date = new Date()
  date.setMonth(date.getMonth() - 1)
  return isoDate(date)
}

function sourceLabel(s: Source): { text: string; url?: string } {
  const url = typeof s.url === 'string' ? s.url : undefined
  const index = typeof s.index === 'number' ? `[${s.index}] ` : ''
  const tool = typeof s.tool === 'string' ? s.tool : ''
  const src = typeof s.source === 'string' ? s.source : ''
  const id = typeof s.tool_call_id === 'string' ? s.tool_call_id.slice(0, 8) : ''
  const text = `${index}${tool}${src ? ` (${src})` : ''}${id ? ` #${id}` : ''}`.trim()
  if (text) return { text, url }
  const title = [s.title, s.name, s.source, s.id].find((v) => typeof v === 'string') as string | undefined
  return { text: title ?? url ?? JSON.stringify(s), url }
}

export default function App() {
  const [token, setToken] = useState<string | null>(() => localStorage.getItem(TOKEN_KEY))
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [authError, setAuthError] = useState('')
  const [authInfo, setAuthInfo] = useState('')

  const [query, setQuery] = useState('')
  const [analysisVersionIds, setAnalysisVersionIds] = useState<string[]>([])
  const [strategies, setStrategies] = useState<StrategyListItem[]>([])
  const [selectedStrategyIds, setSelectedStrategyIds] = useState<string[]>([])
  const [editingStrategyId, setEditingStrategyId] = useState<string | null>(null)
  const [editingStrategyName, setEditingStrategyName] = useState('')
  const [jobId, setJobId] = useState<string | null>(null)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const [report, setReport] = useState<Report | null>(null)
  const timer = useRef<number | null>(null)

  const [screenVersionIds, setScreenVersionIds] = useState<string[]>([])
  const [screenStart, setScreenStart] = useState(initialStartDate)
  const [screenEnd, setScreenEnd] = useState(() => isoDate(new Date()))
  const [screenUniverse, setScreenUniverse] = useState<'connect_sample' | 'custom' | 'all_a'>('connect_sample')
  const [customTickers, setCustomTickers] = useState('')
  const [screenJobId, setScreenJobId] = useState<string | null>(null)
  const [screenStatus, setScreenStatus] = useState('')
  const [screenError, setScreenError] = useState('')
  const [screenReport, setScreenReport] = useState<Report | null>(null)
  const [screenMatches, setScreenMatches] = useState<StrategyScreenMatch[]>([])
  const [universeNote, setUniverseNote] = useState('')
  const screenTimer = useRef<number | null>(null)

  const [strategyName, setStrategyName] = useState('')
  const [strategyText, setStrategyText] = useState('')
  const [draft, setDraft] = useState<StrategyDraft | null>(null)
  const [strategyMsg, setStrategyMsg] = useState('')
  const [strategyBusy, setStrategyBusy] = useState(false)

  const stopPolling = () => {
    if (timer.current !== null) {
      window.clearInterval(timer.current)
      timer.current = null
    }
  }
  const stopScreenPolling = () => {
    if (screenTimer.current !== null) {
      window.clearInterval(screenTimer.current)
      screenTimer.current = null
    }
  }
  useEffect(
    () => () => {
      stopPolling()
      stopScreenPolling()
    },
    [],
  )

  const refreshStrategies = useCallback(async (tok: string) => {
    try {
      setStrategies(await listStrategies(tok))
    } catch {
      /* ignore list errors on load */
    }
  }, [])

  useEffect(() => {
    if (token) void refreshStrategies(token)
  }, [token, refreshStrategies])

  const logout = () => {
    stopPolling()
    stopScreenPolling()
    localStorage.removeItem(TOKEN_KEY)
    setToken(null)
    setJobId(null)
    setReport(null)
    setStatus('')
    setStrategies([])
    setAnalysisVersionIds([])
    setSelectedStrategyIds([])
    setScreenVersionIds([])
    setScreenJobId(null)
    setScreenStatus('')
    setScreenReport(null)
    setScreenMatches([])
    setDraft(null)
  }

  const onLogin = async (e: FormEvent) => {
    e.preventDefault()
    setAuthError('')
    setAuthInfo('')
    try {
      const t = await login(email, password)
      localStorage.setItem(TOKEN_KEY, t)
      setToken(t)
    } catch (err) {
      setAuthError((err as Error).message)
    }
  }

  const onRegister = async () => {
    setAuthError('')
    setAuthInfo('')
    try {
      await register(email, password)
      setAuthInfo('注册成功，请登录')
    } catch (err) {
      setAuthError((err as Error).message)
    }
  }

  const onDraftStrategy = async () => {
    if (!token || !strategyText.trim()) return
    setStrategyBusy(true)
    setStrategyMsg('')
    try {
      const d = await draftStrategy(token, strategyText.trim(), strategyName.trim() || undefined)
      setDraft(d)
      setStrategyMsg('已解析为结构化策略，请确认后保存')
    } catch (err) {
      setStrategyMsg((err as Error).message)
      setDraft(null)
    } finally {
      setStrategyBusy(false)
    }
  }

  const onSaveStrategy = async () => {
    if (!token || !draft) return
    const name = (strategyName || draft.name || '未命名策略').trim()
    setStrategyBusy(true)
    setStrategyMsg('')
    try {
      const created = await createStrategy(token, name, draft.rules_json)
      setStrategyMsg('策略已保存')
      setDraft(null)
      setStrategyText('')
      await refreshStrategies(token)
      if (created.latest_version_id) setAnalysisVersionIds([created.latest_version_id])
    } catch (err) {
      setStrategyMsg((err as Error).message)
    } finally {
      setStrategyBusy(false)
    }
  }

  const toggleId = (id: string, ids: string[], setIds: (value: string[]) => void) => {
    setIds(ids.includes(id) ? ids.filter((value) => value !== id) : [...ids, id])
  }

  const onRenameStrategy = async (strategyId: string) => {
    if (!token || !editingStrategyName.trim()) return
    setStrategyMsg('')
    try {
      await patchStrategy(token, strategyId, { name: editingStrategyName.trim() })
      setEditingStrategyId(null)
      await refreshStrategies(token)
      setStrategyMsg('策略已重命名')
    } catch (err) {
      setStrategyMsg((err as Error).message)
    }
  }

  const onDeleteSelected = async () => {
    if (!token || selectedStrategyIds.length === 0) return
    if (!window.confirm(`确认删除选中的 ${selectedStrategyIds.length} 个策略？`)) return
    setStrategyBusy(true)
    setStrategyMsg('')
    try {
      await Promise.all(selectedStrategyIds.map((id) => deleteStrategy(token, id)))
      const remainingStrategies = await listStrategies(token)
      const remainingVersionIds = new Set(
        remainingStrategies.flatMap((strategy) =>
          strategy.latest_version ? [strategy.latest_version.id] : [],
        ),
      )
      setStrategies(remainingStrategies)
      setSelectedStrategyIds([])
      setAnalysisVersionIds((ids) => ids.filter((id) => remainingVersionIds.has(id)))
      setScreenVersionIds((ids) => ids.filter((id) => remainingVersionIds.has(id)))
      setEditingStrategyId((id) => (id && selectedStrategyIds.includes(id) ? null : id))
      setStrategyMsg('已删除选中策略')
    } catch (err) {
      setStrategyMsg((err as Error).message)
    } finally {
      setStrategyBusy(false)
    }
  }

  const onCreateVersion = async () => {
    if (!token || !draft || selectedStrategyIds.length !== 1) return
    setStrategyBusy(true)
    setStrategyMsg('')
    try {
      const version = await createStrategyVersion(token, selectedStrategyIds[0], draft.rules_json, '自然语言规则更新')
      setDraft(null)
      setStrategyText('')
      await refreshStrategies(token)
      setAnalysisVersionIds([version.id])
      setStrategyMsg(`已升版至 v${version.version}`)
    } catch (err) {
      setStrategyMsg((err as Error).message)
    } finally {
      setStrategyBusy(false)
    }
  }

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (!token || !query.trim()) return
    stopPolling()
    setError('')
    setReport(null)
    setStatus('queued')
    try {
      const id = await createSingleStockJob(token, query.trim(), analysisVersionIds)
      setJobId(id)
      timer.current = window.setInterval(async () => {
        try {
          const job = await getJob(token, id)
          setStatus(job.status)
          if (job.status === 'succeeded') {
            stopPolling()
            setReport(await getReport(token, id))
          } else if (job.status === 'failed') {
            stopPolling()
            setError(job.error_text ?? '任务失败')
          }
        } catch (err) {
          stopPolling()
          const msg = (err as Error).message
          setError(msg)
          if (msg.startsWith('401')) logout()
        }
      }, POLL_MS)
    } catch (err) {
      setStatus('')
      const msg = (err as Error).message
      setError(msg)
      if (msg.startsWith('401')) logout()
    }
  }

  const onScreenSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (!token || screenVersionIds.length === 0) return
    stopScreenPolling()
    setScreenError('')
    setScreenReport(null)
    setScreenMatches([])
    setUniverseNote('')
    setScreenStatus('queued')
    try {
      const id = await createStrategyScreenJob(token, {
        strategyVersionIds: screenVersionIds,
        start: screenStart,
        end: screenEnd,
        universe: screenUniverse,
        tickers:
          screenUniverse === 'custom'
            ? customTickers.split(/[\s,，;；]+/).filter(Boolean)
            : undefined,
      })
      setScreenJobId(id)
      screenTimer.current = window.setInterval(async () => {
        try {
          const job = await getJob(token, id)
          setScreenStatus(job.status)
          const note = job.result_summary?.universe_note
          setUniverseNote(note ?? '')
          setScreenMatches(job.result_summary?.matches ?? [])
          if (job.status === 'succeeded') {
            stopScreenPolling()
            setScreenReport(await getReport(token, id))
          } else if (job.status === 'failed') {
            stopScreenPolling()
            setScreenError(job.error_text ?? '选股任务失败')
          }
        } catch (err) {
          stopScreenPolling()
          const msg = (err as Error).message
          setScreenError(msg)
          if (msg.startsWith('401')) logout()
        }
      }, POLL_MS)
    } catch (err) {
      setScreenStatus('')
      const msg = (err as Error).message
      setScreenError(msg)
      if (msg.startsWith('401')) logout()
    }
  }

  const busy = status === 'queued' || status === 'running'
  const screenBusy = screenStatus === 'queued' || screenStatus === 'running'

  return (
    <div style={{ maxWidth: 800, margin: '0 auto', padding: 16, fontFamily: 'system-ui, sans-serif' }}>
      <h1>Finance Agent</h1>

      {!token ? (
        <form onSubmit={onLogin} style={{ display: 'grid', gap: 8, maxWidth: 320 }}>
          <input type="email" placeholder="邮箱" value={email} onChange={(e) => setEmail(e.target.value)} required />
          <input
            type="password"
            placeholder="密码（至少 8 位）"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
          <div style={{ display: 'flex', gap: 8 }}>
            <button type="submit">登录</button>
            <button type="button" onClick={onRegister}>
              注册
            </button>
          </div>
          {authError && <p style={{ color: 'crimson' }}>{authError}</p>}
          {authInfo && <p style={{ color: 'green' }}>{authInfo}</p>}
        </form>
      ) : (
        <>
          <p>
            <button onClick={logout}>退出登录</button>
          </p>

          <section style={{ borderTop: '1px solid #ddd', paddingTop: 16, marginBottom: 24 }}>
            <h2>我的策略</h2>
            <p style={{ color: '#666', fontSize: 14 }}>
              用自然语言描述交易规则（进场/出场/止损/仓位），系统会沉淀为结构化版本；分析时可绑定。
            </p>
            <div style={{ display: 'grid', gap: 8, marginBottom: 16 }}>
              {strategies.length === 0 && <span style={{ color: '#666' }}>暂无已保存策略</span>}
              {strategies.map((strategy) => (
                <div key={strategy.id} style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <input
                    type="checkbox"
                    aria-label={`选择 ${strategy.name}`}
                    checked={selectedStrategyIds.includes(strategy.id)}
                    onChange={() => toggleId(strategy.id, selectedStrategyIds, setSelectedStrategyIds)}
                  />
                  {editingStrategyId === strategy.id ? (
                    <>
                      <input
                        value={editingStrategyName}
                        onChange={(e) => setEditingStrategyName(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') void onRenameStrategy(strategy.id)
                          if (e.key === 'Escape') setEditingStrategyId(null)
                        }}
                        autoFocus
                      />
                      <button type="button" onClick={() => void onRenameStrategy(strategy.id)}>
                        保存
                      </button>
                      <button type="button" onClick={() => setEditingStrategyId(null)}>
                        取消
                      </button>
                    </>
                  ) : (
                    <>
                      <span style={{ flex: 1 }}>
                        {strategy.name}
                        {strategy.latest_version ? ` (v${strategy.latest_version.version})` : ''}
                      </span>
                      <button
                        type="button"
                        onClick={() => {
                          setEditingStrategyId(strategy.id)
                          setEditingStrategyName(strategy.name)
                        }}
                      >
                        重命名
                      </button>
                    </>
                  )}
                </div>
              ))}
              <div style={{ display: 'flex', gap: 8 }}>
                <button
                  type="button"
                  onClick={() => void onDeleteSelected()}
                  disabled={strategyBusy || selectedStrategyIds.length === 0}
                >
                  删除选中
                </button>
                <span style={{ color: '#666', fontSize: 13 }}>勾选一个策略后，可用下方解析结果升版</span>
              </div>
            </div>
            <div style={{ display: 'grid', gap: 8 }}>
              <input
                placeholder="策略名称"
                value={strategyName}
                onChange={(e) => setStrategyName(e.target.value)}
              />
              <textarea
                rows={4}
                placeholder="例如：站上20日均线买入，跌破20日均线卖出，止损8%，单票仓位不超过20%"
                value={strategyText}
                onChange={(e) => setStrategyText(e.target.value)}
              />
              <div style={{ display: 'flex', gap: 8 }}>
                <button type="button" onClick={onDraftStrategy} disabled={strategyBusy || !strategyText.trim()}>
                  解析预览
                </button>
                <button type="button" onClick={onSaveStrategy} disabled={strategyBusy || !draft}>
                  确认保存
                </button>
                <button
                  type="button"
                  onClick={onCreateVersion}
                  disabled={strategyBusy || !draft || selectedStrategyIds.length !== 1}
                >
                  升版选中策略
                </button>
              </div>
              {strategyMsg && <p>{strategyMsg}</p>}
              {draft && (
                <pre
                  style={{
                    background: '#f6f6f6',
                    padding: 12,
                    overflow: 'auto',
                    fontSize: 12,
                    maxHeight: 240,
                  }}
                >
                  {JSON.stringify(draft.rules_json, null, 2)}
                </pre>
              )}
            </div>
          </section>

          <form onSubmit={onSubmit} style={{ display: 'grid', gap: 8 }}>
            <h2>单标分析</h2>
            <textarea
              rows={4}
              placeholder="输入问题，例如：分析一下 600000.SH 的基本面"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <fieldset style={{ display: 'grid', gap: 4 }}>
              <legend>绑定策略（可多选）</legend>
              <span style={{ color: '#666', fontSize: 13 }}>需同时满足（AND）</span>
              {strategies.map((strategy) =>
                strategy.latest_version ? (
                  <label key={strategy.latest_version.id}>
                    <input
                      type="checkbox"
                      checked={analysisVersionIds.includes(strategy.latest_version.id)}
                      onChange={() =>
                        toggleId(strategy.latest_version!.id, analysisVersionIds, setAnalysisVersionIds)
                      }
                    />{' '}
                    {strategy.name} (v{strategy.latest_version.version})
                  </label>
                ) : null,
              )}
            </fieldset>
            <button type="submit" disabled={busy || !query.trim()}>
              {busy ? '分析中…' : '提交'}
            </button>
          </form>
          {jobId && (
            <p>
              任务 {jobId}：<strong>{status}</strong>
            </p>
          )}
          {error && <p style={{ color: 'crimson' }}>{error}</p>}
          {report && (
            <section>
              <ReactMarkdown>{report.report_markdown}</ReactMarkdown>
              <h2>来源</h2>
              <ol>
                {report.sources.map((s, i) => {
                  const { text, url } = sourceLabel(s)
                  return (
                    <li key={i}>
                      {url ? (
                        <a href={url} target="_blank" rel="noreferrer noopener">
                          {text}
                        </a>
                      ) : (
                        text
                      )}
                    </li>
                  )
                })}
              </ol>
            </section>
          )}

          <section style={{ borderTop: '1px solid #ddd', paddingTop: 16, marginTop: 24 }}>
            <form onSubmit={onScreenSubmit} style={{ display: 'grid', gap: 10 }}>
              <h2>策略选股</h2>
              <fieldset style={{ display: 'grid', gap: 4 }}>
                <legend>选择策略</legend>
                <span style={{ color: '#666', fontSize: 13 }}>需同时满足（AND）</span>
                {strategies.map((strategy) =>
                  strategy.latest_version ? (
                    <label key={strategy.latest_version.id}>
                      <input
                        type="checkbox"
                        checked={screenVersionIds.includes(strategy.latest_version.id)}
                        onChange={() =>
                          toggleId(strategy.latest_version!.id, screenVersionIds, setScreenVersionIds)
                        }
                      />{' '}
                      {strategy.name} (v{strategy.latest_version.version})
                    </label>
                  ) : null,
                )}
              </fieldset>
              <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
                <label>
                  开始日期{' '}
                  <input type="date" value={screenStart} onChange={(e) => setScreenStart(e.target.value)} required />
                </label>
                <label>
                  结束日期{' '}
                  <input type="date" value={screenEnd} onChange={(e) => setScreenEnd(e.target.value)} required />
                </label>
              </div>
              <fieldset style={{ display: 'grid', gap: 4 }}>
                <legend>股票池</legend>
                <label>
                  <input
                    type="radio"
                    name="universe"
                    checked={screenUniverse === 'connect_sample'}
                    onChange={() => setScreenUniverse('connect_sample')}
                  />{' '}
                  未指定（沪深股通随机100）
                </label>
                <label>
                  <input
                    type="radio"
                    name="universe"
                    checked={screenUniverse === 'custom'}
                    onChange={() => setScreenUniverse('custom')}
                  />{' '}
                  自定义股票
                </label>
                {screenUniverse === 'custom' && (
                  <textarea
                    rows={3}
                    placeholder="输入股票代码，以逗号、空格或换行分隔"
                    value={customTickers}
                    onChange={(e) => setCustomTickers(e.target.value)}
                    required
                  />
                )}
                <label>
                  <input
                    type="radio"
                    name="universe"
                    checked={screenUniverse === 'all_a'}
                    onChange={() => setScreenUniverse('all_a')}
                  />{' '}
                  全部 A 股
                </label>
              </fieldset>
              <button
                type="submit"
                disabled={
                  screenBusy ||
                  screenVersionIds.length === 0 ||
                  !screenStart ||
                  !screenEnd ||
                  (screenUniverse === 'custom' && !customTickers.trim())
                }
              >
                {screenBusy ? '选股中…' : '开始选股'}
              </button>
            </form>
            {screenJobId && (
              <p>
                任务 {screenJobId}：<strong>{screenStatus}</strong>
              </p>
            )}
            {screenError && <p style={{ color: 'crimson' }}>{screenError}</p>}
            {universeNote && (
              <p
                role="status"
                style={{ background: '#fff3cd', border: '1px solid #ffe69c', padding: 12, fontWeight: 700 }}
              >
                {universeNote}
              </p>
            )}
            {screenReport && (
              <div style={{ marginTop: 16 }}>
                <h3>命中结果</h3>
                {screenMatches.length > 0 ? (
                  <table style={{ width: '100%', borderCollapse: 'collapse' }}>
                    <thead>
                      <tr>
                        <th style={{ textAlign: 'left', borderBottom: '1px solid #ccc', padding: 6 }}>ticker</th>
                        <th style={{ textAlign: 'left', borderBottom: '1px solid #ccc', padding: 6 }}>hit_dates</th>
                      </tr>
                    </thead>
                    <tbody>
                      {screenMatches.map((match) => (
                        <tr key={match.ticker}>
                          <td style={{ borderBottom: '1px solid #eee', padding: 6 }}>{match.ticker}</td>
                          <td style={{ borderBottom: '1px solid #eee', padding: 6 }}>
                            {match.hit_dates.join('、')}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <p>无命中股票</p>
                )}
              </div>
            )}
          </section>
        </>
      )}

      <footer style={{ marginTop: 32, color: '#666', fontSize: 13 }}>研究/教育用途，非投资建议</footer>
    </div>
  )
}
