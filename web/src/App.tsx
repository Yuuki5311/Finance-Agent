import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { createPortal } from 'react-dom'
import ReactMarkdown from 'react-markdown'
import {
  createInvite,
  createSingleStockJob,
  createStockGroup,
  createStrategy,
  acceptPromotion,
  createStrategyBacktestJob,
  createStrategyCategory,
  createStrategyScreenJob,
  createStrategyVersion,
  deleteStockGroup,
  deleteStrategy,
  draftStrategy,
  fetchLimitUpLadder,
  getJob,
  getLimitUpNote,
  getPromotion,
  getReport,
  listInvites,
  listStockGroups,
  listStrategies,
  listStrategyCategories,
  patchPromotionDraft,
  patchStockGroup,
  patchStrategy,
  refreshLimitUp,
  rejectPromotion,
  revokeInvite,
  upsertLimitUpNote,
} from './api'
import type {
  InviteList,
  JobResultSummary,
  LimitUpEntry,
  LimitUpLadder,
  PromotionPayload,
  Report,
  Source,
  StockGroup,
  StrategyDraft,
  StrategyListItem,
  StrategyScreenMatch,
} from './api'
import { DEFAULT_STRATEGY_CATEGORY } from './api'
import ActivityDrawer from './ActivityDrawer'
import './App.css'

const POLL_MS = 2000

type AppView = 'hub' | 'strategies' | 'analyze' | 'screen' | 'backtest' | 'limit_up' | 'invites'

type LimitUpCellSelection = {
  trade_date: string
  ticker: string
  name: string
  board_count: number
  industry: string
}

type StrategyCategoryGroup = { category: string; items: StrategyListItem[] }

function strategyCategoryOf(strategy: StrategyListItem): string {
  const value = (strategy.category || '').trim()
  return value || DEFAULT_STRATEGY_CATEGORY
}

function groupStrategiesByCategory(
  strategies: StrategyListItem[],
  extraCategories: string[] = [],
): StrategyCategoryGroup[] {
  const map = new Map<string, StrategyListItem[]>()
  map.set(DEFAULT_STRATEGY_CATEGORY, [])
  for (const name of extraCategories) {
    const category = name.trim() || DEFAULT_STRATEGY_CATEGORY
    if (!map.has(category)) map.set(category, [])
  }
  for (const strategy of strategies) {
    const category = strategyCategoryOf(strategy)
    const bucket = map.get(category)
    if (bucket) bucket.push(strategy)
    else map.set(category, [strategy])
  }
  return [...map.entries()]
    .sort(([a], [b]) => {
      if (a === DEFAULT_STRATEGY_CATEGORY) return -1
      if (b === DEFAULT_STRATEGY_CATEGORY) return 1
      return a.localeCompare(b, 'zh')
    })
    .map(([category, items]) => ({ category, items }))
}

function knownCategories(strategies: StrategyListItem[], extraCategories: string[] = []): string[] {
  const set = new Set<string>([DEFAULT_STRATEGY_CATEGORY, ...extraCategories.map((c) => c.trim() || DEFAULT_STRATEGY_CATEGORY)])
  for (const strategy of strategies) set.add(strategyCategoryOf(strategy))
  return [...set].sort((a, b) => {
    if (a === DEFAULT_STRATEGY_CATEGORY) return -1
    if (b === DEFAULT_STRATEGY_CATEGORY) return 1
    return a.localeCompare(b, 'zh')
  })
}

function versionIdsInCategory(strategies: StrategyListItem[], category: string): string[] {
  return strategies
    .filter((s) => strategyCategoryOf(s) === category && s.latest_version)
    .map((s) => s.latest_version!.id)
}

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

function strategySourceText(rules: Record<string, unknown> | undefined): string {
  if (!rules) return ''
  return typeof rules.source_text === 'string' ? rules.source_text : ''
}

function strategyRulesSummary(rules: Record<string, unknown> | undefined): string {
  if (!rules) return '（无最新版本规则）'
  const entry = Array.isArray(rules.entry) ? rules.entry : []
  const exit = Array.isArray(rules.exit) ? rules.exit : []
  const risk =
    rules.risk && typeof rules.risk === 'object' ? (rules.risk as Record<string, unknown>) : {}
  const grid =
    rules.grid && typeof rules.grid === 'object' ? (rules.grid as Record<string, unknown>) : {}
  const entryTxt = entry.length
    ? entry
        .map((c) => {
          const clause = c as Record<string, unknown>
          return `${String(clause.when ?? '')} ${JSON.stringify(clause.params ?? {})}`
        })
        .join('；')
    : '（无）'
  const exitTxt = exit.length
    ? exit
        .map((c) => {
          const clause = c as Record<string, unknown>
          return `${String(clause.when ?? '')} ${JSON.stringify(clause.params ?? {})}`
        })
        .join('；')
    : '（无）'
  const gridOn = grid.step_pct != null && grid.buy_pct != null && grid.sell_pct != null
  const extreme =
    risk.range_extreme_ratio != null
      ? `区间高低倍=${String(risk.range_extreme_ratio)} 禁再开=${String(risk.range_extreme_block_reentry ?? true)}`
      : '区间高低倍=无'
  return [
    `入场：${entryTxt}`,
    `出场：${exitTxt}`,
    `风控：止损=${String(risk.stop_loss_pct ?? '无')} 止盈清仓=${String(risk.take_profit_pct ?? '无')} 初始仓位=${String(risk.max_position_pct ?? '无')} ${extreme}`,
    gridOn
      ? `网格：步进=${String(grid.step_pct)} 加仓=${String(grid.buy_pct)} 减仓=${String(grid.sell_pct)}`
      : '网格：（无）',
  ].join('\n')
}

function statusPillClass(jobStatus: string): string {
  if (jobStatus === 'succeeded') return 'status-pill status-pill-ok'
  if (jobStatus === 'failed') return 'status-pill status-pill-danger'
  if (jobStatus === 'queued' || jobStatus === 'running') return 'status-pill status-pill-warn'
  return 'status-pill'
}

function JobStatusBar({ jobId, status: jobStatus }: { jobId: string; status: string }) {
  const shortId = jobId.length > 10 ? `${jobId.slice(0, 8)}…` : jobId
  return (
    <div className="job-status">
      <span className={statusPillClass(jobStatus)}>{jobStatus || '…'}</span>
      <span className="job-id" title={jobId}>
        任务 {shortId}
      </span>
    </div>
  )
}

const INVITE_STATUS: Record<string, string> = {
  available: '未使用',
  used: '已使用',
  revoked: '已作废',
}

