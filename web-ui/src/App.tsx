import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { Tag } from 'antd'
import {
  AppstoreOutlined,
  RocketOutlined,
  SettingOutlined,
  ExperimentOutlined,
  ControlOutlined,
  InfoCircleOutlined,
  SafetyCertificateOutlined,
} from '@ant-design/icons'
import DashboardPage from './pages/DashboardPage'
import ConfigPage from './pages/ConfigPage'
import CustomPage from './pages/CustomPage'
import AboutPage from './pages/AboutPage'
import TaskPage from './pages/TaskPage'
import AiPage from './pages/AiPage'
import { getHealth } from './api'

type PageKey = 'dashboard' | 'config' | 'custom' | 'task' | 'ai' | 'about'

const NAV: { key: PageKey; label: string; desc: string; icon: ReactNode }[] = [
  { key: 'dashboard', label: '首页', desc: '看进度、看状态', icon: <AppstoreOutlined /> },
  { key: 'task', label: '开始抢票', desc: '一键开抢', icon: <RocketOutlined /> },
  { key: 'config', label: '设置', desc: '演出 / 手机 / 时间', icon: <SettingOutlined /> },
  { key: 'custom', label: '自定义', desc: '调手速、慢慢试', icon: <ControlOutlined /> },
  { key: 'ai', label: '识别增强', desc: '可选，不影响抢票', icon: <ExperimentOutlined /> },
  { key: 'about', label: '关于', desc: '作者与致谢', icon: <InfoCircleOutlined /> },
]

const TITLES: Record<PageKey, { title: string; sub: string }> = {
  dashboard: { title: '首页', sub: '三步就能开抢，先看看现在准备到哪一步' },
  task: { title: '开始抢票', sub: '到点自动点进支付页，付款永远由你自己完成' },
  config: { title: '设置', sub: '只填必填项也能跑，其余保持默认即可' },
  custom: { title: '自定义', sub: '抢票节奏这类需要反复试的参数都放这里' },
  ai: { title: '识别增强', sub: '可选能力：装了能让脚本更会认按钮，不装也能抢票' },
  about: { title: '关于', sub: '作者、用法、免责与致谢' },
}

function useClock() {
  const [now, setNow] = useState(new Date())
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 1000)
    return () => window.clearInterval(id)
  }, [])
  return now
}

export default function App() {
  const [page, setPage] = useState<PageKey>(() => {
    const hash = window.location.hash.replace('#', '')
    return (['dashboard', 'config', 'custom', 'task', 'ai', 'about'] as PageKey[]).includes(hash as PageKey)
      ? (hash as PageKey)
      : 'dashboard'
  })
  const [backendOnline, setBackendOnline] = useState<boolean | null>(null)
  const [busy, setBusy] = useState(false)
  const now = useClock()

  // 用地址栏 #task 这类锚点记住当前页，刷新不会跳回首页，也方便直接分享某一页
  const go = (key: PageKey) => {
    setPage(key)
    if (window.location.hash !== `#${key}`) {
      window.history.replaceState(null, '', `#${key}`)
    }
  }

  useEffect(() => {
    const onHash = () => {
      const hash = window.location.hash.replace('#', '')
      if ((['dashboard', 'config', 'custom', 'task', 'ai', 'about'] as PageKey[]).includes(hash as PageKey)) {
        setPage(hash as PageKey)
      }
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  useEffect(() => {
    let cancelled = false
    const tick = async () => {
      try {
        const h = await getHealth()
        if (!cancelled) {
          setBackendOnline(h?.status === 'ok')
          setBusy(!!h?.busy)
        }
      } catch {
        if (!cancelled) {
          setBackendOnline(false)
          setBusy(false)
        }
      }
    }
    tick()
    const id = window.setInterval(tick, 4000)
    return () => {
      cancelled = true
      window.clearInterval(id)
    }
  }, [])

  const content = useMemo(() => {
    switch (page) {
      case 'config':
        return <ConfigPage />
      case 'custom':
        return <CustomPage />
      case 'about':
        return <AboutPage />
      case 'task':
        return <TaskPage />
      case 'ai':
        return <AiPage />
      default:
        return <DashboardPage onNavigate={go} />
    }
  }, [page])

  const head = TITLES[page]

  return (
    <div className="app-shell">
      <aside className="app-sider">
        <div className="brand">
          <div className="brand-mark">票</div>
          <div className="brand-text">
            <b>大麦抢票助手</b>
            <span>手机 ADB · 网页控制</span>
          </div>
        </div>

        <nav className="app-nav">
          {NAV.map((item) => (
            <button
              key={item.key}
              type="button"
              className={`nav-item${page === item.key ? ' active' : ''}`}
              onClick={() => go(item.key)}
            >
              <span className="nav-icon">{item.icon}</span>
              <span className="nav-text">
                <b>{item.label}</b>
                <i>{item.desc}</i>
              </span>
            </button>
          ))}
        </nav>

        <div className="sider-foot">
          <div className="sider-tip">
            <SafetyCertificateOutlined />
            <div>
              <b>只帮你点到支付页</b>
              <span>不点付款、不绕验证码、不改包。付款永远由你自己完成。</span>
            </div>
          </div>
        </div>
      </aside>

      <main className="app-main">
        <header className="app-header">
          <div className="header-title">
            <h1>{head.title}</h1>
            <p>{head.sub}</p>
          </div>
          <div className="header-status">
            <span className="clock">{now.toLocaleTimeString('zh-CN', { hour12: false })}</span>
            <Tag className="status-pill" color={backendOnline ? 'success' : backendOnline === null ? 'default' : 'error'}>
              {backendOnline === null ? '连接中' : backendOnline ? '服务在线' : '服务离线'}
            </Tag>
            <Tag className="status-pill" color={busy ? 'processing' : 'default'}>
              {busy ? '任务运行中' : '空闲'}
            </Tag>
          </div>
        </header>

        <div className="page-body">{content}</div>
      </main>
    </div>
  )
}
