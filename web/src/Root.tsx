import { lazy, Suspense, useState } from 'react'
import App from './App'
import LoginScreen from './LoginScreen'
import { NAME_KEY, TOKEN_KEY, tokenRole } from './auth'

// 管理员系统独立成单独的代码包，普通用户永远不会下载它。
const AdminApp = lazy(() => import('./AdminApp'))

export default function Root() {
  const [token, setToken] = useState<string | null>(() => localStorage.getItem(TOKEN_KEY))
  const [name, setName] = useState(() => localStorage.getItem(NAME_KEY) ?? '')

  const onLoggedIn = (t: string, username: string) => {
    localStorage.setItem(TOKEN_KEY, t)
    localStorage.setItem(NAME_KEY, username)
    setName(username)
    setToken(t)
  }
  const onLogout = () => {
    localStorage.removeItem(TOKEN_KEY)
    localStorage.removeItem(NAME_KEY)
    setToken(null)
  }

  if (!token) return <LoginScreen onLoggedIn={onLoggedIn} />
  if (tokenRole(token) === 'admin') {
    return (
      <Suspense fallback={<div className="app-shell">加载中…</div>}>
        <AdminApp token={token} username={name} onLogout={onLogout} />
      </Suspense>
    )
  }
  return <App token={token} onLogout={onLogout} />
}