function InvitesPanel({ token, onBack }: { token: string; onBack: () => void }) {
  const [data, setData] = useState<InviteList | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [copied, setCopied] = useState('')

  const load = useCallback(async () => {
    const list = await listInvites(token)
    setData(list)
    setError('')
  }, [token])

  useEffect(() => {
    let cancelled = false
    load().catch((e: Error) => !cancelled && setError(e.message))
    return () => {
      cancelled = true
    }
  }, [load])

  const onCreate = async () => {
    setBusy(true)
    try {
      await createInvite(token)
      await load()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const onRevoke = async (id: string) => {
    setBusy(true)
    try {
      await revokeInvite(token, id)
      await load()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const onCopy = async (code: string) => {
    try {
      await navigator.clipboard.writeText(code)
      setCopied(code)
      setTimeout(() => setCopied(''), 1500)
    } catch {
      setError('复制失败，请手动选择邀请码')
    }
  }

  return (
    <div className="panel">
      <div className="panel-head">
        <h2 className="panel-title">邀请好友</h2>
        <button type="button" className="btn-ghost dark" onClick={onBack}>
          ← 返回主页
        </button>
      </div>
      <p className="page-intro">
        生成一次性邀请码发给朋友。对方注册时填写该码。本月额度按上海自然月计算。
      </p>
      {error && <p className="msg-error">{error}</p>}
      {!data ? (
        <p className="empty-state">加载中…</p>
      ) : (
        <>
          <div className="invite-quota">
            <span>
              本月已生成 {data.month_used} / {data.month_quota}，剩余 {data.month_remaining}
            </span>
            <button
              type="button"
              className="btn-primary"
              disabled={busy || data.month_remaining <= 0}
              onClick={onCreate}
            >
              生成邀请码
            </button>
          </div>
          {data.items.length === 0 ? (
            <p className="empty-state">还没有邀请码</p>
          ) : (
            <ul className="invite-list">
              {data.items.map((it) => (
                <li key={it.id} className={`invite-row invite-${it.status}`}>
                  <code className="invite-code">{it.code}</code>
                  <span className="invite-meta">
                    {INVITE_STATUS[it.status] ?? it.status}
                    {it.note ? ` · ${it.note}` : ''}
                  </span>
                  <div className="invite-actions">
                    {it.status === 'available' && (
                      <>
                        <button type="button" className="btn-secondary" onClick={() => onCopy(it.code)}>
                          {copied === it.code ? '已复制' : '复制'}
                        </button>
                        <button
                          type="button"
                          className="btn-ghost"
                          disabled={busy}
                          onClick={() => onRevoke(it.id)}
                        >
                          作废
                        </button>
                      </>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  )
}

export default function App({ token, onLogout }: { token: string; onLogout: () => void }) {
  const [view, setView] = useState<AppView>('hub')

  const [query, setQuery] = useState('')
  const [contextText, setContextText] = useState('')
  const [analyzeFiles, setAnalyzeFiles] = useState<File[]>([])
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
  const [screenNotes, setScreenNotes] = useState('')
  const [screenEnableResearchDebate, setScreenEnableResearchDebate] = useState(false)
  const [screenDebateTopN, setScreenDebateTopN] = useState(5)
  const [screenNotesPlan, setScreenNotesPlan] = useState<JobResultSummary['notes_plan']>(null)
  const [customTickers, setCustomTickers] = useState('')
  const [stockGroups, setStockGroups] = useState<StockGroup[]>([])
  const [selectedGroupIds, setSelectedGroupIds] = useState<string[]>([])
  const [groupEditorOpen, setGroupEditorOpen] = useState(false)
  const [editingGroupId, setEditingGroupId] = useState<string | null>(null)
  const [groupDraftName, setGroupDraftName] = useState('')
  const [groupDraftDesc, setGroupDraftDesc] = useState('')
  const [groupDraftTickers, setGroupDraftTickers] = useState<string[]>([])
  const [groupAddInput, setGroupAddInput] = useState('')
  const [groupBusy, setGroupBusy] = useState(false)
  const [groupMsg, setGroupMsg] = useState('')
  const [screenJobId, setScreenJobId] = useState<string | null>(null)
  const [screenStatus, setScreenStatus] = useState('')
  const [screenError, setScreenError] = useState('')
  const [screenReport, setScreenReport] = useState<Report | null>(null)
  const [screenMatches, setScreenMatches] = useState<StrategyScreenMatch[]>([])
  const [universeNote, setUniverseNote] = useState('')
  const screenTimer = useRef<number | null>(null)

  const [backtestVersionIds, setBacktestVersionIds] = useState<string[]>([])
  const [backtestNotes, setBacktestNotes] = useState('')
  const [backtestTicker, setBacktestTicker] = useState('600000')
  const [backtestStart, setBacktestStart] = useState(initialStartDate)
  const [backtestEnd, setBacktestEnd] = useState(() => isoDate(new Date()))
  const [backtestJobId, setBacktestJobId] = useState<string | null>(null)
  const [backtestStatus, setBacktestStatus] = useState('')
  const [backtestError, setBacktestError] = useState('')
  const [backtestReport, setBacktestReport] = useState<Report | null>(null)
  const [backtestSummary, setBacktestSummary] = useState('')
  const [backtestDirection, setBacktestDirection] = useState('')
  const [backtestReturn, setBacktestReturn] = useState<number | null>(null)
  const [promotion, setPromotion] = useState<PromotionPayload | null>(null)
  const [promoBusy, setPromoBusy] = useState(false)
  const [promoMsg, setPromoMsg] = useState('')
  const [promoChangelog, setPromoChangelog] = useState('')
  const [promoRulesText, setPromoRulesText] = useState('')
  const [evalSummary, setEvalSummary] = useState<JobResultSummary | null>(null)
  const backtestTimer = useRef<number | null>(null)
  const evalTimer = useRef<number | null>(null)

  const [limitUpLadder, setLimitUpLadder] = useState<LimitUpLadder | null>(null)
  const [limitUpBusy, setLimitUpBusy] = useState(false)
  const [limitUpError, setLimitUpError] = useState('')
  const [limitUpMsg, setLimitUpMsg] = useState('')
  const [limitUpQuery, setLimitUpQuery] = useState('')
  const [limitUpCell, setLimitUpCell] = useState<LimitUpCellSelection | null>(null)
  const [limitUpNoteText, setLimitUpNoteText] = useState('')
  const [limitUpNoteBusy, setLimitUpNoteBusy] = useState(false)
  const [limitUpNoteLoading, setLimitUpNoteLoading] = useState(false)
  const [limitUpNoteHad, setLimitUpNoteHad] = useState(false)
  const [limitUpModalError, setLimitUpModalError] = useState('')
  const limitUpLoaded = useRef(false)

  const [strategyName, setStrategyName] = useState('')
  const [strategyCategory, setStrategyCategory] = useState(DEFAULT_STRATEGY_CATEGORY)
  const [strategyText, setStrategyText] = useState('')
  const [draft, setDraft] = useState<StrategyDraft | null>(null)
  const [strategyMsg, setStrategyMsg] = useState('')
  const [strategyBusy, setStrategyBusy] = useState(false)
  const [activeCategory, setActiveCategory] = useState<string | null>(null)
  const [categoryNames, setCategoryNames] = useState<string[]>([DEFAULT_STRATEGY_CATEGORY])
  const [newCategoryName, setNewCategoryName] = useState('')
  const [creatingCategory, setCreatingCategory] = useState(false)
  const [expandedScreenCategories, setExpandedScreenCategories] = useState<string[]>([])
  const [expandedBacktestCategories, setExpandedBacktestCategories] = useState<string[]>([])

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
  const stopBacktestPolling = () => {
    if (backtestTimer.current !== null) {
      window.clearInterval(backtestTimer.current)
      backtestTimer.current = null
    }
  }

  const stopEvalPolling = () => {
    if (evalTimer.current !== null) {
      window.clearInterval(evalTimer.current)
      evalTimer.current = null
    }
  }

  const loadPromotion = async (jobId: string) => {
    if (!token) return
    try {
      const payload = await getPromotion(token, jobId)
      setPromotion(payload)
      setPromoChangelog(payload.draft_patch?.changelog || '')
      setPromoRulesText(
        JSON.stringify(payload.draft_patch?.proposed_rules_json || {}, null, 2),
      )
      if (payload.eval_job_id) {
        pollEvalJob(payload.eval_job_id)
      }
    } catch (err) {
      setPromoMsg((err as Error).message)
    }
  }

  const pollEvalJob = (evalJobId: string) => {
    if (!token) return
    stopEvalPolling()
    evalTimer.current = window.setInterval(async () => {
      try {
        const job = await getJob(token, evalJobId)
        if (job.status === 'succeeded') {
          stopEvalPolling()
          setEvalSummary(job.result_summary)
          setPromoMsg('评测集对比完成')
        } else if (job.status === 'failed') {
          stopEvalPolling()
          setPromoMsg(job.error_text || '评测对比失败')
        }
      } catch (err) {
        stopEvalPolling()
        setPromoMsg((err as Error).message)
      }
    }, POLL_MS)
  }
  useEffect(
    () => () => {
      stopPolling()
      stopScreenPolling()
      stopBacktestPolling()
      stopEvalPolling()
    },
    [],
  )

  const refreshStrategies = useCallback(async (tok: string) => {
    try {
      setStrategies(await listStrategies(tok))
    } catch {
      /* ignore list errors on load */
    }
    try {
      const categories = await listStrategyCategories(tok)
      setCategoryNames(
        categories.length
          ? categories.map((item) => item.name)
          : [DEFAULT_STRATEGY_CATEGORY],
      )
    } catch {
      /* keep existing categoryNames if categories API unavailable */
    }
  }, [])

  const refreshStockGroups = useCallback(async (tok: string) => {
    try {
      setStockGroups(await listStockGroups(tok))
    } catch {
      /* ignore */
    }
  }, [])

  useEffect(() => {
    if (token) {
      void refreshStrategies(token)
      void refreshStockGroups(token)
    }
  }, [token, refreshStrategies, refreshStockGroups])

  // 进入策略选股时重新拉取股票组：「连板股」由涨停聚焦自动维护，保证勾选到最新数据
  useEffect(() => {
    if (token && view === 'screen') {
      void refreshStockGroups(token)
    }
  }, [token, view, refreshStockGroups])

  const editingSelectedId = selectedStrategyIds.length === 1 ? selectedStrategyIds[0]! : null
  const editingSelected = editingSelectedId
    ? strategies.find((s) => s.id === editingSelectedId) ?? null
    : null
  const editingSelectedReady = Boolean(editingSelected)

  useEffect(() => {
    if (!editingSelectedId) {
      setStrategyName('')
      setStrategyCategory(DEFAULT_STRATEGY_CATEGORY)
      setStrategyText('')
      setDraft(null)
      return
    }
    const selected = strategies.find((s) => s.id === editingSelectedId)
    if (!selected) return
    setStrategyName(selected.name)
    setStrategyCategory(strategyCategoryOf(selected))
    setStrategyText(strategySourceText(selected.latest_version?.rules_json))
    setDraft(null)
    setStrategyMsg(
      selected.latest_version
        ? `已载入「${selected.name}」v${selected.latest_version.version}，可改原文后解析并升版`
        : `已选中「${selected.name}」，尚无版本，可写原文后解析并升版`,
    )
    // Only reload editor when the selected id changes (or it first becomes available).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editingSelectedId, editingSelectedReady])

  const logout = () => {
    stopPolling()
    stopScreenPolling()
    stopBacktestPolling()
    onLogout()
    setView('hub')
    setJobId(null)
    setReport(null)
    setStatus('')
    setStrategies([])
    setSelectedStrategyIds([])
    setContextText('')
    setAnalyzeFiles([])
    setScreenVersionIds([])
    setScreenJobId(null)
    setScreenStatus('')
    setScreenReport(null)
    setScreenMatches([])
    setBacktestJobId(null)
    setBacktestStatus('')
    setBacktestReport(null)
    setBacktestSummary('')
    setDraft(null)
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
    const category = strategyCategory.trim() || DEFAULT_STRATEGY_CATEGORY
    setStrategyBusy(true)
    setStrategyMsg('')
    try {
      await createStrategy(token, name, draft.rules_json, '', category)
      setStrategyMsg('策略已保存')
      setDraft(null)
      setStrategyText('')
      setStrategyCategory(DEFAULT_STRATEGY_CATEGORY)
      await refreshStrategies(token)
    } catch (err) {
      setStrategyMsg((err as Error).message)
    } finally {
      setStrategyBusy(false)
    }
  }

  const onCreateCategory = async () => {
    if (!token || !newCategoryName.trim()) return
    setCreatingCategory(true)
    setStrategyMsg('')
    try {
      const created = await createStrategyCategory(token, newCategoryName.trim())
      setNewCategoryName('')
      setCategoryNames((prev) =>
        knownCategories([], [...prev, created.name]),
      )
      setActiveCategory(created.name)
      setStrategyCategory(created.name)
      await refreshStrategies(token)
      setStrategyMsg(`已新建分类「${created.name}」`)
    } catch (err) {
      setStrategyMsg((err as Error).message)
    } finally {
      setCreatingCategory(false)
    }
  }

  const onSaveStrategyCategory = async () => {
    if (!token || !editingSelectedId) return
    setStrategyBusy(true)
    setStrategyMsg('')
    try {
      await patchStrategy(token, editingSelectedId, { category: strategyCategory })
      await refreshStrategies(token)
      setStrategyMsg('分类已更新')
    } catch (err) {
      setStrategyMsg((err as Error).message)
    } finally {
      setStrategyBusy(false)
    }
  }

  const toggleId = (id: string, ids: string[], setIds: (value: string[]) => void) => {
    setIds(ids.includes(id) ? ids.filter((value) => value !== id) : [...ids, id])
  }

  const toggleCategoryStrategyIds = (category: string) => {
    const ids = strategies.filter((s) => strategyCategoryOf(s) === category).map((s) => s.id)
    const allSelected = ids.length > 0 && ids.every((id) => selectedStrategyIds.includes(id))
    setSelectedStrategyIds((prev) =>
      allSelected ? prev.filter((id) => !ids.includes(id)) : [...new Set([...prev, ...ids])],
    )
  }

  const toggleCategoryVersionIds = (
    category: string,
    selected: string[],
    setSelected: (value: string[] | ((prev: string[]) => string[])) => void,
  ) => {
    const ids = versionIdsInCategory(strategies, category)
    const allSelected = ids.length > 0 && ids.every((id) => selected.includes(id))
    setSelected((prev) => {
      if (allSelected) return prev.filter((id) => !ids.includes(id))
      const next = [...prev]
      for (const id of ids) {
        if (!next.includes(id)) next.push(id)
      }
      return next
    })
  }

  const toggleExpandedCategory = (
    category: string,
    expanded: string[],
    setExpanded: (value: string[]) => void,
  ) => {
    setExpanded(expanded.includes(category) ? expanded.filter((c) => c !== category) : [...expanded, category])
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
      const strategyId = selectedStrategyIds[0]!
      const version = await createStrategyVersion(token, strategyId, draft.rules_json, '自然语言规则更新')
      setDraft(null)
      await refreshStrategies(token)
      setStrategyText(strategySourceText(version.rules_json))
      setStrategyMsg(`已升版至 v${version.version}`)
    } catch (err) {
      setStrategyMsg((err as Error).message)
    } finally {
      setStrategyBusy(false)
    }
  }

  const onParseAndUpgrade = async () => {
    if (!token || selectedStrategyIds.length !== 1 || !strategyText.trim()) return
    setStrategyBusy(true)
    setStrategyMsg('')
    try {
      const strategyId = selectedStrategyIds[0]!
      const d = await draftStrategy(token, strategyText.trim(), strategyName.trim() || undefined)
      setDraft(d)
      const version = await createStrategyVersion(token, strategyId, d.rules_json, '自然语言规则更新')
      await refreshStrategies(token)
      setStrategyText(strategySourceText(version.rules_json))
      setStrategyMsg(`已解析并升版至 v${version.version}`)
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
      const id = await createSingleStockJob(token, query.trim(), {
        contextText,
        files: analyzeFiles,
      })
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
    setScreenNotesPlan(null)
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
        stockGroupIds: screenUniverse === 'custom' ? selectedGroupIds : undefined,
        notes: screenNotes,
        enableResearchDebate: screenEnableResearchDebate,
        debateTopN: screenDebateTopN,
      })
      setScreenJobId(id)
      screenTimer.current = window.setInterval(async () => {
        try {
          const job = await getJob(token, id)
          setScreenStatus(job.status)
          const note = job.result_summary?.universe_note
          setUniverseNote(note ?? '')
          setScreenMatches(job.result_summary?.matches ?? [])
          setScreenNotesPlan(job.result_summary?.notes_plan ?? null)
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

  const onBacktestSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (!token || backtestVersionIds.length === 0 || !backtestTicker.trim()) return
    stopBacktestPolling()
    setBacktestError('')
    setBacktestReport(null)
    setBacktestSummary('')
    setBacktestDirection('')
    setBacktestReturn(null)
    setPromotion(null)
    setPromoMsg('')
    setEvalSummary(null)
    stopEvalPolling()
    setBacktestStatus('queued')
    try {
      const id = await createStrategyBacktestJob(token, {
        strategyVersionIds: backtestVersionIds,
        ticker: backtestTicker.trim(),
        start: backtestStart,
        end: backtestEnd,
        notes: backtestNotes,
      })
      setBacktestJobId(id)
      backtestTimer.current = window.setInterval(async () => {
        try {
          const job = await getJob(token, id)
          setBacktestStatus(job.status)
          setBacktestDirection(job.result_summary?.strategy_direction ?? '')
          setBacktestReturn(
            typeof job.result_summary?.strategy_return === 'number'
              ? job.result_summary.strategy_return
              : null,
          )
          setBacktestSummary(job.result_summary?.critique_summary ?? '')
          if (job.status === 'succeeded') {
            stopBacktestPolling()
            setBacktestReport(await getReport(token, id))
            await loadPromotion(id)
          } else if (job.status === 'failed') {
            stopBacktestPolling()
            setBacktestError(job.error_text ?? '回测任务失败')
          }
        } catch (err) {
          stopBacktestPolling()
          const msg = (err as Error).message
          setBacktestError(msg)
          if (msg.startsWith('401')) logout()
        }
      }, POLL_MS)
    } catch (err) {
      setBacktestStatus('')
      const msg = (err as Error).message
      setBacktestError(msg)
      if (msg.startsWith('401')) logout()
    }
  }

  const busy = status === 'queued' || status === 'running'
  const screenBusy = screenStatus === 'queued' || screenStatus === 'running'
  const toggleBacktestVersion = (versionId: string) => {
    setBacktestVersionIds((ids) =>
      ids.includes(versionId) ? ids.filter((id) => id !== versionId) : [...ids, versionId],
    )
  }

  const backtestBusy = backtestStatus === 'queued' || backtestStatus === 'running'

  const loadLimitUp = useCallback(
    async (force = false) => {
      if (!token) return
      setLimitUpBusy(true)
      setLimitUpError('')
      try {
        // refresh(15) only tops up the latest 15 trading days; the table shows ALL stored history.
        const data = force ? await refreshLimitUp(token, 15) : await fetchLimitUpLadder(token)
        setLimitUpLadder(data)
        setLimitUpMsg(
          data.synced_tickers.length
            ? `已同步到股票组「连板股」(${data.synced_tickers.length}，取最近15个交易日)`
            : '连板股组已就绪（当前窗口暂无股票）',
        )
        limitUpLoaded.current = true
      } catch (err) {
        const msg = (err as Error).message
        setLimitUpError(msg)
        if (msg.startsWith('401')) logout()
      } finally {
        setLimitUpBusy(false)
      }
    },
    [token],
  )

  useEffect(() => {
    if (view !== 'limit_up' || !token) return
    if (!limitUpLoaded.current) void loadLimitUp(false)
  }, [view, token, loadLimitUp])

  // 搜索：只保留匹配（名称或代码）的股票格子，没有命中的日期列/板数行一并隐藏
  const limitUpView = useMemo(() => {
    if (!limitUpLadder) return null
    const q = limitUpQuery.trim().toLowerCase()
    if (!q) {
      return {
        searching: false,
        days: limitUpLadder.days,
        boards: Array.from({ length: limitUpLadder.max_board }, (_, i) => limitUpLadder.max_board - i),
        stocks: [] as Array<{ ticker: string; name: string; hits: Array<{ date: string; board: number }> }>,
      }
    }
    const stocks = new Map<string, { ticker: string; name: string; hits: Array<{ date: string; board: number }> }>()
    const days = limitUpLadder.days
      .map((day) => ({
        ...day,
        entries: day.entries.filter(
          (e) => (e.name ?? '').toLowerCase().includes(q) || e.ticker.toLowerCase().includes(q),
        ),
      }))
      .filter((day) => day.entries.length > 0)
    // 日期从新到旧；汇总里按时间从早到晚列出
    for (const day of [...days].reverse()) {
      for (const e of day.entries) {
        const item = stocks.get(e.ticker) ?? { ticker: e.ticker, name: e.name || e.ticker, hits: [] }
        item.hits.push({ date: day.date, board: e.display_board })
        stocks.set(e.ticker, item)
      }
    }
    const boards = [...new Set(days.flatMap((d) => d.entries.map((e) => e.display_board)))].sort((a, b) => b - a)
    return { searching: true, days, boards, stocks: [...stocks.values()] }
  }, [limitUpLadder, limitUpQuery])

  const closeLimitUpEditor = useCallback(() => {
    setLimitUpCell(null)
    setLimitUpNoteText('')
    setLimitUpNoteHad(false)
    setLimitUpModalError('')
  }, [])

  // Esc closes the note editor
  useEffect(() => {
    if (!limitUpCell) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') closeLimitUpEditor()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [limitUpCell, closeLimitUpEditor])

  const setLimitUpCellHasNote = (tradeDate: string, ticker: string, hasNote: boolean) => {
    setLimitUpLadder((prev) =>
      prev
        ? {
            ...prev,
            days: prev.days.map((day) =>
              day.date !== tradeDate
                ? day
                : {
                    ...day,
                    entries: day.entries.map((e) =>
                      e.ticker === ticker ? { ...e, has_note: hasNote } : e,
                    ),
                  },
            ),
          }
        : prev,
    )
  }

  const openLimitUpCell = async (tradeDate: string, entry: LimitUpEntry) => {
    if (!token) return
    setLimitUpCell({
      trade_date: tradeDate,
      ticker: entry.ticker,
      name: entry.name,
      board_count: entry.board_count,
      industry: entry.industry,
    })
    setLimitUpNoteText('')
    setLimitUpNoteHad(false)
    setLimitUpModalError('')
    setLimitUpNoteLoading(true)
    try {
      const note = await getLimitUpNote(token, tradeDate, entry.ticker)
      setLimitUpNoteText(note?.note_text ?? '')
      setLimitUpNoteHad(Boolean(note?.note_text))
    } catch (err) {
      const msg = (err as Error).message
      setLimitUpModalError(msg)
      if (msg.startsWith('401')) logout()
    } finally {
      setLimitUpNoteLoading(false)
    }
  }

  const saveLimitUpNote = async (remove = false) => {
    if (!token || !limitUpCell) return
    setLimitUpNoteBusy(true)
    setLimitUpModalError('')
    try {
      const saved = await upsertLimitUpNote(token, {
        trade_date: limitUpCell.trade_date,
        ticker: limitUpCell.ticker,
        board_count: limitUpCell.board_count,
        note_text: remove ? '' : limitUpNoteText,
      })
      // Server returns null when the note was empty (deleted); update the green dot in place.
      setLimitUpCellHasNote(limitUpCell.trade_date, limitUpCell.ticker, saved !== null)
      closeLimitUpEditor()
    } catch (err) {
      const msg = (err as Error).message
      setLimitUpModalError(msg)
      if (msg.startsWith('401')) logout()
    } finally {
      setLimitUpNoteBusy(false)
    }
  }

  const categoryGroups = groupStrategiesByCategory(strategies, categoryNames)
  const categoryOptions = knownCategories(strategies, categoryNames)
  const focusedCategory =
    activeCategory && categoryGroups.some((g) => g.category === activeCategory)
      ? activeCategory
      : categoryGroups[0]?.category ?? null
  const focusedGroup = categoryGroups.find((g) => g.category === focusedCategory) ?? null

  const backToHub = (
    <button type="button" className="btn-ghost dark" onClick={() => setView('hub')}>
      ← 返回主页
    </button>
  )


  return (
    <div className="app-shell">
      <ActivityDrawer token={token} />
      {view === 'hub' ? (
        <>
          <div className="hub-toolbar">
            <button type="button" className="btn-ghost" onClick={logout}>
              退出登录
            </button>
          </div>
          <h1 className="brand">Finance Agent</h1>
          <p className="brand-sub">选择一个功能开始。表单状态会保留，随时可返回主页切换。</p>
          <div className="hub-grid">
            <button type="button" className="hub-entry" onClick={() => setView('strategies')}>
              <span className="hub-entry-title">我的策略</span>
              <span className="hub-entry-desc">自然语言沉淀交易规则，管理与升版</span>
            </button>
            <button type="button" className="hub-entry" onClick={() => setView('analyze')}>
              <span className="hub-entry-title">单标分析</span>
              <span className="hub-entry-desc">
                结合财报、行业与热点，输出是否适合投资及长/短线判断
              </span>
            </button>
            <button type="button" className="hub-entry" onClick={() => setView('screen')}>
              <span className="hub-entry-title">策略选股</span>
              <span className="hub-entry-desc">按策略与日期筛选股票池</span>
            </button>
            <button type="button" className="hub-entry" onClick={() => setView('backtest')}>
              <span className="hub-entry-title">策略回溯验证</span>
              <span className="hub-entry-desc">单票模拟盘回测，输出涨跌与模型点评</span>
            </button>
            <button
              type="button"
              className="hub-entry"
              onClick={() => {
                limitUpLoaded.current = false
                setView('limit_up')
              }}
            >
              <span className="hub-entry-title">涨停聚焦</span>
              <span className="hub-entry-desc">连板天梯 · 格子备注 · 同步连板股</span>
            </button>
            <button type="button" className="hub-entry" onClick={() => setView('invites')}>
              <span className="hub-entry-title">邀请好友</span>
              <span className="hub-entry-desc">生成一次性邀请码，每月最多 5 个</span>
            </button>
          </div>
        </>
      ) : view === 'invites' ? (
        <InvitesPanel token={token} onBack={() => setView('hub')} />
      ) : view === 'strategies' ? (
        <div className="panel">
          <div className="panel-head">
            <h2 className="panel-title">我的策略</h2>
            {backToHub}
          </div>
          <p className="page-intro">
            策略按分类横向排列。点击分类查看其中策略；勾选分类即选中该类全部策略。勾选一条可编辑升版，不勾选则新建。
          </p>
          <div className="strategies-layout">
            <aside className="strategy-list-pane">
              <p className="section-label">分类 / 策略</p>
              <div className="chip-row" role="list">
                {categoryGroups.map((group) => {
                  const ids = group.items.map((s) => s.id)
                  const allSelected =
                    ids.length > 0 && ids.every((id) => selectedStrategyIds.includes(id))
                  const someSelected = ids.some((id) => selectedStrategyIds.includes(id))
                  return (
                    <div
                      key={group.category}
                      className={`category-chip${focusedCategory === group.category ? ' category-chip-active' : ''}${allSelected ? ' category-chip-selected' : ''}`}
                      role="listitem"
                    >
                      <input
                        type="checkbox"
                        aria-label={`选择分类 ${group.category}`}
                        checked={allSelected}
                        disabled={ids.length === 0}
                        ref={(el) => {
                          if (el) el.indeterminate = someSelected && !allSelected
                        }}
                        onChange={() => toggleCategoryStrategyIds(group.category)}
                      />
                      <button
                        type="button"
                        className="category-chip-name"
                        onClick={() => setActiveCategory(group.category)}
                      >
                        {group.category}
                        <span className="chip-count">{group.items.length}</span>
                      </button>
                    </div>
                  )
                })}
                <div className="category-chip category-chip-new" role="listitem">
                  <input
                    className="category-new-input"
                    placeholder="新建分类名"
                    value={newCategoryName}
                    onChange={(e) => setNewCategoryName(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        e.preventDefault()
                        void onCreateCategory()
                      }
                    }}
                  />
                  <button
                    type="button"
                    className="btn-secondary btn-sm"
                    onClick={() => void onCreateCategory()}
                    disabled={creatingCategory || !newCategoryName.trim()}
                  >
                    新建分类
                  </button>
                </div>
              </div>
              {focusedGroup ? (
                <div className="strategy-chip-panel">
                  <p className="section-label">{focusedGroup.category} · 策略</p>
                  {focusedGroup.items.length === 0 ? (
                    <p className="empty-state">该分类暂无策略，可在右侧新建并选择此分类。</p>
                  ) : (
                    <div className="chip-row wrap">
                      {focusedGroup.items.map((strategy) => (
                        <div
                          key={strategy.id}
                          className={`strategy-chip${selectedStrategyIds.includes(strategy.id) ? ' strategy-chip-selected' : ''}`}
                        >
                          <input
                            type="checkbox"
                            aria-label={`选择 ${strategy.name}`}
                            checked={selectedStrategyIds.includes(strategy.id)}
                            onChange={() =>
                              toggleId(strategy.id, selectedStrategyIds, setSelectedStrategyIds)
                            }
                          />
                          {editingStrategyId === strategy.id ? (
                            <>
                              <input
                                className="strategy-chip-rename"
                                value={editingStrategyName}
                                onChange={(e) => setEditingStrategyName(e.target.value)}
                                onKeyDown={(e) => {
                                  if (e.key === 'Enter') void onRenameStrategy(strategy.id)
                                  if (e.key === 'Escape') setEditingStrategyId(null)
                                }}
                                autoFocus
                              />
                              <button
                                type="button"
                                className="btn-primary btn-sm"
                                onClick={() => void onRenameStrategy(strategy.id)}
                              >
                                保存
                              </button>
                            </>
                          ) : (
                            <>
                              <button
                                type="button"
                                className="strategy-chip-name"
                                onClick={() => setSelectedStrategyIds([strategy.id])}
                              >
                                {strategy.name}
                                <span className="chip-meta">
                                  {strategy.latest_version
                                    ? `v${strategy.latest_version.version}`
                                    : '无版本'}
                                </span>
                              </button>
                              <button
                                type="button"
                                className="btn-secondary btn-sm"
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
                    </div>
                  )}
                </div>
              ) : (
                <p className="empty-state">暂无分类，可先新建分类或在右侧创建策略。</p>
              )}
              <div className="row">
                <button
                  type="button"
                  className="btn-danger btn-sm"
                  onClick={() => void onDeleteSelected()}
                  disabled={strategyBusy || selectedStrategyIds.length === 0}
                >
                  删除选中
                </button>
              </div>
            </aside>

            <section className="strategy-editor-pane">
              <div className="row">
                <span className="editor-mode">
                  {editingSelected
                    ? `编辑 · ${editingSelected.name}${editingSelected.latest_version ? ` v${editingSelected.latest_version.version}` : ''}`
                    : selectedStrategyIds.length > 1
                      ? `已选 ${selectedStrategyIds.length} 条（编辑请只勾 1 条）`
                      : '新建策略'}
                </span>
              </div>
              {editingSelected && (
                <>
                  <p className="section-label">当前规则摘要</p>
                  <pre className="draft-json rules-summary">
                    {strategyRulesSummary(editingSelected.latest_version?.rules_json)}
                  </pre>
                  {(() => {
                    const rules = editingSelected.latest_version?.rules_json
                    const src = strategySourceText(rules)
                    const entry = Array.isArray(rules?.entry) ? rules.entry : []
                    const stale = entry.some((c) => {
                      const clause = c as Record<string, unknown>
                      const params =
                        clause.params && typeof clause.params === 'object'
                          ? (clause.params as Record<string, unknown>)
                          : {}
                      return (
                        clause.when === 'close_above_ma' &&
                        Number(params.window) === 20 &&
                        /穿过|金叉|五日|十日/.test(src)
                      )
                    })
                    return stale ? (
                      <p className="msg">
                        库中仍是旧版错误结构化规则。请点「解析并升版」写入正确 DSL；回测也会按原文重新解析执行。
                      </p>
                    ) : null
                  })()}
                </>
              )}
              <label className="field">
                策略名称
                <input
                  placeholder="例如：双均线突破"
                  value={strategyName}
                  onChange={(e) => setStrategyName(e.target.value)}
                  disabled={Boolean(editingSelected)}
                />
              </label>
              <label className="field">
                分类
                <div className="row category-edit-row">
                  <select
                    value={
                      categoryOptions.includes(strategyCategory)
                        ? strategyCategory
                        : DEFAULT_STRATEGY_CATEGORY
                    }
                    onChange={(e) => setStrategyCategory(e.target.value)}
                  >
                    {categoryOptions.map((category) => (
                      <option key={category} value={category}>
                        {category}
                      </option>
                    ))}
                  </select>
                  {editingSelected && (
                    <button
                      type="button"
                      className="btn-secondary btn-sm"
                      onClick={() => void onSaveStrategyCategory()}
                      disabled={
                        strategyBusy ||
                        strategyCategoryOf(editingSelected) ===
                          (strategyCategory.trim() || DEFAULT_STRATEGY_CATEGORY)
                      }
                    >
                      保存分类
                    </button>
                  )}
                </div>
                {!editingSelected && (
                  <span className="muted">
                    默认「{DEFAULT_STRATEGY_CATEGORY}」；也可先在左侧新建分类再选择
                  </span>
                )}
              </label>
              <label className="field">
                策略原文
                <textarea
                  rows={5}
                  placeholder="例如：站上20日均线买入，跌破20日均线卖出，止损8%，单票仓位不超过20%"
                  value={strategyText}
                  onChange={(e) => {
                    setStrategyText(e.target.value)
                    setDraft(null)
                  }}
                />
              </label>
              <div className="row">
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={onDraftStrategy}
                  disabled={strategyBusy || !strategyText.trim()}
                >
                  解析预览
                </button>
                {editingSelected ? (
                  <>
                    <button
                      type="button"
                      className="btn-primary"
                      onClick={() => void onParseAndUpgrade()}
                      disabled={strategyBusy || !strategyText.trim()}
                    >
                      解析并升版
                    </button>
                    <button
                      type="button"
                      className="btn-secondary"
                      onClick={onCreateVersion}
                      disabled={strategyBusy || !draft}
                    >
                      用预览结果升版
                    </button>
                  </>
                ) : (
                  <button
                    type="button"
                    className="btn-primary"
                    onClick={onSaveStrategy}
                    disabled={strategyBusy || !draft}
                  >
                    确认保存
                  </button>
                )}
              </div>
              {strategyMsg && (
                <pre className="msg" style={{ whiteSpace: 'pre-wrap' }}>
                  {strategyMsg}
                </pre>
              )}
              {draft && (
                <>
                  <p className="section-label">将执行的规则</p>
                  <pre className="draft-json rules-summary">
                    {strategyRulesSummary(draft.rules_json)}
                  </pre>
                  <p className="section-label">解析预览（完整 DSL）</p>
                  <pre className="draft-json">{JSON.stringify(draft.rules_json, null, 2)}</pre>
                </>
              )}
            </section>
          </div>
        </div>
      ) : view === 'analyze' ? (
        <div className="panel">
          <div className="panel-head">
            <h2 className="panel-title">单标分析</h2>
            {backToHub}
          </div>
          <p className="page-intro">
            结合行情、财报、公告与公开财经信息，给出是否适合投资及长/短线判断（带数据引用）。
          </p>
          <form className="section-block form-block" onSubmit={onSubmit}>
            <p className="section-label">分析问题</p>
            <textarea
              className="query-main"
              rows={4}
              placeholder="例如：分析 600381 / 青海春天 上涨逻辑，偏长线还是短线？"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <fieldset className="fieldset subtle">
              <legend>可选补充</legend>
              <span className="muted">仅作分析上下文，不替代行情与公开数据</span>
              <label className="field field-gap">
                文字描述补充
                <textarea
                  rows={3}
                  placeholder="可选：关注点、持仓背景、需要重点核对的事项等"
                  value={contextText}
                  onChange={(e) => setContextText(e.target.value)}
                />
              </label>
              <label className="field">
                上传相关文件
                <input
                  type="file"
                  multiple
                  accept=".txt,.md,.csv,.json,.log,.pdf,text/*,application/json"
                  onChange={(e) => setAnalyzeFiles(Array.from(e.target.files ?? []).slice(0, 5))}
                />
              </label>
              {analyzeFiles.length > 0 && (
                <ul className="file-list">
                  {analyzeFiles.map((file) => (
                    <li key={`${file.name}-${file.size}`}>
                      {file.name}（{(file.size / 1024).toFixed(1)} KB）
                    </li>
                  ))}
                </ul>
              )}
            </fieldset>
            <div className="row">
              <button type="submit" className="btn-primary" disabled={busy || !query.trim()}>
                {busy ? '分析中…' : '提交分析'}
              </button>
            </div>
          </form>
          {jobId && <JobStatusBar jobId={jobId} status={status} />}
          {error && <p className="msg-error">{error}</p>}
          {report && (
            <section className="result-block">
              <h3 className="panel-title section">分析报告</h3>
              <div className="report report-card">
                <ReactMarkdown>{report.report_markdown}</ReactMarkdown>
              </div>
              <div className="sources-block">
                <h3 className="panel-title section">来源</h3>
                <ol className="sources">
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
              </div>
            </section>
          )}
        </div>
      ) : view === 'screen' ? (
        <div className="panel">
          <div className="panel-head">
            <h2 className="panel-title">策略选股</h2>
            {backToHub}
          </div>
          <p className="page-intro">
            按分类勾选策略与日期区间筛选股票池；点击分类名展开详情，勾选分类即选中该类全部策略（AND）。
            补充说明中能量化的条件会编译后参与筛选，主观表述只作备注。
          </p>
          <form className="section-block form-block" onSubmit={onScreenSubmit}>
            <fieldset className="fieldset">
              <legend>选择策略</legend>
              <span className="muted">需同时满足（AND）；可勾选整类</span>
              {strategies.length === 0 ? (
                <p className="empty-state">请先在「我的策略」中创建策略</p>
              ) : (
                <div className="category-picker">
                  {categoryGroups.map((group) => {
                    const versionIds = versionIdsInCategory(strategies, group.category)
                    const allSelected =
                      versionIds.length > 0 &&
                      versionIds.every((id) => screenVersionIds.includes(id))
                    const someSelected = versionIds.some((id) => screenVersionIds.includes(id))
                    const expanded = expandedScreenCategories.includes(group.category)
                    return (
                      <div key={group.category} className="category-picker-group">
                        <div className="category-picker-head">
                          <input
                            type="checkbox"
                            aria-label={`选择分类 ${group.category}`}
                            checked={allSelected}
                            disabled={versionIds.length === 0}
                            ref={(el) => {
                              if (el) el.indeterminate = someSelected && !allSelected
                            }}
                            onChange={() =>
                              toggleCategoryVersionIds(
                                group.category,
                                screenVersionIds,
                                setScreenVersionIds,
                              )
                            }
                          />
                          <button
                            type="button"
                            className="category-chip-name"
                            onClick={() =>
                              toggleExpandedCategory(
                                group.category,
                                expandedScreenCategories,
                                setExpandedScreenCategories,
                              )
                            }
                          >
                            {group.category}
                            <span className="chip-count">{group.items.length}</span>
                            <span className="chip-meta">{expanded ? '收起' : '展开'}</span>
                          </button>
                        </div>
                        {expanded && (
                          <div className="chip-row wrap">
                            {group.items.map((strategy) =>
                              strategy.latest_version ? (
                                <label
                                  key={strategy.latest_version.id}
                                  className={`strategy-chip${screenVersionIds.includes(strategy.latest_version.id) ? ' strategy-chip-selected' : ''}`}
                                >
                                  <input
                                    type="checkbox"
                                    checked={screenVersionIds.includes(strategy.latest_version.id)}
                                    onChange={() =>
                                      toggleId(
                                        strategy.latest_version!.id,
                                        screenVersionIds,
                                        setScreenVersionIds,
                                      )
                                    }
                                  />
                                  <span>
                                    {strategy.name}
                                    <span className="chip-meta">
                                      v{strategy.latest_version.version}
                                    </span>
                                  </span>
                                </label>
                              ) : null,
                            )}
                          </div>
                        )}
                      </div>
                    )
                  })}
                </div>
              )}
            </fieldset>
            <div className="row date-row">
              <label className="field">
                开始日期
                <input type="date" value={screenStart} onChange={(e) => setScreenStart(e.target.value)} required />
              </label>
              <label className="field">
                结束日期
                <input type="date" value={screenEnd} onChange={(e) => setScreenEnd(e.target.value)} required />
              </label>
            </div>
            <fieldset className="fieldset universe-fieldset">
              <legend>股票池</legend>
              <div className="universe-options">
                <label className={`universe-card${screenUniverse === 'connect_sample' ? ' active' : ''}`}>
                  <input
                    type="radio"
                    name="universe"
                    checked={screenUniverse === 'connect_sample'}
                    onChange={() => setScreenUniverse('connect_sample')}
                  />
                  <span className="universe-card-title">沪深股通抽样</span>
                  <span className="universe-card-desc">未指定时随机抽取约 100 只通标的</span>
                </label>
                <label className={`universe-card${screenUniverse === 'custom' ? ' active' : ''}`}>
                  <input
                    type="radio"
                    name="universe"
                    checked={screenUniverse === 'custom'}
                    onChange={() => setScreenUniverse('custom')}
                  />
                  <span className="universe-card-title">自定义股票</span>
                  <span className="universe-card-desc">选用股票组，并可补充临时代码</span>
                </label>
                <label className={`universe-card${screenUniverse === 'all_a' ? ' active' : ''}`}>
                  <input
                    type="radio"
                    name="universe"
                    checked={screenUniverse === 'all_a'}
                    onChange={() => setScreenUniverse('all_a')}
                  />
                  <span className="universe-card-title">全部 A 股</span>
                  <span className="universe-card-desc">全市场扫描，耗时更长</span>
                </label>
              </div>

              {screenUniverse === 'custom' && (
                <div className="stock-group-panel stack">
                  <div className="stock-group-toolbar">
                    <div>
                      <strong>我的股票组</strong>
                      <p className="muted tiny">勾选后参与本次选股；可新建/编辑组内标的</p>
                    </div>
                    <button
                      type="button"
                      className="btn-secondary"
                      onClick={() => {
                        setEditingGroupId(null)
                        setGroupDraftName('')
                        setGroupDraftDesc('')
                        setGroupDraftTickers([])
                        setGroupAddInput('')
                        setGroupMsg('')
                        setGroupEditorOpen(true)
                      }}
                    >
                      新建股票组
                    </button>
                  </div>

                  {stockGroups.length === 0 ? (
                    <p className="empty-state">暂无股票组，请先新建</p>
                  ) : (
                    <div className="stock-group-list">
                      {stockGroups.map((group) => {
                        const selected = selectedGroupIds.includes(group.id)
                        return (
                          <div
                            key={group.id}
                            className={`stock-group-item${selected ? ' selected' : ''}`}
                          >
                            <label className="stock-group-select">
                              <input
                                type="checkbox"
                                checked={selected}
                                onChange={() => {
                                  setSelectedGroupIds((prev) =>
                                    prev.includes(group.id)
                                      ? prev.filter((id) => id !== group.id)
                                      : [...prev, group.id],
                                  )
                                }}
                              />
                              <span>
                                <strong>{group.name}</strong>
                                <span className="muted tiny">
                                  {' '}
                                  · {group.ticker_count} 只
                                  {group.description ? ` · ${group.description}` : ''}
                                </span>
                              </span>
                            </label>
                            <div className="stock-group-actions">
                              <button
                                type="button"
                                className="linkish"
                                onClick={() => {
                                  setEditingGroupId(group.id)
                                  setGroupDraftName(group.name)
                                  setGroupDraftDesc(group.description || '')
                                  setGroupDraftTickers([...group.tickers])
                                  setGroupAddInput('')
                                  setGroupMsg('')
                                  setGroupEditorOpen(true)
                                }}
                              >
                                编辑
                              </button>
                            </div>
                            {selected && group.tickers.length > 0 && (
                              <div className="ticker-chip-row">
                                {group.tickers.slice(0, 12).map((code) => (
                                  <span key={code} className="ticker-chip">
                                    {code}
                                  </span>
                                ))}
                                {group.tickers.length > 12 && (
                                  <span className="muted tiny">+{group.tickers.length - 12}</span>
                                )}
                              </div>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  )}

                  {groupEditorOpen && (
                    <div className="stock-group-editor stack">
                      <h4 className="panel-title section">
                        {editingGroupId ? '编辑股票组' : '新建股票组'}
                      </h4>
                      <label className="field">
                        名称
                        <input
                          value={groupDraftName}
                          onChange={(e) => setGroupDraftName(e.target.value)}
                          placeholder="例如：消费观察池"
                          maxLength={64}
                          required
                        />
                      </label>
                      <label className="field">
                        备注（可选）
                        <input
                          value={groupDraftDesc}
                          onChange={(e) => setGroupDraftDesc(e.target.value)}
                          placeholder="用途说明"
                          maxLength={500}
                        />
                      </label>
                      <div className="field">
                        <span>组内股票</span>
                        <div className="ticker-chip-row editable">
                          {groupDraftTickers.length === 0 && (
                            <span className="muted tiny">尚无股票，请在下方添加</span>
                          )}
                          {groupDraftTickers.map((code) => (
                            <button
                              key={code}
                              type="button"
                              className="ticker-chip removable"
                              onClick={() =>
                                setGroupDraftTickers((prev) => prev.filter((c) => c !== code))
                              }
                              title="移除"
                            >
                              {code} ×
                            </button>
                          ))}
                        </div>
                        <div className="row tight">
                          <input
                            value={groupAddInput}
                            onChange={(e) => setGroupAddInput(e.target.value)}
                            placeholder="代码或名称，逗号/空格/换行分隔（如 600381、青海春天）"
                          />
                          <button
                            type="button"
                            className="btn-secondary"
                            onClick={() => {
                              const next = groupAddInput
                                .split(/[\s,，;；]+/)
                                .map((s) => s.trim())
                                .filter((s) => /^\d{6}/.test(s))
                                .map((s) => s.slice(0, 6))
                              if (!next.length) return
                              setGroupDraftTickers((prev) => {
                                const seen = new Set(prev)
                                const merged = [...prev]
                                for (const code of next) {
                                  if (!seen.has(code)) {
                                    seen.add(code)
                                    merged.push(code)
                                  }
                                }
                                return merged
                              })
                              setGroupAddInput('')
                            }}
                          >
                            添加
                          </button>
                        </div>
                      </div>
                      {groupMsg && <p className="msg-error">{groupMsg}</p>}
                      <div className="row">
                        <button
                          type="button"
                          className="btn-primary"
                          disabled={groupBusy || !groupDraftName.trim()}
                          onClick={async () => {
                            if (!token || !groupDraftName.trim()) return
                            setGroupBusy(true)
                            setGroupMsg('')
                            try {
                              if (editingGroupId) {
                                const updated = await patchStockGroup(token, editingGroupId, {
                                  name: groupDraftName.trim(),
                                  description: groupDraftDesc.trim(),
                                  tickers: groupDraftTickers,
                                })
                                setStockGroups((prev) =>
                                  prev.map((g) => (g.id === updated.id ? updated : g)),
                                )
                              } else {
                                const created = await createStockGroup(token, {
                                  name: groupDraftName.trim(),
                                  description: groupDraftDesc.trim(),
                                  tickers: groupDraftTickers,
                                })
                                setStockGroups((prev) => [...prev, created])
                                setSelectedGroupIds((prev) => [...prev, created.id])
                              }
                              setGroupEditorOpen(false)
                              setEditingGroupId(null)
                              await refreshStockGroups(token)
                            } catch (err) {
                              setGroupMsg((err as Error).message)
                            } finally {
                              setGroupBusy(false)
                            }
                          }}
                        >
                          {groupBusy ? '保存中…' : '保存股票组'}
                        </button>
                        <button
                          type="button"
                          className="btn-secondary"
                          onClick={() => {
                            setGroupEditorOpen(false)
                            setEditingGroupId(null)
                            setGroupMsg('')
                          }}
                        >
                          取消
                        </button>
                        {editingGroupId && (
                          <button
                            type="button"
                            className="btn-danger"
                            disabled={groupBusy}
                            onClick={async () => {
                              if (!token || !editingGroupId) return
                              if (!window.confirm('确定删除该股票组？')) return
                              setGroupBusy(true)
                              try {
                                await deleteStockGroup(token, editingGroupId)
                                setSelectedGroupIds((prev) =>
                                  prev.filter((id) => id !== editingGroupId),
                                )
                                setGroupEditorOpen(false)
                                setEditingGroupId(null)
                                await refreshStockGroups(token)
                              } catch (err) {
                                setGroupMsg((err as Error).message)
                              } finally {
                                setGroupBusy(false)
                              }
                            }}
                          >
                            删除
                          </button>
                        )}
                      </div>
                    </div>
                  )}

                  <label className="field">
                    补充股票（可选）
                    <textarea
                      rows={2}
                      placeholder="额外代码或名称，逗号/空格/换行分隔；将与已选股票组合并"
                      value={customTickers}
                      onChange={(e) => setCustomTickers(e.target.value)}
                    />
                  </label>
                  <p className="muted tiny">
                    本次将使用{' '}
                    {selectedGroupIds.reduce((n, id) => {
                      const g = stockGroups.find((x) => x.id === id)
                      return n + (g?.tickers.length || 0)
                    }, 0) + customTickers.split(/[\s,，;；]+/).filter(Boolean).length}{' '}
                    个代码入口（保存后会去重规范化）
                  </p>
                </div>
              )}
            </fieldset>
            <label className="field">
              补充说明（可选）
              <textarea
                rows={3}
                placeholder="能量化条件会纳入筛选，例如：排除ST；收盘价大于10。主观表述（如情绪好、逻辑顺）只作备注，不参与入选。"
                value={screenNotes}
                onChange={(e) => setScreenNotes(e.target.value)}
                maxLength={4000}
              />
            </label>
            <label className="field checkbox-row">
              <input
                type="checkbox"
                checked={screenEnableResearchDebate}
                onChange={(e) => setScreenEnableResearchDebate(e.target.checked)}
              />
              对入选票启动多空辩论与风险门禁
            </label>
            {screenEnableResearchDebate && (
              <label className="field">
                辩论标的数量（Top-N，1–10）
                <input
                  type="number"
                  min={1}
                  max={10}
                  value={screenDebateTopN}
                  onChange={(e) =>
                    setScreenDebateTopN(
                      Math.max(1, Math.min(10, Number(e.target.value) || 5)),
                    )
                  }
                />
                <span className="muted tiny">
                  仅对命中质量最高的 N 只跑多视角/辩论/门禁，耗时与 LLM 成本会明显增加。
                </span>
              </label>
            )}
            <div className="row">
              <button
                type="submit"
                className="btn-primary"
                disabled={
                  screenBusy ||
                  screenVersionIds.length === 0 ||
                  !screenStart ||
                  !screenEnd ||
                  (screenUniverse === 'custom' &&
                    selectedGroupIds.length === 0 &&
                    !customTickers.trim())
                }
              >
                {screenBusy ? '选股中…' : '开始选股'}
              </button>
            </div>
          </form>
          {screenJobId && <JobStatusBar jobId={screenJobId} status={screenStatus} />}
          {screenError && <p className="msg-error">{screenError}</p>}
          {(universeNote || screenReport || screenNotesPlan?.source_text) && (
            <section className="result-block stack">
              {universeNote && (
                <p className="note-banner" role="status">
                  {universeNote}
                </p>
              )}
              {screenNotesPlan?.source_text && (
                <div className="notes-plan">
                  <h3 className="panel-title section">补充说明采纳情况</h3>
                  {(screenNotesPlan.applied_summaries?.length ?? 0) > 0 ? (
                    <>
                      <p className="muted tiny">已纳入筛选</p>
                      <ul>
                        {screenNotesPlan.applied_summaries!.map((item) => (
                          <li key={item}>{item}</li>
                        ))}
                      </ul>
                    </>
                  ) : (
                    <p className="muted tiny">没有可结构化的硬条件被纳入筛选。</p>
                  )}
                  {(screenNotesPlan.narrative?.length ?? 0) > 0 && (
                    <>
                      <p className="muted tiny">主观说明（未参与筛选）</p>
                      <ul>
                        {screenNotesPlan.narrative!.map((item) => (
                          <li key={item}>{item}</li>
                        ))}
                      </ul>
                    </>
                  )}
                  {(screenNotesPlan.unparsed?.length ?? 0) > 0 && (
                    <>
                      <p className="muted tiny">未能结构化（未参与筛选）</p>
                      <ul>
                        {screenNotesPlan.unparsed!.map((item) => (
                          <li key={item}>{item}</li>
                        ))}
                      </ul>
                    </>
                  )}
                </div>
              )}
              {screenReport && (
                <>
                  <h3 className="panel-title section">命中结果</h3>
                  {screenMatches.length > 0 ? (
                    <div className="table-wrap">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>代码</th>
                            <th>命中日期</th>
                            <th>Signal</th>
                            <th>风险门禁</th>
                          </tr>
                        </thead>
                        <tbody>
                          {screenMatches.map((match) => {
                            const research = match.research
                            let signalText = '—'
                            let gateText = '—'
                            if (research?.skipped) {
                              signalText = '未辩论'
                              gateText = '—'
                            } else if (research?.error) {
                              signalText = '失败'
                              gateText = research.error
                            } else if (research?.signal || research?.risk_gate) {
                              signalText =
                                research.signal?.value !== undefined &&
                                research.signal?.value !== null
                                  ? String(research.signal.value)
                                  : '—'
                              if (research.risk_gate) {
                                gateText = research.risk_gate.allowed
                                  ? '放行'
                                  : `阻断${
                                      research.risk_gate.blocked_reasons?.length
                                        ? `（${research.risk_gate.blocked_reasons.join('、')}）`
                                        : ''
                                    }`
                              }
                            }
                            return (
                              <tr key={match.ticker}>
                                <td>{match.ticker}</td>
                                <td>{match.hit_dates.join('、')}</td>
                                <td>{signalText}</td>
                                <td>{gateText}</td>
                              </tr>
                            )
                          })}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <p className="empty-state">无命中股票</p>
                  )}
                </>
              )}
            </section>
          )}
        </div>
      ) : view === 'backtest' ? (
        <div className="panel">
          <div className="panel-head">
            <h2 className="panel-title">策略回溯验证</h2>
            {backToHub}
          </div>
          <p className="page-intro">
            按分类勾选策略（勾选顺序=默认优先级；勾选整类时按列表顺序追加）。补充说明可写编排或备注。
          </p>
          <form className="section-block form-block" onSubmit={onBacktestSubmit}>
            <fieldset className="fieldset">
              <legend>策略（按勾选顺序优先）</legend>
              {strategies.length === 0 ? (
                <p className="empty-state">请先在「我的策略」中创建策略</p>
              ) : (
                <div className="category-picker">
                  {categoryGroups.map((group) => {
                    const versionIds = versionIdsInCategory(strategies, group.category)
                    const allSelected =
                      versionIds.length > 0 &&
                      versionIds.every((id) => backtestVersionIds.includes(id))
                    const someSelected = versionIds.some((id) => backtestVersionIds.includes(id))
                    const expanded = expandedBacktestCategories.includes(group.category)
                    return (
                      <div key={group.category} className="category-picker-group">
                        <div className="category-picker-head">
                          <input
                            type="checkbox"
                            aria-label={`选择分类 ${group.category}`}
                            checked={allSelected}
                            disabled={versionIds.length === 0}
                            ref={(el) => {
                              if (el) el.indeterminate = someSelected && !allSelected
                            }}
                            onChange={() =>
                              toggleCategoryVersionIds(
                                group.category,
                                backtestVersionIds,
                                setBacktestVersionIds,
                              )
                            }
                          />
                          <button
                            type="button"
                            className="category-chip-name"
                            onClick={() =>
                              toggleExpandedCategory(
                                group.category,
                                expandedBacktestCategories,
                                setExpandedBacktestCategories,
                              )
                            }
                          >
                            {group.category}
                            <span className="chip-count">{group.items.length}</span>
                            <span className="chip-meta">{expanded ? '收起' : '展开'}</span>
                          </button>
                        </div>
                        {expanded && (
                          <div className="chip-row wrap">
                            {group.items.map((strategy) =>
                              strategy.latest_version ? (
                                <label
                                  key={strategy.latest_version.id}
                                  className={`strategy-chip${backtestVersionIds.includes(strategy.latest_version.id) ? ' strategy-chip-selected' : ''}`}
                                >
                                  <input
                                    type="checkbox"
                                    checked={backtestVersionIds.includes(strategy.latest_version.id)}
                                    onChange={() =>
                                      toggleBacktestVersion(strategy.latest_version!.id)
                                    }
                                  />
                                  <span>
                                    {strategy.name}
                                    <span className="chip-meta">
                                      v{strategy.latest_version.version}
                                      {backtestVersionIds.includes(strategy.latest_version.id)
                                        ? ` · 优先级 ${backtestVersionIds.indexOf(strategy.latest_version.id) + 1}`
                                        : ''}
                                    </span>
                                  </span>
                                </label>
                              ) : null,
                            )}
                          </div>
                        )}
                      </div>
                    )
                  })}
                </div>
              )}
            </fieldset>
            <div className="params-row">
              <label className="field">
                股票代码或名称
                <input
                  placeholder="例如 600381 或 青海春天"
                  value={backtestTicker}
                  onChange={(e) => setBacktestTicker(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                开始日期
                <input
                  type="date"
                  value={backtestStart}
                  onChange={(e) => setBacktestStart(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                结束日期
                <input
                  type="date"
                  value={backtestEnd}
                  onChange={(e) => setBacktestEnd(e.target.value)}
                  required
                />
              </label>
            </div>
            <label className="field">
              补充说明（可选）
              <textarea
                rows={3}
                placeholder="可写编排（如：优先执行策略A再策略B），或备注、假设、风险偏好。不填则仅按勾选顺序裁决冲突。"
                value={backtestNotes}
                onChange={(e) => setBacktestNotes(e.target.value)}
              />
            </label>
            <div className="row">
              <button
                type="submit"
                className="btn-primary"
                disabled={backtestBusy || backtestVersionIds.length === 0 || !backtestTicker.trim()}
              >
                {backtestBusy ? '回测中…' : '开始回溯验证'}
              </button>
            </div>
          </form>
          {backtestJobId && <JobStatusBar jobId={backtestJobId} status={backtestStatus} />}
          {backtestError && <p className="msg-error">{backtestError}</p>}
          {(backtestDirection || backtestSummary || backtestReport) && (
            <section className="result-block stack">
              {backtestDirection && (
                <p className="note-banner ok" role="status">
                  策略区间结果：{backtestDirection}
                  {backtestReturn != null ? `（${(backtestReturn * 100).toFixed(2)}%）` : ''}
                </p>
              )}
              {backtestSummary && <p className="msg">{backtestSummary}</p>}
              {promotion?.draft_patch && (
                <div className="notes-plan stack">
                  <h3 className="panel-title section">归因升版</h3>
                  <p className="muted tiny">
                    主策略补丁草案（状态：{promotion.draft_patch.status}
                    {promotion.eval_set_id ? ` · 评测集 ${promotion.eval_set_id}` : ''}
                    ）
                  </p>
                  {(promotion.attribution?.drivers?.length ?? 0) > 0 && (
                    <>
                      <p className="muted tiny">归因驱动</p>
                      <ul>
                        {promotion.attribution!.drivers!.slice(0, 8).map((d) => (
                          <li key={`${d.code}-${d.detail}`}>
                            [{d.code}] {d.detail}
                          </li>
                        ))}
                      </ul>
                    </>
                  )}
                  {(promotion.draft_patch.diff_summary?.length ?? 0) > 0 && (
                    <>
                      <p className="muted tiny">变更摘要</p>
                      <ul>
                        {promotion.draft_patch.diff_summary!.map((item) => (
                          <li key={item}>{item}</li>
                        ))}
                      </ul>
                    </>
                  )}
                  {promotion.draft_patch.rationale && (
                    <p className="msg">{promotion.draft_patch.rationale}</p>
                  )}
                  {(promotion.draft_patch.status === 'pending' ||
                    promotion.draft_patch.status === 'edited') && (
                    <>
                      <label className="field">
                        changelog
                        <input
                          value={promoChangelog}
                          onChange={(e) => setPromoChangelog(e.target.value)}
                        />
                      </label>
                      <label className="field">
                        拟升版规则 JSON（可改）
                        <textarea
                          rows={8}
                          value={promoRulesText}
                          onChange={(e) => setPromoRulesText(e.target.value)}
                        />
                      </label>
                      <div className="row">
                        <button
                          type="button"
                          className="btn-secondary"
                          disabled={promoBusy}
                          onClick={async () => {
                            if (!token || !backtestJobId) return
                            setPromoBusy(true)
                            setPromoMsg('')
                            try {
                              const rules = JSON.parse(promoRulesText) as Record<
                                string,
                                unknown
                              >
                              const next = await patchPromotionDraft(token, backtestJobId, {
                                proposedRulesJson: rules,
                                changelog: promoChangelog,
                              })
                              setPromotion(next)
                              setPromoMsg('草稿已保存')
                            } catch (err) {
                              setPromoMsg((err as Error).message)
                            } finally {
                              setPromoBusy(false)
                            }
                          }}
                        >
                          保存修改
                        </button>
                        <button
                          type="button"
                          className="btn-ghost dark"
                          disabled={promoBusy}
                          onClick={async () => {
                            if (!token || !backtestJobId) return
                            setPromoBusy(true)
                            setPromoMsg('')
                            try {
                              const next = await rejectPromotion(token, backtestJobId)
                              setPromotion(next)
                              setPromoMsg('已拒绝升版')
                            } catch (err) {
                              setPromoMsg((err as Error).message)
                            } finally {
                              setPromoBusy(false)
                            }
                          }}
                        >
                          拒绝
                        </button>
                        <button
                          type="button"
                          className="btn-primary"
                          disabled={promoBusy}
                          onClick={async () => {
                            if (!token || !backtestJobId) return
                            setPromoBusy(true)
                            setPromoMsg('')
                            try {
                              // Persist current editor text first if JSON valid
                              try {
                                const rules = JSON.parse(promoRulesText) as Record<
                                  string,
                                  unknown
                                >
                                await patchPromotionDraft(token, backtestJobId, {
                                  proposedRulesJson: rules,
                                  changelog: promoChangelog,
                                })
                              } catch {
                                /* accept will use last saved draft */
                              }
                              const res = await acceptPromotion(token, backtestJobId)
                              setPromoMsg(
                                `已升版 v${res.version}，正在跑评测集对比…`,
                              )
                              await loadPromotion(backtestJobId)
                              void listStrategies(token).then(setStrategies).catch(() => {})
                            } catch (err) {
                              setPromoMsg((err as Error).message)
                            } finally {
                              setPromoBusy(false)
                            }
                          }}
                        >
                          采纳升版
                        </button>
                      </div>
                    </>
                  )}
                  {promotion.accepted_version_id && (
                    <p className="note-banner ok" role="status">
                      已采纳新版本 `{promotion.accepted_version_id}`
                      {promotion.eval_job_id ? ` · 评测任务 ${promotion.eval_job_id}` : ''}
                    </p>
                  )}
                  {evalSummary && (
                    <div className="table-wrap">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>评测</th>
                            <th>旧版均收益</th>
                            <th>新版均收益</th>
                            <th>差额</th>
                            <th>成功用例</th>
                          </tr>
                        </thead>
                        <tbody>
                          <tr>
                            <td>{evalSummary.eval_set_id || 'default'}</td>
                            <td>
                              {evalSummary.old_avg_return != null
                                ? `${(evalSummary.old_avg_return * 100).toFixed(2)}%`
                                : '—'}
                            </td>
                            <td>
                              {evalSummary.new_avg_return != null
                                ? `${(evalSummary.new_avg_return * 100).toFixed(2)}%`
                                : '—'}
                            </td>
                            <td>
                              {evalSummary.avg_delta_return != null
                                ? `${(evalSummary.avg_delta_return * 100).toFixed(2)}%`
                                : '—'}
                            </td>
                            <td>
                              {evalSummary.cases_ok ?? '—'}/{evalSummary.cases_total ?? '—'}
                              {evalSummary.pit_approx ? ' · pit_approx' : ''}
                            </td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                  )}
                  {promoMsg && <p className="muted tiny">{promoMsg}</p>}
                </div>
              )}
              {backtestReport && (
                <div className="report report-card">
                  <ReactMarkdown>{backtestReport.report_markdown}</ReactMarkdown>
                </div>
              )}
            </section>
          )}
        </div>
      ) : (
        <div className="panel limit-up-panel">
          <div className="panel-head">
            <h2 className="panel-title">涨停聚焦</h2>
            {backToHub}
          </div>
          <p className="page-intro">
            连板天梯按交易日与板数排列，历史数据永久保存、逐日累积，不会随日期滚动删除。点击格子可写备注（绿点表示已备注）。打开/刷新后自动同步到股票组「连板股」。
          </p>
          <div className="row tight limit-up-toolbar">
            <span className="chip-meta">
              {limitUpLadder?.as_of
                ? `截至 ${limitUpLadder.as_of} · 已存 ${limitUpLadder.days.length} 个交易日`
                : '尚未加载'}
            </span>
            <button
              type="button"
              className="btn-secondary btn-sm"
              disabled={limitUpBusy || !token}
              onClick={() => void loadLimitUp(true)}
            >
              {limitUpBusy ? '加载中…' : '刷新数据'}
            </button>
          </div>
          <div className="limit-up-search">
            <input
              type="search"
              value={limitUpQuery}
              placeholder="搜索股票名称或代码，查看它的涨停情况"
              aria-label="搜索涨停股票"
              onChange={(e) => setLimitUpQuery(e.target.value)}
            />
            {limitUpQuery && (
              <button type="button" className="btn-ghost dark btn-sm" onClick={() => setLimitUpQuery('')}>
                清除
              </button>
            )}
          </div>
          {limitUpError && (
            <p className="note-banner bad" role="alert">
              {limitUpError}
            </p>
          )}
          {limitUpMsg && !limitUpError && (
            <p className="note-banner ok" role="status">
              {limitUpMsg}
            </p>
          )}
          {limitUpView?.searching && limitUpView.stocks.length > 0 && (
            <ul className="limit-up-hits" aria-label="搜索结果汇总">
              {limitUpView.stocks.slice(0, 10).map((stock) => (
                <li key={stock.ticker}>
                  <strong>{stock.name}</strong>
                  <span className="limit-up-modal-code">{stock.ticker}</span>
                  <span>
                    涨停 {stock.hits.length} 次：
                    {stock.hits
                      .map((h, i, all) => {
                        const month = Number(h.date.slice(5, 7))
                        const newMonth = i === 0 || Number(all[i - 1]!.date.slice(5, 7)) !== month
                        return `${newMonth ? `${month}月` : ''}${Number(h.date.slice(8))}号${h.board > 1 ? `（${h.board}板）` : ''}`
                      })
                      .join('、')}
                  </span>
                </li>
              ))}
              {limitUpView.stocks.length > 10 && (
                <li className="muted tiny">另有 {limitUpView.stocks.length - 10} 只匹配的股票，请输入更完整的名称</li>
              )}
            </ul>
          )}
          {limitUpView?.searching && limitUpView.stocks.length === 0 && limitUpLadder && limitUpLadder.days.length > 0 ? (
            <p className="empty-state">
              未找到「{limitUpQuery.trim()}」在已存 {limitUpLadder.days.length} 个交易日内的涨停记录
            </p>
          ) : limitUpLadder && limitUpLadder.days.length > 0 && limitUpView ? (
            <div className="limit-up-scroll">
              <table className="limit-up-table">
                <thead>
                  <tr>
                    <th className="limit-up-corner">板</th>
                    {limitUpView.days.map((day) => (
                      <th key={day.date}>{day.date.slice(5)}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {limitUpView.boards.map((board) => {
                    return (
                      <tr key={board}>
                        <th scope="row">{board}板</th>
                        {limitUpView.days.map((day) => {
                          const cells = day.entries.filter((e) => e.display_board === board)
                          return (
                            <td key={`${day.date}-${board}`}>
                              <div className="limit-up-cell-stack">
                                {cells.map((entry) => (
                                  <button
                                    key={`${day.date}-${entry.ticker}`}
                                    type="button"
                                    className="limit-up-chip"
                                    title={`${entry.ticker} ${entry.name}${entry.has_note ? '（有备注）' : ''}，点击编辑备注`}
                                    onClick={() => void openLimitUpCell(day.date, entry)}
                                  >
                                    <span className="limit-up-chip-name">
                                      {entry.name || entry.ticker}
                                    </span>
                                    {entry.has_note && (
                                      <span
                                        className="note-dot"
                                        role="img"
                                        aria-label="该格子有备注"
                                      />
                                    )}
                                  </button>
                                ))}
                              </div>
                            </td>
                          )
                        })}
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="empty-state">
              {limitUpBusy ? '正在拉取涨停池…' : '暂无连板数据，点击「刷新数据」重试'}
            </p>
          )}

          {limitUpCell &&
            createPortal(
            <div
              className="limit-up-modal-backdrop"
              onMouseDown={(e) => {
                if (e.target === e.currentTarget && !limitUpNoteBusy) closeLimitUpEditor()
              }}
            >
              <div
                className="limit-up-modal"
                role="dialog"
                aria-modal="true"
                aria-label={`编辑备注 ${limitUpCell.name}`}
              >
                <div className="limit-up-modal-head">
                  <div>
                    <h3 className="limit-up-modal-title">
                      {limitUpCell.name || limitUpCell.ticker}
                      <span className="limit-up-modal-code">{limitUpCell.ticker}</span>
                    </h3>
                    <p className="limit-up-modal-meta">
                      {limitUpCell.trade_date} · {limitUpCell.board_count}板
                      {limitUpCell.industry ? ` · ${limitUpCell.industry}` : ''}
                    </p>
                  </div>
                  <button
                    type="button"
                    className="btn-ghost dark btn-sm"
                    disabled={limitUpNoteBusy}
                    onClick={closeLimitUpEditor}
                    aria-label="关闭"
                  >
                    ✕
                  </button>
                </div>
                <label className="field">
                  备注
                  <textarea
                    rows={7}
                    autoFocus
                    value={limitUpNoteText}
                    disabled={limitUpNoteLoading || limitUpNoteBusy}
                    onChange={(e) => setLimitUpNoteText(e.target.value)}
                    placeholder={
                      limitUpNoteLoading
                        ? '加载备注中…'
                        : '记录题材、接力逻辑或风险点；保存后该格子右侧会出现绿点'
                    }
                  />
                </label>
                {limitUpModalError && <p className="msg-error">{limitUpModalError}</p>}
                <div className="limit-up-modal-actions">
                  <button
                    type="button"
                    className="btn-primary btn-sm"
                    disabled={limitUpNoteLoading || limitUpNoteBusy}
                    onClick={() => void saveLimitUpNote(false)}
                  >
                    {limitUpNoteBusy ? '保存中…' : '保存'}
                  </button>
                  {limitUpNoteHad && (
                    <button
                      type="button"
                      className="btn-danger btn-sm"
                      disabled={limitUpNoteLoading || limitUpNoteBusy}
                      onClick={() => void saveLimitUpNote(true)}
                    >
                      删除备注
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn-ghost dark btn-sm"
                    disabled={limitUpNoteBusy}
                    onClick={closeLimitUpEditor}
                  >
                    取消
                  </button>
                </div>
              </div>
            </div>,
            document.body,
            )}
        </div>
      )}

      <footer className="footer">研究/教育用途，非投资建议</footer>
    </div>
  )
}
