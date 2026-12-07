import { useEffect, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import { getJob, getReport } from './api'
import type { JobStatus, Report } from './api'

export const JOB_TYPE_LABEL: Record<string, string> = {
  strategy_screen: '策略选股',
  single_stock_analysis: '单标分析',
  strategy_backtest: '策略回溯',
}

export const STATUS_LABEL: Record<string, string> = {
  queued: '排队中',
  running: '运行中',
  succeeded: '成功',
  failed: '失败',
}

/** Loads and renders the stored result (screen matches or markdown report) of one job. */
export default function JobResult({ token, jobId }: { token: string; jobId: string }) {
  const [status, setStatus] = useState<JobStatus | null>(null)
  const [report, setReport] = useState<Report | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let cancelled = false
    setStatus(null)
    setReport(null)
    setError('')
    ;(async () => {
      try {
        const st = await getJob(token, jobId)
        if (cancelled) return
        setStatus(st)
        try {
          const rep = await getReport(token, jobId)
          if (!cancelled) setReport(rep)
        } catch {
          /* report may not exist yet (queued / running / failed) */
        }
      } catch (err) {
        if (!cancelled) setError((err as Error).message)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [token, jobId])

  if (error) return <p className="msg-error">{error}</p>
  if (!status) return <p className="muted tiny">加载中…</p>

  const summary = status.result_summary
  const isScreen = status.job_type === 'strategy_screen'
  return (
    <div className="job-result">
      <p className="muted tiny">
        {JOB_TYPE_LABEL[status.job_type] ?? status.job_type} · {STATUS_LABEL[status.status] ?? status.status}
      </p>
      {status.error_text && <p className="msg-error">{status.error_text}</p>}
      {(status.status === 'queued' || status.status === 'running') && (
        <p className="muted tiny">任务还在进行中，完成后刷新即可看到结果。</p>
      )}
      {summary?.universe_note && <p className="note-banner">{summary.universe_note}</p>}
      {isScreen && summary?.matches && (
        <div>
          <p className="section-label">
            命中 {summary.matches.length} 只
            {summary.scanned != null ? `（扫描 ${summary.scanned} 只）` : ''}
          </p>
          <ul className="admin-list">
            {summary.matches.map((m) => (
              <li key={m.ticker}>
                <strong>{m.ticker}</strong>
                <span className="muted tiny"> · {m.hit_dates.join('、')}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {!isScreen && report && (
        <div className="report report-card">
          <ReactMarkdown>{report.report_markdown}</ReactMarkdown>
        </div>
      )}
    </div>
  )
}
