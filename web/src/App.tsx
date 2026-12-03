import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import ReactMarkdown from 'react-markdown'
import { createJob, getJob, getReport, login, register } from './api'
import type { Report, Source } from './api'

const TOKEN_KEY = 'finance_agent_token'
const POLL_MS = 2000

function sourceLabel(s: Source): { text: string; url?: string } {
  const url = typeof s.url === 'string' ? s.url : undefined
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
  const [jobId, setJobId] = useState<string | null>(null)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const [report, setReport] = useState<Report | null>(null)
  const timer = useRef<number | null>(null)

  const stopPolling = () => {
    if (timer.current !== null) {
      window.clearInterval(timer.current)
      timer.current = null
    }
  }
  useEffect(() => stopPolling, [])

  const logout = () => {
    stopPolling()
    localStorage.removeItem(TOKEN_KEY)
    setToken(null)
    setJobId(null)
    setReport(null)
    setStatus('')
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

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (!token || !query.trim()) return
    stopPolling()
    setError('')
    setReport(null)
    setStatus('queued')
    try {
      const id = await createJob(token, query.trim())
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
          <form onSubmit={onSubmit} style={{ display: 'grid', gap: 8 }}>
            <textarea
              rows={4}
              placeholder="输入问题，例如：分析一下 AAPL 的基本面"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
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
