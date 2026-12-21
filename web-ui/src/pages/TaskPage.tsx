import { useEffect, useMemo, useRef, useState } from 'react'
import { App, Button, Card, Divider, Image, Progress, Space, Switch, Tag } from 'antd'
import {
  PlayCircleOutlined,
  PauseCircleOutlined,
  ClearOutlined,
  MobileOutlined,
  ReloadOutlined,
  ScanOutlined,
  ThunderboltOutlined,
  CheckCircleFilled,
  CloseCircleFilled,
  ExperimentOutlined,
  ClockCircleOutlined,
  BellOutlined,
  EyeOutlined,
} from '@ant-design/icons'
import {
  getTicketLogs,
  startTicket,
  stopTicket,
  resetTicket,
  getDeviceStatus,
  getConfig,
  probeDevice,
  deviceShotUrl,
  checkEnv,
  getTimeStatus,
  getSchedule,
  setSchedule,
  cancelSchedule,
  ackNotify,
  type DeviceInfo,
  type LogEntry,
  type ScheduleStatus,
  type TaskSnapshot,
} from '../api'

const levelColor: Record<string, string> = {
  INFO: 'log-INFO',
  DEBUG: 'log-DEBUG',
  WARNING: 'log-WARNING',
  ERROR: 'log-ERROR',
  SYSTEM: 'log-SYSTEM',
  AI: 'log-AI',
  SUCCESS: 'log-SUCCESS',
}

/** 「只看关键」保留的内容：非普通等级的日志，或带这些关键词的 INFO */
const KEY_WORDS = ['开售', '补点', '拦截', '验证码', '售罄', '排队', '限购', '支付', '对时', '阶段']
function isKeyLog(log: LogEntry): boolean {
  if (log.level !== 'INFO' && log.level !== 'DEBUG') return true
  const msg = String(log.message || '')
  if (msg.includes('[倒计时]') || msg.includes('[刷新]')) return false
  return KEY_WORDS.some((w) => msg.includes(w))
}

function fmtClock(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  const pad = (n: number) => String(n).padStart(2, '0')
  return h > 0 ? `${pad(h)}:${pad(m)}:${pad(sec)}` : `${pad(m)}:${pad(sec)}`
}

