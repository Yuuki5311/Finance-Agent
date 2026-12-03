import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import ReactMarkdown from 'react-markdown'
import {
  createJob,
  createStrategy,
  draftStrategy,
  getJob,
  getReport,
  listStrategies,
  login,
  register,
} from './api'
import type { Report, Source, StrategyDraft, StrategyListItem } from './api'

const TOKEN_KEY = 'finance_agent_token'
const POLL_MS = 2000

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
  const [strategyVersionId, setStrategyVersionId] = useState('')
  const [strategies, setStrategies] = useState<StrategyListItem[]>([])
  const [jobId, setJobId] = useState<string | null>(null)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const [report, setReport] = useState<Report | null>(null)
  const timer = useRef<number | null>(null)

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
  useEffect(() => stopPolling, [])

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
    localStorage.removeItem(TOKEN_KEY)
    setToken(null)
    setJobId(null)
    setReport(null)
    setStatus('')
    setStrategies([])
    setStrategyVersionId('')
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
      if (created.latest_version_id) setStrategyVersionId(created.latest_version_id)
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
      const id = await createJob(token, query.trim(), strategyVersionId || null)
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

  const busy = status === 'queued' || status === 'running'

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
            <label style={{ display: 'grid', gap: 4 }}>
              <span>绑定策略（可选）</span>
              <select value={strategyVersionId} onChange={(e) => setStrategyVersionId(e.target.value)}>
                <option value="">不绑定策略</option>
                {strategies.map((s) =>
                  s.latest_version ? (
                    <option key={s.latest_version.id} value={s.latest_version.id}>
                      {s.name} (v{s.latest_version.version})
                    </option>
                  ) : null,
                )}
              </select>
            </label>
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
        </>
      )}

      <footer style={{ marginTop: 32, color: '#666', fontSize: 13 }}>研究/教育用途，非投资建议</footer>
    </div>
  )
}
