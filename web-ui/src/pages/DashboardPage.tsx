import { useEffect, useMemo, useState } from 'react'
import { Button, Card, Space, Tag, Typography } from 'antd'
import {
  RocketOutlined,
  SettingOutlined,
  MobileOutlined,
  ClockCircleOutlined,
  ReloadOutlined,
  CheckCircleFilled,
  ArrowRightOutlined,
} from '@ant-design/icons'
import {
  getConfig,
  getDeviceStatus,
  getHealth,
  getTicketLogs,
  getTimeStatus,
  getRuns,
  getSchedule,
  type DeviceInfo,
  type LogEntry,
  type RunRecord,
  type ScheduleStatus,
  type TaskSnapshot,
  type TimeStatus,
} from '../api'

interface Props {
  onNavigate: (key: 'dashboard' | 'config' | 'task' | 'ai') => void
}

const levelColor: Record<string, string> = {
  INFO: 'log-INFO',
  DEBUG: 'log-DEBUG',
  WARNING: 'log-WARNING',
  ERROR: 'log-ERROR',
  SYSTEM: 'log-SYSTEM',
  AI: 'log-AI',
  SUCCESS: 'log-SUCCESS',
}

/** 解析配置里的开售时间，兼容 2026-12-31 20:00 / 12-31 20:00 两种写法 */
function parseSaleTime(text?: string): number | null {
  if (!text) return null
  const raw = String(text).trim().replace(/\//g, '-')
  let normalized = raw
  if (/^\d{2}-\d{2}\s+\d{2}:\d{2}/.test(raw)) {
    normalized = `${new Date().getFullYear()}-${raw}`
  }
  const stamp = new Date(normalized.replace(' ', 'T')).getTime()
  return Number.isNaN(stamp) ? null : stamp
}

function fmtClock(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  const pad = (n: number) => String(n).padStart(2, '0')
  return h > 0 ? `${pad(h)}:${pad(m)}:${pad(sec)}` : `${pad(m)}:${pad(sec)}`
}

/** 剩余秒数：优先用后端 meta.remaining（已按 NTP 校准），再按本地时间自然递减 */
function remainingOf(task: TaskSnapshot | null, saleStamp: number | null, now: number): number | null {
  const meta = task?.meta || {}
  const serverTime = (task?.server_time || 0) * 1000
  if (typeof meta.remaining === 'number') {
    const since = serverTime ? Math.max(0, (now - serverTime) / 1000) : 0
    return Math.max(0, meta.remaining - since)
  }
  if (saleStamp) return (saleStamp - now) / 1000
  return null
}

export default function DashboardPage({ onNavigate }: Props) {
  const [task, setTask] = useState<TaskSnapshot | null>(null)
  const [device, setDevice] = useState<DeviceInfo | null>(null)
  const [time, setTime] = useState<TimeStatus | null>(null)
  const [config, setConfig] = useState<any>(null)
  const [backendOk, setBackendOk] = useState<boolean | null>(null)
  const [runs, setRuns] = useState<RunRecord[]>([])
  const [schedule, setSchedule] = useState<ScheduleStatus | null>(null)
  const [error, setError] = useState('')
  const [now, setNow] = useState(Date.now())

  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 500)
    return () => window.clearInterval(id)
  }, [])

  const refresh = async () => {
    setError('')
    try {
      const [h, t, d, ts, cfg, runRes, sch] = await Promise.all([
        getHealth(),
        getTicketLogs(0),
        getDeviceStatus().catch(() => null),
        getTimeStatus().catch(() => null),
        getConfig().catch(() => null),
        getRuns(5).catch(() => null),
        getSchedule().catch(() => null),
      ])
      setBackendOk(h?.status === 'ok')
      setTask(t)
      setDevice(d?.device || null)
      setTime(ts)
      setConfig(cfg)
      setRuns(runRes?.items || [])
      setSchedule(sch)
    } catch (e: any) {
      setBackendOk(false)
      setError(e?.message || '连不上本地服务，请确认 python web_server.py 还在运行')
    }
  }

  useEffect(() => {
    refresh()
    const id = window.setInterval(refresh, 8000)
    return () => window.clearInterval(id)
  }, [])

  const mobile = config?.mobile || {}
  const acc = config?.accounts?.acc_primary || Object.values(config?.accounts || {})[0] || ({} as any)
  const eventUrl: string = (acc as any)?.target?.event_url || ''
  const saleText: string = mobile.sale_time || ''
  const saleStamp = useMemo(() => parseSaleTime(saleText), [saleText])

  const status = String(task?.status || 'idle')
  const meta = task?.meta || {}
  const running = status === 'running'
  const remaining = remainingOf(task, saleStamp, now)
  const recentLogs: LogEntry[] = (task?.logs || []).slice(-10)

  const step1Done = !!eventUrl && !!saleText
  const step2Done = !!device?.ok
  const current = running ? 2 : !step1Done ? 0 : !step2Done ? 1 : 2

  const headline = running
    ? String(meta.stage || '正在准备')
    : status === 'completed'
      ? '上一轮已完成'
      : status === 'error'
        ? '上一轮没成功'
        : '还没开始'

  const countdown = (() => {
    if (running && meta.stage === '开售出手') return { text: '正在抢', cls: 'hero-count live' }
    if (remaining === null) return { text: '还没设置开售时间', cls: 'hero-count small' }
    if (remaining <= 0) return { text: '已开售', cls: 'hero-count live' }
    return { text: fmtClock(remaining), cls: 'hero-count' }
  })()

  return (
    <>
      {error && (
        <div className="result-banner bad" style={{ marginBottom: 14 }}>
          <div>
            <b>连不上本地服务</b>
            <div>{error}</div>
          </div>
          <Button size="small" onClick={refresh}>
            重试
          </Button>
        </div>
      )}

      <section className="hero">
        <div className="hero-main">
          <div>
            <div className="hero-label">
              {running ? '当前状态' : remaining === null ? '开始之前' : remaining > 0 ? '距离开售还有' : '已开售'}
            </div>
            <div className={countdown.cls}>{countdown.text}</div>
            <div className="hero-sub">
              {schedule?.state === 'waiting'
                ? `已预约 · ${schedule.message}`
                : running
                  ? `${headline}${meta.next_in !== undefined ? ` · 下次刷新 ${meta.next_in} 秒后` : ''}`
                  : saleText
                    ? `${saleText} 开售 · ${eventUrl ? '演出已设置' : '还没填演出链接'}`
                    : '还没填开售时间，去设置里补上才能准点出手'}
            </div>
          </div>
          <div className="hero-actions">
            <Button icon={<SettingOutlined />} onClick={() => onNavigate('config')}>
              {step1Done ? '检查设置' : '先填演出和时间'}
            </Button>
            <Button type="primary" icon={<RocketOutlined />} onClick={() => onNavigate('task')}>
              {running ? '查看抢票进度' : '去开始抢票'}
            </Button>
          </div>
        </div>
      </section>

      <div className="step-cards">
        {[
          {
            title: '① 填演出和开售时间',
            desc: step1Done ? `${saleText}` : '必填：演出链接 + 开售时间',
            done: step1Done,
            go: 'config' as const,
          },
          {
            title: '② 连上手机',
            desc: step2Done ? `${device?.serial || '已连接'} · ${device?.resolution || ''}` : '数据线连电脑 + 打开 USB 调试',
            done: step2Done,
            go: 'config' as const,
          },
          {
            title: '③ 点开始抢票',
            desc: '到点自动点到支付页，付款由你手动完成',
            done: status === 'completed',
            go: 'task' as const,
          },
        ].map((step, idx) => (
          <button
            key={step.title}
            type="button"
            className={`step-card${step.done ? ' done' : ''}${idx === current ? ' current' : ''}`}
            onClick={() => onNavigate(step.go)}
          >
            <span className="step-no">{step.done ? <CheckCircleFilled /> : idx + 1}</span>
            <span className="step-body">
              <b>{step.title}</b>
              <span>{step.desc}</span>
            </span>
          </button>
        ))}
      </div>

      <div className="metric-grid">
        <div className="metric-card">
          <div className="metric-label">
            <MobileOutlined /> 手机
          </div>
          <div className="metric-value">
            {device?.ok ? '已连接' : '未连接'}
            <span className="metric-note">{device?.resolution || ''}</span>
          </div>
          <div className="metric-sub">{device?.serial || '用数据线连电脑并打开 USB 调试'}</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">
            <ClockCircleOutlined /> 时间偏差
          </div>
          <div className="metric-value">
            {time?.ok ? `${time.offset > 0 ? '+' : ''}${Number(time.offset).toFixed(2)}s` : '未校时'}
            <span className="metric-note">{time?.source || '本机'}</span>
          </div>
          <div className="metric-sub">
            {time?.ok ? '开抢时会自动补偿这个偏差' : '建议在设置里开启自动对时'}
          </div>
        </div>
        <div className="metric-card">
          <div className="metric-label">当前任务</div>
          <div className="metric-value">
            <Tag
              color={running ? 'processing' : status === 'completed' ? 'success' : status === 'error' ? 'error' : 'default'}
              style={{ marginInlineEnd: 0 }}
            >
              {running ? '抢票中' : status === 'completed' ? '已完成' : status === 'error' ? '出错' : '空闲'}
            </Tag>
            <span className="metric-note">{task?.progress ?? 0}%</span>
          </div>
          <div className="metric-sub">{backendOk === false ? '后端离线' : task?.message || '等待开始'}</div>
        </div>
      </div>

      <div className="dash-bottom">
        <Card
          title="最近日志"
          extra={
            <Space size={4}>
              <Button type="text" size="small" icon={<ReloadOutlined />} onClick={refresh} />
              <Button type="link" size="small" onClick={() => onNavigate('task')}>
                全部 <ArrowRightOutlined />
              </Button>
            </Space>
          }
        >
          <div className="log-terminal log-terminal-sm">
            {recentLogs.length === 0 && <div className="muted">还没有运行记录，去「开始抢票」点一下按钮试试</div>}
            {recentLogs.map((log, idx) => (
              <div className="log-line" key={idx}>
                <span className="log-time">[{log.ts || '--:--:--'}]</span>
                <span className={levelColor[log.level] || 'log-INFO'}>[{log.level}] </span>
                {log.message}
              </div>
            ))}
          </div>
        </Card>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <Card title="这次抢什么" className="card-pad-sm">
            <div className="metric-sub" style={{ marginTop: 0 }}>
              <div>
                <span className="muted">演出</span>
                <div style={{ color: '#1f2329', wordBreak: 'break-all' }}>
                  {eventUrl ? eventUrl.replace(/\?.*$/, '') : '未填写'}
                </div>
              </div>
              <div style={{ marginTop: 10 }}>
                <span className="muted">开售时间</span>
                <div style={{ color: '#1f2329' }}>{saleText || '未填写'}</div>
              </div>
              <div style={{ marginTop: 10 }}>
                <span className="muted">票价优先级</span>
                <div style={{ color: '#1f2329' }}>
                  {(mobile.tier_priority || []).join(' → ') || '取页面第一个能买的'}
                </div>
              </div>
              <div style={{ marginTop: 10 }}>
                <span className="muted">场次优先级</span>
                <div style={{ color: '#1f2329' }}>
                  {(mobile.session_priority || []).join(' → ') || '取页面第一个能买的'}
                </div>
              </div>
            </div>
            <Typography.Paragraph className="hint" style={{ marginTop: 12, marginBottom: 0 }}>
              想改这些？点左侧「设置」。改完记得保存。
            </Typography.Paragraph>
          </Card>

          <Card title="最近 5 次战绩" className="card-pad-sm">
            {runs.length === 0 ? (
              <div className="muted">还没有真实运行记录。抢过一次后，这里会留下结果，方便回看。</div>
            ) : (
              <div className="run-list">
                {runs.map((run, idx) => (
                  <div className="run-item" key={`${run.task_id}-${idx}`}>
                    <span className={`run-dot ${run.status}`} />
                    <div className="run-body">
                      <b>
                        {run.dry_run ? '演练' : run.status === 'completed' ? '成功' : run.status === 'stopped' ? '手动停止' : '失败'}
                        <em>{run.ended_at || ''}</em>
                      </b>
                      <span title={run.message}>{run.message || '—'}</span>
                    </div>
                    <i>{run.duration ? `${Math.round(run.duration)}s` : ''}</i>
                  </div>
                ))}
              </div>
            )}
          </Card>
        </div>
      </div>
    </>
  )
}
