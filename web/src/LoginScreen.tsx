import { useState } from 'react'
import type { FormEvent } from 'react'
import { login, register } from './api'
import './App.css'

/** The single entry point for both systems: the token's role decides which one opens. */
export default function LoginScreen({ onLoggedIn }: { onLoggedIn: (token: string, username: string) => void }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [inviteCode, setInviteCode] = useState('')
  const [authError, setAuthError] = useState('')
  const [authInfo, setAuthInfo] = useState('')

  const onLogin = async (e: FormEvent) => {
    e.preventDefault()
    setAuthError('')
    setAuthInfo('')
    try {
      const name = username.trim()
      onLoggedIn(await login(name, password), name)
    } catch (err) {
      setAuthError((err as Error).message)
    }
  }

  const onRegister = async () => {
    setAuthError('')
    setAuthInfo('')
    try {
      await register(username.trim(), password, inviteCode.trim())
      setAuthInfo('注册成功，请登录')
    } catch (err) {
      setAuthError((err as Error).message)
    }
  }

  return (
    <div className="app-shell">
      <h1 className="brand">Finance Agent</h1>
      <p className="brand-sub">A 股研究助手：策略沉淀、单标分析与选股筛选。</p>
      <div className="panel">
        <form className="auth-form" onSubmit={onLogin}>
          <label className="field">
            用户名
            <input
              type="text"
              placeholder="3–32 位，无字符限制"
              autoComplete="username"
              minLength={3}
              maxLength={32}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              required
            />
          </label>
          <label className="field">
            密码
            <input
              type="password"
              placeholder="至少 8 位"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </label>
          <label className="field">
            邀请码（仅注册需要）
            <input
              type="text"
              placeholder="由已有用户生成的一次性邀请码"
              autoComplete="off"
              value={inviteCode}
              onChange={(e) => setInviteCode(e.target.value.toUpperCase())}
              maxLength={32}
            />
          </label>
          <div className="auth-actions">
            <button type="submit" className="btn-primary">
              登录
            </button>
            <button type="button" className="btn-secondary" onClick={onRegister}>
              注册
            </button>
          </div>
          <p className="auth-hint">本站为邀请制：没有有效邀请码无法注册。</p>
          {authError && <p className="msg-error">{authError}</p>}
          {authInfo && <p className="msg-ok">{authInfo}</p>}
        </form>
      </div>
    </div>
  )
}
