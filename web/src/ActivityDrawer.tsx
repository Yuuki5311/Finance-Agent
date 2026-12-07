import { useCallback, useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { fetchRecentActivity } from './api'
import type { RecentActivity } from './api'
import JobResult, { STATUS_LABEL } from './JobResult'

function fmtTime(iso: string): string {
  return new Date(iso).toLocaleString('zh-CN', { hour12: false })
}

/** 左上角「操作记录」：最近 20 项操作，保存在服务器，退出/刷新后仍在，可回看每次任务的结果。 */
export default function ActivityDrawer({ token }: { token: string }) {
  const [open, setOpen] = useState(false)
  const [items, setItems] = useState<RecentActivity[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [expanded, setExpanded] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      setItems(await fetchRecentActivity(token, 20))
      setError('')
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setLoading(false)
    }
  }, [token])

  useEffect(() => {
    if (open) void load()
  }, [open, load])

  // While any task is still running, keep the list fresh.
  const hasPending = items.some((i) => i.job && (i.job.status === 'queued' || i.job.status === 'running'))
  useEffect(() => {
    if (!open || !hasPending) return
    const timer = window.setInterval(() => void load(), 4000)
    return () => window.clearInterval(timer)
  }, [open, hasPending, load])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open])

  return (
    <>
      <button type="button" className="activity-btn" onClick={() => setOpen(true)}>
        操作记录
      </button>
      {open &&
        createPortal(
          <div className="activity-backdrop" onClick={() => setOpen(false)}>
            <aside
              className="activity-drawer"
              role="dialog"
              aria-label="操作记录"
              onClick={(e) => e.stopPropagation()}
            >
              <div className="activity-head">
                <div>
                  <h2 className="activity-title">操作记录</h2>
                  <p className="muted tiny">最近 20 项，已保存，退出登录后也不会丢失</p>
                </div>
                <div className="activity-head-actions">
                  <button type="button" className="btn-ghost dark" disabled={loading} onClick={() => void load()}>
                    刷新
                  </button>
                  <button type="button" className="btn-ghost dark" aria-label="关闭" onClick={() => setOpen(false)}>
                    ✕
                  </button>
                </div>
              </div>
              {error && <p className="msg-error">{error}</p>}
              {!error && items.length === 0 && !loading && <p className="muted">暂无操作记录</p>}
              <ul className="activity-list">
                {items.map((item) => {
                  const isOpen = expanded === item.id
                  return (
                    <li key={item.id} className="activity-item">
                      <div className="activity-line">
                        <strong>{item.label}</strong>
                        {item.job && (
                          <span className={`admin-status admin-status-${item.job.status}`}>
                            {STATUS_LABEL[item.job.status] ?? item.job.status}
                          </span>
                        )}
                        <span className="muted tiny activity-time">{fmtTime(item.created_at)}</span>
                      </div>
                      {item.summary && <div className="activity-summary">{item.summary}</div>}
                      {item.job && (
                        <button
                          type="button"
                          className="btn-ghost dark activity-view"
                          onClick={() => setExpanded(isOpen ? null : item.id)}
                        >
                          {isOpen ? '收起结果' : '查看结果'}
                        </button>
                      )}
                      {isOpen && item.job && <JobResult token={token} jobId={item.job.id} />}
                    </li>
                  )
                })}
              </ul>
            </aside>
          </div>,
          document.body,
        )}
    </>
  )
}