function parseSaleTime(text?: string): number | null {
  if (!text) return null
  let normalized = String(text).trim().replace(/\//g, '-')
  if (/^\d{2}-\d{2}\s+\d{2}:\d{2}/.test(normalized)) {
    normalized = `${new Date().getFullYear()}-${normalized}`
  }
  const stamp = new Date(normalized.replace(' ', 'T')).getTime()
  return Number.isNaN(stamp) ? null : stamp
}

export default function TaskPage() {
  const { message, modal } = App.useApp()
  const [running, setRunning] = useState(false)
  const [snap, setSnap] = useState<TaskSnapshot | null>(null)
  const [logs, setLogs] = useState<LogEntry[]>([])
  const [onlyKey, setOnlyKey] = useState(false)
  const [offset, setOffset] = useState(0)
  const [device, setDevice] = useState<DeviceInfo | null>(null)
  const [schedule, setScheduleInfo] = useState<ScheduleStatus | null>(null)
  const [alarmMuted, setAlarmMuted] = useState(false)
  const [saleText, setSaleText] = useState('')
  const [target, setTarget] = useState<{ event: string; tiers: string[]; sale: string }>({
    event: '',
    tiers: [],
    sale: '',
  })
  const [probeText, setProbeText] = useState('')
  const [shotTick, setShotTick] = useState(0)
  const [envBusy, setEnvBusy] = useState(false)
  const [envInfo, setEnvInfo] = useState<any>(null)
  const [timeInfo, setTimeInfo] = useState<any>(null)
  const [now, setNow] = useState(Date.now())
  const terminalRef = useRef<HTMLDivElement>(null)
  const pollRef = useRef<number | null>(null)
  // 每次开始/清除都换一代，避免清除后旧请求把旧日志、旧状态又贴回来
  const pollGen = useRef(0)

  const status = String(snap?.status || 'idle')
  const progress = snap?.progress || 0
  const meta = snap?.meta || {}

  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 500)
    return () => window.clearInterval(id)
  }, [])

  useEffect(() => {
    if (terminalRef.current) {
      terminalRef.current.scrollTop = terminalRef.current.scrollHeight
    }
  }, [logs])

  const refreshDevice = async () => {
    try {
      const res = await getDeviceStatus()
      setDevice(res.device)
    } catch {
      setDevice(null)
    }
  }

  const refreshSchedule = async () => {
    try {
      setScheduleInfo(await getSchedule())
    } catch {
      setScheduleInfo(null)
    }
  }

  useEffect(() => {
    refreshDevice()
    refreshSchedule()
    getTimeStatus()
      .then(setTimeInfo)
      .catch(() => setTimeInfo(null))
    getConfig()
      .then((cfg) => {
        const mob = cfg?.mobile || {}
        const acc = cfg?.accounts?.acc_primary || Object.values(cfg?.accounts || {})[0] || ({} as any)
        const sale = mob.sale_time || ''
        setSaleText(sale)
        setTarget({
          event: (acc as any)?.target?.event_url || '',
          tiers: mob.tier_priority || [],
          sale,
        })
      })
      .catch(() => setSaleText(''))
    const timer = window.setInterval(refreshDevice, 15000)
    const schTimer = window.setInterval(refreshSchedule, 5000)
    return () => {
      window.clearInterval(timer)
      window.clearInterval(schTimer)
    }
  }, [])

  const stopPolling = () => {
    if (pollRef.current) {
      window.clearTimeout(pollRef.current)
      pollRef.current = null
    }
  }

  const appendLogs = (items: LogEntry[]) => {
    if (!items?.length) return
    setLogs((prev) => [...prev, ...items])
  }

  const poll = async (nextOffset: number, gen = pollGen.current) => {
    if (gen !== pollGen.current) return
    try {
      const next = await getTicketLogs(nextOffset)
      if (gen !== pollGen.current) return
      setSnap(next)
      if (next.logs?.length) {
        appendLogs(next.logs)
        nextOffset += next.logs.length
        setOffset(nextOffset)
      }
      if (['completed', 'stopped', 'error', 'idle'].includes(String(next.status))) {
        setRunning(false)
        stopPolling()
        setShotTick((v) => v + 1)
        return
      }
      pollRef.current = window.setTimeout(() => poll(nextOffset, gen), 400)
    } catch (e: any) {
      if (gen !== pollGen.current) return
      message.warning(e?.message || '日志轮询失败')
      pollRef.current = window.setTimeout(() => poll(nextOffset, gen), 1200)
    }
  }

  useEffect(() => () => stopPolling(), [])

  const onStart = async (dry: boolean, monitor = false) => {
    // 真实开抢前先体检：没体检过就跑一次，还有问题就让用户自己决定
    if (!dry) {
      let info = envInfo
      if (!info) {
        info = await onEnvCheck()
      }
      if (info && info.ok === false) {
        const go = await new Promise<boolean>((resolve) => {
          modal.confirm({
            title: `还有 ${info?.failed?.length || 0} 项没准备好`,
            content: '现在开始大概率抢不到，建议先去「设置」把红色的项修好。仍要开始吗？',
            okText: '仍要开始',
            cancelText: '我去修',
            onOk: () => resolve(true),
            onCancel: () => resolve(false),
          })
        })
        if (!go) return
      }
    }
    try {
      pollGen.current += 1
      stopPolling()
      setLogs([])
      setOffset(0)
      setAlarmMuted(false)
      setSnap({ status: 'running', progress: 0, logs: [] })
      setRunning(true)
      const res = await startTicket({
        dry_run: dry,
        backend: 'mobile',
        mobile: monitor ? { monitor: true, monitor_interval: 0.4 } : { monitor: false },
      })
      message.success(
        dry ? '开始演练：全程只看不点' : monitor ? '开始盯回流票：售罄一变可买立刻抢' : `开始抢票 ${res.task_id || ''}`,
      )
      poll(0, pollGen.current)
    } catch (e: any) {
      setRunning(false)
      setSnap({ status: 'error', progress: 0, logs: [] })
      message.error(e?.response?.data?.message || e?.message || '启动失败')
    }
  }

  const onBook = async () => {
    if (!target.sale) {
      message.warning('先去「设置」填开售时间，才能预约')
      return
    }
    const ok = await new Promise<boolean>((resolve) => {
      modal.confirm({
        title: '预约自动开抢',
        content: `会在 ${target.sale} 开售前 10 分钟自动进入等待并开抢，这期间网页可以关掉（但要保持电脑和手机连着）。`,
        okText: '确认预约',
        cancelText: '再想想',
        onOk: () => resolve(true),
        onCancel: () => resolve(false),
      })
    })
    if (!ok) return
    try {
      const res = await setSchedule(target.sale, 10)
      if (res?.ok === false) {
        message.error((res as any).error || '预约失败')
        return
      }
      setScheduleInfo(res)
      message.success(res.message || '已预约')
    } catch (e: any) {
      message.error(e?.response?.data?.error || e?.message || '预约失败')
    }
  }

  const onCancelBook = async () => {
    try {
      setScheduleInfo(await cancelSchedule())
      message.info('已取消预约')
    } catch (e: any) {
      message.error(e?.message || '取消失败')
    }
  }

  const onAck = async () => {
    try {
      await ackNotify()
      setAlarmMuted(true)
      message.success('已停止提醒，快去付款')
    } catch (e: any) {
      message.error(e?.message || '停止提醒失败')
    }
  }

  const onStop = async () => {
    try {
      await stopTicket()
      message.info('已发送停止指令')
    } catch (e: any) {
      message.error(e?.message || '停止失败')
    }
  }

  const onReset = async () => {
    if (running) {
      const go = await new Promise<boolean>((resolve) => {
        modal.confirm({
          title: '一键清除',
          content: '当前正在抢票，清除会先停下任务，再把进度和日志清空。手机页面不会被改动。要继续吗？',
          okText: '停止并清除',
          cancelText: '取消',
          onOk: () => resolve(true),
          onCancel: () => resolve(false),
        })
      })
      if (!go) return
    }
    try {
      pollGen.current += 1
      stopPolling()
      await resetTicket()
      setLogs([])
      setOffset(0)
      setAlarmMuted(false)
      setProbeText('')
      setSnap({ status: 'idle', progress: 0, logs: [] })
      setRunning(false)
      // 以服务端为准再拉一次：只会剩下「已清除抢票状态」这一行
      try {
        const fresh = await getTicketLogs(0)
        setSnap(fresh)
        setLogs(fresh.logs || [])
        setOffset((fresh.logs || []).length)
      } catch {
        /* 拉不到就保持上面的空状态 */
      }
      message.success('已清除抢票状态，可以重新开始')
    } catch (e: any) {
      message.error(e?.response?.data?.message || e?.message || '清除失败')
    }
  }

  const onProbe = async () => {
    try {
      const res = await probeDevice()
      if (res.ok) {
        const page = res.page
        const hits = page?.hits
          ? Object.entries(page.hits)
              .filter(([, words]) => (words as string[]).length)
              .map(([kind, words]) => `${kind}:${(words as string[]).join('/')}`)
              .join('，')
          : ''
        const head = page
          ? `页面判断：${page.label}${page.hint ? `（${page.hint}）` : ''}${hits ? `\n命中词：${hits}` : ''}`
          : ''
        const texts = (res.texts || []).slice(0, 30).join(' / ')
        setProbeText(
          `${head}\n已抓取（${res.resolution}）：${(res.clickables || []).length} 个可点击元素\n文案：${texts}`,
        )
        setShotTick((v) => v + 1)
        message.success(`界面已抓取 · ${page?.label || '未识别状态'}`)
      } else {
        setProbeText(res.error || '界面抓取失败')
        message.error(res.error || '界面抓取失败')
      }
    } catch (e: any) {
      message.error(e?.response?.data?.message || e?.message || '界面抓取失败')
    }
  }

  const onEnvCheck = async () => {
    setEnvBusy(true)
    try {
      const res = await checkEnv()
      setEnvInfo(res)
      if (res?.ok) {
        message.success('全部就绪，可以开抢了')
      } else {
        message.warning(`还有 ${res?.failed?.length || 0} 项没准备好`)
      }
      return res
    } catch (e: any) {
      message.error(e?.response?.data?.error || e?.message || '检查失败')
      return null
    } finally {
      setEnvBusy(false)
    }
  }

  // 大号倒计时：只有任务真的在跑（或预约等待中）才倒数，空闲/清除后不再跳秒
  const remaining = useMemo(() => {
    const serverTime = (snap?.server_time || 0) * 1000
    if (typeof meta.remaining === 'number') {
      const drift = serverTime ? Math.max(0, (now - serverTime) / 1000) : 0
      return Math.max(0, Number(meta.remaining) - drift)
    }
    if (!running) return null
    const stamp = parseSaleTime(saleText)
    return stamp ? (stamp - now) / 1000 : null
  }, [snap?.server_time, meta.remaining, now, running, saleText])

  const scheduling = schedule?.state === 'waiting' && typeof schedule.remaining === 'number'
  const countdown = (() => {
    if (running && meta.stage === '监控回流票') return { text: '盯票中', small: false }
    if (running && (meta.stage === '开售出手' || meta.stage === '抢票中')) return { text: '正在抢', small: false }
    if (running && remaining !== null) {
      return remaining <= 0 ? { text: '已开售', small: false } : { text: fmtClock(remaining), small: false }
    }
    if (running) return { text: '准备中…', small: true }
    if (scheduling) return { text: fmtClock(Number(schedule!.remaining)), small: false }
    return { text: '空闲', small: true }
  })()

  const heroClass =
    status === 'completed' ? 'task-hero ok' : status === 'error' ? 'task-hero bad' : running ? 'task-hero running' : 'task-hero'

  const resultBanner = (() => {
    if (status === 'completed') {
      const reachedPay = String(snap?.message || '').includes('支付')
      return {
        cls: 'ok',
        title: reachedPay ? '★ 已到支付页，快去手机付款' : '这一轮已完成',
        desc: reachedPay
          ? '订单已锁定。请立刻在手机上完成付款——脚本不会替你付。'
          : String(snap?.message || ''),
      }
    }
    if (status === 'error') {
      return {
        cls: 'bad',
        title: '这一轮没成功',
        desc: `${snap?.message || '未知原因'}${String(meta.stage || '').includes('验证码') ? '（遇到验证码，需要你手动完成）' : ''}`,
      }
    }
    if (status === 'stopped') return { cls: 'warn', title: '已停止', desc: '任务被你手动停下来了，手机状态没被动过。' }
    return null
  })()

  const ready = !!envInfo?.ok
  const shotUrl = deviceShotUrl()
  const shownLogs = onlyKey ? logs.filter(isKeyLog) : logs

  return (
    <>
      <section className={heroClass}>
        <div>
          <div className="hero-label" style={{ color: '#7b8394' }}>
            {running ? '抢票进行中' : scheduling ? '等待自动开抢' : '当前状态'}
          </div>
          <div className="task-clock">
            <span style={countdown.small ? { fontSize: 26, letterSpacing: 0 } : undefined}>{countdown.text}</span>
            {running && typeof meta.next_in === 'number' && (
              <span className="unit">下次刷新 {meta.next_in}s</span>
            )}
          </div>
          <div className="task-stage">
            {schedule?.state === 'waiting'
              ? `${schedule.message}${typeof schedule.remaining === 'number' && schedule.remaining > 0 ? `（${Math.ceil(schedule.remaining / 60)} 分钟后自动开抢）` : '（马上自动开抢）'}`
              : running
                ? `${meta.stage || '准备中'}${meta.ladder ? ` · 每 ${meta.ladder} 秒核对一次` : ''}`
                : status === 'completed'
                  ? '上一轮已完成，可以在手机上付款'
                  : status === 'error'
                    ? '上一轮没成功，可以再试一次'
                    : saleText
                      ? `开售时间 ${saleText}`
                      : '还没填开售时间，去「设置」补上'}
          </div>
        </div>
        <div className="hero-actions">
          <Button
            type="primary"
            size="large"
            icon={<PlayCircleOutlined />}
            onClick={() => onStart(false)}
            disabled={running}
          >
            开始抢票
          </Button>
          <Button size="large" icon={<ExperimentOutlined />} onClick={() => onStart(true)} disabled={running}>
            先演练
          </Button>
          <Button size="large" icon={<EyeOutlined />} onClick={() => onStart(false, true)} disabled={running}>
            盯回流票
          </Button>
          {schedule?.state === 'waiting' ? (
            <Button size="large" icon={<ClockCircleOutlined />} onClick={onCancelBook}>
              已预约 · 点此取消
            </Button>
          ) : (
            <Button size="large" icon={<ClockCircleOutlined />} onClick={onBook} disabled={running || !target.sale}>
              预约自动开抢
            </Button>
          )}
          <Button size="large" danger icon={<PauseCircleOutlined />} onClick={onStop} disabled={!running}>
            停止
          </Button>
          <Button size="large" icon={<ClearOutlined />} onClick={onReset}>
            一键清除
          </Button>
        </div>
      </section>

      <div className="task-summary">
        <div className={target.event ? '' : 'missing'}>
          <span>抢哪一场</span>
          <b title={target.event}>{target.event ? target.event.replace(/\?.*$/, '') : '还没填演出链接'}</b>
        </div>
        <div className={target.sale ? '' : 'missing'}>
          <span>开售时间</span>
          <b>{target.sale || '还没填开售时间'}</b>
        </div>
        <div>
          <span>票档优先级</span>
          <b>{target.tiers.length ? target.tiers.join(' → ') : '取页面第一个能买的'}</b>
        </div>
      </div>

      {status === 'completed' && !!meta.alarm && !alarmMuted && (
        <div className="result-banner ok" style={{ marginBottom: 14 }}>
          <BellOutlined style={{ fontSize: 20 }} />
          <div style={{ flex: 1 }}>
            <b>请立刻去手机付款</b>
            <div style={{ marginTop: 2 }}>电脑会一直响铃提醒你，付完款点右边按钮关掉</div>
          </div>
          <Button danger onClick={onAck}>
            我知道了，停止提醒
          </Button>
        </div>
      )}

      {resultBanner && (
        <div className={`result-banner ${resultBanner.cls}`} style={{ marginBottom: 14 }}>
          <div>
            <b>{resultBanner.title}</b>
            <div style={{ marginTop: 2 }}>{resultBanner.desc}</div>
          </div>
        </div>
      )}

      <div className="task-grid">
        <div className="task-col">
          <Card
            title={
              <Space size={8}>
                <span>运行日志</span>
                <Tag
                  color={running ? 'processing' : status === 'completed' ? 'success' : status === 'error' ? 'error' : 'default'}
                  style={{ marginInlineEnd: 0 }}
                >
                  {running ? '运行中' : status === 'completed' ? '已完成' : status === 'error' ? '出错' : status === 'stopped' ? '已停止' : '空闲'}
                </Tag>
              </Space>
            }
            extra={
              <Space size={10}>
                <Space size={4}>
                  <Switch
                    size="small"
                    checked={onlyKey}
                    onChange={setOnlyKey}
                    id="only-key-log"
                  />
                  <label htmlFor="only-key-log" className="muted" style={{ fontSize: 12, cursor: 'pointer' }}>
                    只看关键
                  </label>
                </Space>
                <Button
                  type="text"
                  size="small"
                  icon={<ClearOutlined />}
                  onClick={() => {
                    setLogs([])
                    setOffset(0)
                  }}
                >
                  清空
                </Button>
              </Space>
            }
          >
            <Progress
              percent={progress}
              size="small"
              status={status === 'error' ? 'exception' : running ? 'active' : undefined}
              style={{ marginBottom: 10 }}
            />
            <div className="log-terminal" ref={terminalRef}>
              {logs.length === 0 && (
                <div className="muted">
                  点「开始抢票」后，这里会实时显示每一步：每次联网对时、每次刷新倒计时、每次点击。
                </div>
              )}
              {logs.length > 0 && shownLogs.length === 0 && (
                <div className="muted">已过滤掉刷屏日志（对时/刷新/倒计时），关掉「只看关键」可看全部。</div>
              )}
              {shownLogs.map((log, idx) => (
                <div className="log-line" key={idx}>
                  <span className="log-time">[{log.ts || '--:--:--'}]</span>
                  <span className={levelColor[log.level] || 'log-INFO'}>[{log.level}] </span>
                  {log.message}
                </div>
              ))}
            </div>
            <p className="hint" style={{ marginTop: 10, marginBottom: 0 }}>
              「先演练」只识别按钮不点屏幕，用来确认脚本认不认得出购买按钮；确认没问题再点「开始抢票」。
              「盯回流票」用于已经售罄的场次：脚本每 0.4 秒看一眼详情页主按钮，灰色变亮的第一时间出手，并一路点到支付页。
            </p>
          </Card>
        </div>

        <div className="task-col">
          <Card
            className="card-pad-sm"
            title={
              <Space size={6}>
                <MobileOutlined />
                <span>我的手机</span>
              </Space>
            }
            extra={
              <Space size={4}>
                <Tag color={device?.ok ? 'success' : 'error'} style={{ marginInlineEnd: 0 }}>
                  {device?.ok ? '已连接' : '未连接'}
                </Tag>
                <Button size="small" type="text" icon={<ReloadOutlined />} onClick={refreshDevice} />
              </Space>
            }
          >
            <div className="kv">
              <div className="kv-row">
                <span>设备</span>
                <b>{device?.serial || '未连接'}</b>
              </div>
              <div className="kv-row">
                <span>屏幕</span>
                <b>{device?.resolution || '-'}</b>
              </div>
              <div className="kv-row">
                <span>当前页面</span>
                <b>{device?.focus?.split('/').pop() || '-'}</b>
              </div>
              <div className="kv-row">
                <span>时间偏差</span>
                <b>
                  {timeInfo?.ok
                    ? `${timeInfo.offset > 0 ? '+' : ''}${Number(timeInfo.offset).toFixed(2)} 秒（${timeInfo.source}）`
                    : '未校时'}
                </b>
              </div>
            </div>

            {device && !device.ok && (
              <div className="result-banner warn" style={{ marginTop: 10, fontSize: 12 }}>
                {device.error}
              </div>
            )}

            <Divider style={{ margin: '12px 0' }} />

            <Space direction="vertical" style={{ width: '100%' }}>
              <Button block icon={<ThunderboltOutlined />} loading={envBusy} onClick={onEnvCheck}>
                一键体检
              </Button>
              <Button block icon={<ScanOutlined />} onClick={onProbe}>
                抓一次当前界面
              </Button>
            </Space>

            {probeText && (
              <div
                className="muted"
                style={{ marginTop: 8, maxHeight: 110, overflow: 'auto', whiteSpace: 'pre-wrap' }}
              >
                {probeText}
              </div>
            )}

            <div style={{ marginTop: 12 }}>
              <div className="muted" style={{ marginBottom: 6 }}>
                手机当前画面
              </div>
              {device?.ok ? (
                <Image
                  key={shotTick}
                  src={`${shotUrl}${shotUrl.includes('?') ? '&' : '?'}t=${shotTick}`}
                  alt="手机截图"
                  style={{
                    width: '100%',
                    maxHeight: 210,
                    objectFit: 'contain',
                    border: '1px solid #eef0f3',
                    borderRadius: 10,
                  }}
                />
              ) : (
                <div className="shot-empty">手机连上并停在大麦页面后，这里会显示实时画面</div>
              )}
            </div>
          </Card>

          {envInfo?.items?.length > 0 && (
            <Card className="card-pad-sm" title={`体检结果 · ${ready ? '全部就绪' : '还有待处理'}`}>
              <div className="env-list" style={{ border: 'none', padding: 0, background: 'transparent' }}>
                {envInfo.items.map((item: any) => (
                  <div className="env-item" key={item.key}>
                    {item.ok ? (
                      <CheckCircleFilled style={{ color: '#18a957' }} />
                    ) : (
                      <CloseCircleFilled style={{ color: '#e5484d' }} />
                    )}
                    <span className="env-label" style={{ minWidth: 120 }}>
                      {item.label}
                    </span>
                    <span className="muted">{item.value}</span>
                    {!item.ok && item.hint && <div className="env-hint">{item.hint}</div>}
                  </div>
                ))}
              </div>
            </Card>
          )}
        </div>
      </div>
    </>
  )
}
